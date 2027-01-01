"""The Remove everything button: what the server lists, what it refuses, and what it removes."""

import json
import threading

import pytest
from fastapi.testclient import TestClient

from orchestrator_core import ledger, pieces
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
from test_web_ui import BUCKET_PLAN, TWO_PIECES, FakeChat, only_visitor, scripted_server, yes_to


MARKED = {"cloud-orchestrator-id": "ab12"}


@pytest.fixture(autouse=True)
def one_mark(monkeypatch):
    """These fakes always show the same answer, so every piece gets the same mark."""
    monkeypatch.setattr(pieces, "new_mark", lambda _kind: "ab12")


def made_now():
    return json.dumps({"name": "demo-photos", "location": "US-CENTRAL1", "labels": MARKED})


def cloud_with(fr):
    _happy_cloud(fr)
    fr.on("gcloud", "storage", "buckets", "describe", stdout=made_now())
    fr.on("gcloud", "pubsub", "topics", "describe", stdout=json.dumps({"labels": MARKED}))


def deletes(fr):
    return [c for c in fr.commands if {"delete", "rm"} & set(c)]


def bucket_goes(fr):
    """From now on the bucket can be deleted, and then it is not there."""
    was = fr.__class__.__call__

    def call(self, args, stdin, timeout, env):
        result = was(self, args, stdin, timeout, env)
        if args[:4] == ["gcloud", "storage", "buckets", "delete"]:
            fr.on("gcloud", "storage", "buckets", "describe", returncode=1, stderr="gs://demo-photos not found: 404.")
        return result

    from orchestrator_core import runner

    runner.set_backend(lambda *a: call(fr, *a))


def build(page, plans=1):
    shown = page.post("/api/chat", json={"message": "photos please"}).json()
    return page.post("/api/chat", json=yes_to(shown)).json()


def ask(page, snap, **more):
    body = {"ids": [p["id"] for p in snap["standing"]], "confirm": True, "list_hash": snap["standing_hash"], **more}
    return page.post("/api/cleanup", json=body)


@pytest.fixture
def built(monkeypatch):
    """A page that just built a bucket."""
    with fake_runner() as fr:
        cloud_with(fr)
        with TestClient(scripted_server(monkeypatch, [BUCKET_PLAN])) as page:
            snap = build(page)
            assert [p["name"] for p in snap["standing"]] == ["demo-photos"]
            fr.calls.clear()
            yield page, snap, fr


def test_what_was_built_is_listed_removed_and_checked(built):
    page, snap, fr = built
    [piece] = snap["standing"]
    assert piece["can_remove"] and piece["action"] == "storage.create_bucket" and "demo-photos" in piece["console_url"]
    bucket_goes(fr)
    answer = ask(page, snap).json()
    assert [(r["id"], r["status"], r["outcome"]) for r in answer["results"]] == [(piece["id"], "gone", "removed")]
    assert answer["standing"] == [] and answer["standing_hash"] != snap["standing_hash"]
    assert len(deletes(fr)) == 1 and "gs://demo-photos" in deletes(fr)[0]
    after = page.get("/api/snapshot").json()
    assert after["standing"] == [] and after["busy"] is False


def test_the_chat_knows_it_is_gone(built):
    page, snap, fr = built
    bucket_goes(fr)
    ask(page, snap)
    state = page.portal.call(only_visitor(page).backend.state)
    assert [(p["action"], p["status"]) for p in state["created_resources"]] == [("storage.delete_bucket", "deleted")]


def test_a_bucket_the_user_already_had_is_never_deleted(monkeypatch):
    with fake_runner() as fr:
        cloud_with(fr)
        fr.on("gcloud", "storage", "buckets", "create", returncode=1, stderr="HTTPError 409: Your previous request to create the named bucket succeeded and you already own it.")
        fr.on("gcloud", "storage", "buckets", "list", stdout=json.dumps([{"name": "demo-photos"}]))
        with TestClient(scripted_server(monkeypatch, [TWO_PIECES])) as page:
            snap = build(page)
            assert [r["status"] for r in snap["results"] if r["resource"] == "demo-photos"] == ["exists_owned"]
            assert [p["name"] for p in snap["standing"]] == ["demo-found"]
            ask(page, snap)
            for name in ("demo-photos", "storage.create_bucket:demo-photos"):
                assert page.post("/api/cleanup", json={"ids": [name], "confirm": True, "list_hash": snap["standing_hash"]}).status_code == 400
        assert [c[1:4] for c in deletes(fr)] == [["pubsub", "topics", "delete"]]


@pytest.mark.parametrize("change, status, code", [
    ({"confirm": False}, 422, "bad_request"),
    ({"confirm": "true"}, 422, "bad_request"),
    ({"confirm": 1}, 422, "bad_request"),
    ({"list_hash": ""}, 409, "list_changed"),
    ({"list_hash": "0" * 16}, 409, "list_changed"),
    ({"ids": ["demo-photos"]}, 400, "unknown_piece"),
    ({"ids": []}, 422, "bad_request"),
])
def test_anything_but_a_yes_to_this_exact_list_removes_nothing(built, change, status, code):
    page, snap, fr = built
    answer = ask(page, snap, **change)
    assert answer.status_code == status and answer.json()["error"]["code"] == code and answer.json()["error"]["message"]
    assert fr.commands == []
    assert page.get("/api/snapshot").json()["standing"] == snap["standing"]


@pytest.mark.parametrize("missing", ["confirm", "list_hash", "ids"])
def test_every_part_of_the_yes_is_needed(built, missing):
    page, snap, fr = built
    body = {"ids": [snap["standing"][0]["id"]], "confirm": True, "list_hash": snap["standing_hash"]}
    del body[missing]
    assert page.post("/api/cleanup", json=body).status_code == 422 and fr.commands == []


def test_a_failed_one_stays_listed_with_its_link(built):
    page, snap, fr = built
    fr.on("gcloud", "storage", "buckets", "delete", returncode=1, stderr="HTTPError 409: The bucket you tried to delete is not empty.")
    answer = ask(page, snap).json()
    [result] = answer["results"]
    assert (result["status"], result["outcome"]) == ("failed", "failed") and result["console_url"] == snap["standing"][0]["console_url"]
    assert "files" in result["message"] and answer["standing"][0]["name"] == "demo-photos"


def test_starting_over_forgets_the_pieces_here_but_not_in_the_saved_list(built):
    page, snap, _fr = built
    assert page.post("/api/session/reset").json()["standing"] == []
    assert snap["standing"][0]["id"] in [p.id for p in ledger.saved().pieces]


def test_nothing_else_happens_while_pieces_are_removed(built):
    from orchestrator_core import runner

    page, snap, fr = built
    seen, go = [], threading.Event()

    def slow(*args):
        go.wait(5)
        return fr(*args)

    runner.set_backend(slow)
    worker = threading.Thread(target=lambda: seen.append(ask(page, snap).status_code))
    worker.start()
    try:
        for _ in range(100):
            if page.get("/api/snapshot").json()["busy"]:
                break
        else:
            raise AssertionError("never busy")
    finally:
        go.set()
        worker.join()
    assert seen == [200]


def test_the_page_can_use_it(monkeypatch):
    from orchestrator_core.server import create_app

    with TestClient(create_app(FakeChat, load_env=False)) as page:
        assert page.get("/api/config").json()["features"]["cleanup"] is True
        snap = page.get("/api/snapshot").json()
        assert snap["standing"] == [] and snap["cleanup"]["command"] == ""


def test_online_the_server_keeps_no_file(monkeypatch):
    monkeypatch.setenv("PUBLIC", "1")
    from orchestrator_core.server import create_app

    with TestClient(create_app(FakeChat, load_env=False), base_url="https://testserver") as page:
        assert only_visitor(page).ledger.path is None


def test_after_starting_over_the_page_still_names_the_command(built):
    page, snap, _fr = built
    assert snap["cleanup"] == {"command": "python scripts/cleanup.py", "earlier": 0}
    page.post("/api/session/reset")
    assert page.get("/api/snapshot").json()["cleanup"] == {"command": "python scripts/cleanup.py", "earlier": 1}


def test_a_saved_list_that_cannot_be_read_still_names_the_command(built):
    page, _snap, _fr = built
    page.post("/api/session/reset")
    ledger.default_path().write_text("{", encoding="utf-8")
    assert page.get("/api/snapshot").json()["cleanup"]["command"] == "python scripts/cleanup.py"


def test_a_piece_without_a_proof_comes_with_a_red_line():
    from orchestrator_core import clean_up

    connector = ledger.Piece("1", "vpc.create_serverless_connector", "demo-link", "demo-project", "us-central1",
                             {"connector": "demo-link", "region": "us-central1"}, "paid", 1.0, 2.0)
    [row] = clean_up.standing(ledger.Ledger(None, [connector]))
    assert not row["can_remove"] and "cost money" in row["warning"] and "Check this one yourself" in row["note"]


# --- "I checked, it's gone" ---


@pytest.fixture
def not_sure(built):
    """The same page, with a server on its list that nobody is sure of."""
    page, _snap, fr = built
    only_visitor(page).ledger.add(ledger.Piece("sql1", "cloud_sql.create_instance", "demo-sql", "demo-project", "us-central1",
                                               {"instance": "demo-sql"}, "paid", 1.0, 2.0, left="unsure"))
    fr.on("gcloud", "sql", "instances", "describe", returncode=1, stderr="ERROR: (gcloud.x) HTTPError 404: it does not exist")
    return page, page.get("/api/snapshot").json(), fr


def say_gone(page, snap, **more):
    return page.post("/api/cleanup/checked", json={"id": "sql1", "confirm": True, "list_hash": snap["standing_hash"], **more})


def test_a_piece_nobody_can_see_stays_in_red_until_the_user_says_it_is_gone(not_sure):
    page, snap, fr = not_sure
    row = next(p for p in snap["standing"] if p["id"] == "sql1")
    assert row["can_say_gone"] and "cost money" in row["warning"] and "demo-sql" in row["console_url"]
    [result] = [r for r in ask(page, snap, ids=["sql1"]).json()["results"]]
    assert result["status"] != "gone" and "cost money" in result["warning"]
    answer = say_gone(page, snap).json()
    assert [(r["id"], r["status"], r["outcome"]) for r in answer["results"]] == [("sql1", "gone", "checked")]
    assert [p["name"] for p in answer["standing"]] == ["demo-photos"] and deletes(fr) == []


@pytest.mark.parametrize("change, status", [({"confirm": False}, 422), ({"confirm": "true"}, 422), ({"list_hash": "0" * 16}, 409), ({"id": "demo-sql"}, 400), ({"id": ""}, 422)])
def test_the_users_word_must_name_the_piece_and_the_list(not_sure, change, status):
    page, snap, _fr = not_sure
    assert say_gone(page, snap, **change).status_code == status
    assert page.get("/api/snapshot").json()["standing"] == snap["standing"]


def test_the_users_word_is_checked_once_more(not_sure):
    page, snap, fr = not_sure
    fr.on("gcloud", "sql", "instances", "describe", stdout='{"name": "demo-sql"}')
    [result] = say_gone(page, snap).json()["results"]
    assert result["status"] == "failed" and "still see it" in result["message"] and len(page.get("/api/snapshot").json()["standing"]) == 2
