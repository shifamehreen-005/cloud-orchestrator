"""A yes from the page builds the plan that was on that page, or nothing. Keys never get into a message."""

from __future__ import annotations

import asyncio
import json
import re
import threading

import pytest
from fastapi.testclient import TestClient

from orchestrator_core import runner, secrecy
from orchestrator_core.server import REPO_ROOT
from orchestrator_core.testing import fake_runner
from test_secrecy import GOOGLE, OTHER
from test_web_ui import BUCKET_PLAN, _happy_cloud, only_visitor, scripted_server, yes_to

CHANGED = "The plan changed. Please check it again."
LOOKS_LIKE_A_KEY = "That looks like a key. Keys go on the Connect step."


def delete_plan(bucket: str) -> dict:
    return {"kind": "plan", "steps": [{"id": "s1", "action": "storage.delete_bucket", "params": {"bucket": bucket}, "depends_on": []}]}


OLD, NEW = delete_plan("demo-old"), delete_plan("demo-wedding-photos")


def ask(client, text):
    return client.post("/api/chat", json={"message": text}).json()


def press_yes(client, shown, **changed):
    sent = {**yes_to(shown), **changed}
    return client.post("/api/chat", json={k: v for k, v in sent.items() if v is not None}).json()


def changes(cloud) -> list:
    return [c for c in cloud.commands if {"create", "delete", "rm"} & set(c)]


@pytest.fixture()
def page(monkeypatch):
    """Two delete plans, one after the other, with the real agents."""
    app = scripted_server(monkeypatch, [OLD, NEW])
    with fake_runner() as cloud, TestClient(app) as client:
        _happy_cloud(cloud)
        yield client, cloud


def test_the_yes_for_the_plan_on_screen_runs_it(page):
    client, cloud = page
    shown = ask(client, "delete the bucket demo-old")
    assert shown["plan_id"] and re.fullmatch(r"[0-9a-f]{16,64}", shown["plan_hash"])
    assert press_yes(client, shown)["results"]
    assert "demo-old" in json.dumps(changes(cloud))


def test_one_tab_an_old_yes_never_approves_the_changed_plan(page):
    client, cloud = page
    old = ask(client, "delete the bucket demo-old")
    new = ask(client, "no, delete the bucket demo-wedding-photos instead")
    answer = press_yes(client, old)
    assert (answer["reply"], answer["plan_changed"], answer["results"], changes(cloud)) == (CHANGED, True, [], [])
    # It answers with the plan of now, and that one can still be approved.
    assert answer["plan_steps"][0]["name"] == "demo-wedding-photos"
    assert answer["plan_id"] == new["plan_id"] != old["plan_id"]
    assert press_yes(client, answer)["results"]
    assert "demo-wedding-photos" in json.dumps(changes(cloud)) and "demo-old" not in json.dumps(changes(cloud))


def test_two_tabs_the_second_tab_cannot_approve_what_it_does_not_show(page):
    client, cloud = page
    ask(client, "delete the bucket demo-old")
    second_tab = client.get("/api/snapshot").json()
    ask(client, "no, delete the bucket demo-wedding-photos instead")
    answer = press_yes(client, second_tab)
    assert (answer["reply"], answer["results"], changes(cloud)) == (CHANGED, [], [])


@pytest.mark.parametrize("wrong", [
    {"plan_id": None, "plan_hash": None}, {"plan_id": None}, {"plan_hash": None},
    {"plan_id": "0" * 32}, {"plan_hash": "0" * 16}, {"plan_id": ""},
])
def test_a_yes_that_does_not_name_the_plan_builds_nothing(page, wrong):
    client, cloud = page
    shown = ask(client, "delete the bucket demo-old")
    answer = press_yes(client, shown, **wrong)
    assert (answer["reply"], answer["results"], changes(cloud)) == (CHANGED, [], [])
    assert answer["agree_text"] == shown["agree_text"]  # It still waits.


def test_a_used_yes_builds_nothing_twice(page):
    client, cloud = page
    shown = ask(client, "delete the bucket demo-old")
    press_yes(client, shown)
    ran = len(changes(cloud))
    assert press_yes(client, shown)["reply"] == CHANGED
    assert len(changes(cloud)) == ran > 0


def test_no_plan_is_on_show_while_a_turn_runs(monkeypatch):
    """The reviewer's one-tab case: ask for a change, reload, and press yes before the answer."""
    from cloud_orchestrator import fake_llm

    thinking, go_on = threading.Event(), threading.Event()
    plans = [OLD, NEW]

    def model(prompt):
        plan = plans.pop(0)
        if plan is NEW:
            thinking.set()
            assert go_on.wait(10)
        return json.dumps(plan)

    app = scripted_server(monkeypatch, [])
    monkeypatch.setattr(fake_llm, "complete_json", model)
    with fake_runner() as cloud, TestClient(app) as client:
        _happy_cloud(cloud)
        old = ask(client, "delete the bucket demo-old")
        assert old["busy"] is False
        change = threading.Thread(target=ask, args=(client, "no, delete demo-wedding-photos instead"))
        change.start()
        assert thinking.wait(10)
        during = client.get("/api/snapshot").json()
        too_soon = press_yes(client, old)
        go_on.set()
        change.join(10)
        late = press_yes(client, old)
    assert during["busy"] is True
    assert (during["agree_text"], during["plan_id"], during["plan_hash"], during["plan_steps"]) == ("", "", "", [])
    assert too_soon["error"]["code"] == "busy"
    assert (late["reply"], late["results"], changes(cloud)) == (CHANGED, [], [])
    assert late["plan_steps"][0]["name"] == "demo-wedding-photos"


def test_a_change_that_fails_still_withdraws_the_plan(page, monkeypatch):
    client, cloud = page
    old = ask(client, "delete the bucket demo-old")
    backend = only_visitor(client).backend

    async def broken(text):
        raise RuntimeError("the turn died before the planner ran")

    monkeypatch.setattr(backend, "send", broken)
    failed = ask(client, "no, delete the bucket demo-wedding-photos instead")
    monkeypatch.undo()
    assert failed["agree_text"] == "" == failed["plan_id"]
    assert (press_yes(client, old)["reply"], changes(cloud)) == (CHANGED, [])


def test_the_terminal_chat_keeps_typed_yeses(monkeypatch):
    """The backend under the server is what the terminal uses: words alone are enough there."""
    app = scripted_server(monkeypatch, [BUCKET_PLAN])
    with fake_runner() as cloud, TestClient(app) as client:
        _happy_cloud(cloud)
        ask(client, "a place for photos")
        backend = only_visitor(client).backend
        client.portal.call(backend.send, "yes")
    assert changes(cloud)


# --- keys in a message ---


@pytest.mark.parametrize("key", [*GOOGLE, *OTHER])
def test_a_key_in_a_message_is_refused_and_kept_nowhere(page, key, caplog):
    client, _ = page
    answer = client.post("/api/chat", json={"message": f"use this {key} please"})
    assert answer.status_code == 400
    assert answer.json() == {"error": {"code": "key_in_message", "message": LOOKS_LIKE_A_KEY}}
    snap = client.get("/api/snapshot").json()
    assert snap["messages"] == []
    assert key not in json.dumps(snap) + caplog.text


@pytest.mark.parametrize("header", ["X-Gemini-Key", "X-Gcp-Token"])
@pytest.mark.parametrize("typed", ["PLAIN-own-value-1", "PLAIN-own-\nvalue-1", "PLAIN-own- value-1"])
def test_the_visitors_own_key_is_refused_even_if_it_looks_ordinary(page, header, typed):
    client, _ = page
    answer = client.post("/api/chat", json={"message": f"my key {typed}"}, headers={header: "PLAIN-own-value-1"})
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == "key_in_message"


def test_ordinary_words_are_not_taken_for_keys():
    for text in ("photos, a list and alerts", "delete the bucket demo-old", "a key for the door, please", ""):
        assert not secrecy.holds_key(text)
    assert not secrecy.holds_key("hello there", own=("", "  "))


def test_the_page_and_the_server_know_the_same_keys():
    """keyshape.js holds a copy of the two patterns, because the check must happen before anything is sent."""
    code = (REPO_ROOT / "web" / "assets" / "keyshape.js").read_text(encoding="utf-8")
    copies = re.findall(r"^  String\.raw`(.+)`,$", code, re.M)
    assert copies == [secrecy._GOOGLE.pattern, secrecy._SHAPES.pattern.replace(r"\Z", "$"), secrecy._GLUED.pattern]


def test_while_a_turn_runs_no_plan_is_shown_anywhere():
    """The old plan's steps were still in the snapshot's diagram and in /dag."""
    from orchestrator_core import server

    state = {"planned_plan": {"steps": [{"id": "s1", "action": "storage.create_bucket", "params": {"bucket": "demo-old"}}]},
             "diagram_mermaid": "flowchart LR\n demo-old"}
    hub = server.EventHub()
    assert "demo-old" in json.dumps(server.build_snapshot(state, hub, [], False)["diagram"])
    assert "demo-old" not in json.dumps(server.build_snapshot(state, hub, [], True)["diagram"])


# --- One reading decides what a yes is: the words as they were typed. ---

LOGIN = {"id": "s1", "action": "secret_manager.create_secret", "params": {"secret_id": "demo-login"}, "depends_on": []}
NOT_A_YES = ["yes DummyPass-123", "yes orders2024", "ok wait4me", "sure n0tyet", "yes, I accept the cost DummyPass-123",
             "yes, I approve all DummyPass-123", "yes ***", "*** yes", "yes password: DummyPass-123"]


@pytest.mark.parametrize("box", [True, False])
@pytest.mark.parametrize("words", NOT_A_YES)
def test_a_yes_with_a_hidden_word_builds_nothing(monkeypatch, words, box):
    plan = {"kind": "plan", "steps": [BUCKET_PLAN["steps"][0], *([{**LOGIN, "id": "s2"}] if box else [])]}
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [plan, plan])) as client:
        _happy_cloud(cloud)
        shown = ask(client, "a place for photos")
        assert shown["plan_id"]
        ask(client, words)
        assert changes(cloud) == []


def test_a_hidden_word_does_not_get_past_the_check_for_which_plan(monkeypatch):
    """A second tab added a delete. The first one typed a yes without the id of any plan."""
    both = {"kind": "plan", "steps": [LOGIN, {**NEW["steps"][0], "id": "s2"}]}
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [{"kind": "plan", "steps": [LOGIN]}, both, both])) as client:
        _happy_cloud(cloud)
        ask(client, "a place for a login")
        ask(client, "also delete my bucket demo-wedding-photos")
        ask(client, "yes, I approve all DummyPass-123")
        assert changes(cloud) == []


def test_the_agents_build_only_what_the_server_took_for_a_yes(page, monkeypatch):
    """Even if the two ever read a message differently, nothing builds without the plan's id, hash and a free place."""
    from cloud_orchestrator.agents import consent

    client, cloud = page
    shown = ask(client, "delete the bucket demo-old")
    monkeypatch.setattr(consent, "reads_as_yes", lambda _message, _state: False)
    ask(client, shown["agree_text"])
    press_yes(client, shown)
    assert changes(cloud) == []


@pytest.mark.parametrize("words", ["yes", "Yes!", "ok", "OK.", "**yes**", "yes please", "go ahead", "yes, I accept the cost", "yes, I approve all"])
def test_ordinary_yeses_still_build(monkeypatch, words):
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [BUCKET_PLAN])) as client:
        _happy_cloud(cloud)
        shown = ask(client, "a place for photos")
        assert press_yes(client, shown, message=words)["results"] and changes(cloud)


def test_in_a_terminal_a_hidden_word_is_no_yes_either(monkeypatch):
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [BUCKET_PLAN, BUCKET_PLAN])) as client:
        _happy_cloud(cloud)
        ask(client, "a place for photos")
        client.portal.call(only_visitor(client).backend.send, "yes DummyPass-123")
    assert changes(cloud) == []
