"""A visitor builds in their own Google Cloud with a short-lived code, and nothing else is ever used."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
from pathlib import Path

import google.auth
import pytest
from fastapi.testclient import TestClient

from cloud_orchestrator import fake_llm
from cloud_orchestrator.agents.guard_agent.tools.check import check_plan
from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan
from orchestrator_core import clean_up, devlog, google_code, google_errors, ledger, runner, visitors
from orchestrator_core.registry import RunContext, discover
from orchestrator_core.runner import RunResult
from orchestrator_core.services import cloud_sql, firestore
from orchestrator_core.testing import FakeRunner
from test_gemini_key import code
from test_visitors import OWN_KEY, TYPED, another, plan_for, say, sees
from test_web_ui import _happy_cloud, scripted_server, yes_to

# Made up, and built from pieces so that no scanner takes them for real ones.
ALPHA, BETA, FRESH = ("ya" + "29." + word * 9 for word in ("alphaA1", "betaBB2", "freshC3"))
CODES = {"alpha": ALPHA, "beta": BETA}
PROJECTS = {"alpha": "alpha-project", "beta": "beta-project"}
EXPIRED = "ERROR: (gcloud.x) UNAUTHENTICATED: Request had invalid authentication credentials."


def google(who: str) -> dict:
    return {**OWN_KEY, "X-Gcp-Token": CODES[who], "X-Gcp-Project": PROJECTS[who]}


class TwoClouds:
    """Google, as gcloud sees it: each code opens one project, until it is over."""

    def __init__(self) -> None:
        self.fake = FakeRunner()
        _happy_cloud(self.fake)
        self.calls: list[tuple[list[str], dict]] = []
        self.owner = {CODES[who]: PROJECTS[who] for who in CODES}
        self.over: set[str] = set()
        self.over_after = ""  # After the command with this word, the code is over.
        self.before = lambda args: None

    def __call__(self, args, stdin, timeout, env):
        assert env is not None, f"the computer's own login was used: {args}"
        self.calls.append((list(args), dict(env)))
        self.before(args)
        assert Path(env["CLOUDSDK_CONFIG"]).is_dir()
        Path(env["CLOUDSDK_CONFIG"], "credentials.db").write_text("something gcloud keeps", encoding="utf-8")
        got = env["CLOUDSDK_AUTH_ACCESS_TOKEN"]
        if got in self.over or got not in self.owner:
            return RunResult(list(args), 1, "", f"{EXPIRED} {got}")
        if self.over_after and self.over_after in args:
            self.over.add(got)
        if args[1:3] == ["projects", "list"]:
            return RunResult(list(args), 0, json.dumps([{"projectId": self.owner[got], "name": "Mine", "projectNumber": "1"}]), "")
        return self.fake(args, stdin, timeout, env)

    @property
    def made(self) -> list[str]:
        return [args[4].removeprefix("gs://") if args[1] != "secrets" else args[3] for args, _env in self.calls if "create" in args]


@pytest.fixture
def cloud(monkeypatch):
    fake = TwoClouds()
    monkeypatch.setattr(google_code, "FRESH_S", 0)
    runner.set_backend(fake)

    def never(*_args, **_kwargs):
        raise AssertionError("the server's own login was used")

    monkeypatch.setattr(sys.modules["google.auth"], "default", never)
    yield fake
    runner.set_backend(None)




@pytest.fixture
def two(monkeypatch, cloud):
    """Two visitors online, each with a project of their own, on a server that has one too."""
    app = scripted_server(monkeypatch, [])
    monkeypatch.setattr(fake_llm, "complete_json", lambda prompt: json.dumps(plan_for("alpha" if "alpha" in prompt else "beta")))
    monkeypatch.setenv("PUBLIC", "1")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "servers-project")
    monkeypatch.setenv("ALLOWED_PROJECTS", "servers-project")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "servers-login.json")
    monkeypatch.setenv("CLOUDSDK_CORE_ACCOUNT", "server@example.com")
    with TestClient(app, base_url="https://testserver") as alpha:
        beta = another(alpha)
        alpha.headers.update(google("alpha"))
        beta.headers.update(google("beta"))
        yield alpha, beta


def build(page, who: str, shown=None):
    shown = shown or say(page, f"{who} wants news").json()
    return page.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"value": TYPED[who]}}})


def remove_all(page, snap):
    return page.post("/api/cleanup", json={"ids": [p["id"] for p in snap["standing"]], "confirm": True, "list_hash": snap["standing_hash"]})


# --- without a code ---


@pytest.mark.parametrize("sent, name", [
    ({"X-Gcp-Token": "", "X-Gcp-Project": "alpha-project"}, "no_token"), ({"X-Gcp-Token": "short"}, "bad_token"),
    ({"X-Gcp-Project": ""}, "no_project"), ({"X-Gcp-Project": "--project=x"}, "no_project"),
])
def test_online_nothing_runs_without_a_code_and_a_project(two, cloud, sent, name):
    alpha, _beta = two
    shown = alpha.post("/api/session/start").json()
    for path, body in (("/api/chat", {"message": "alpha wants news"}), ("/api/cleanup", {"ids": ["x"], "confirm": True, "list_hash": shown["standing_hash"]}),
                       ("/api/cleanup/checked", {"id": "x", "confirm": True, "list_hash": shown["standing_hash"]})):
        assert code(alpha.post(path, json=body, headers=sent)) == (400, name), path
    assert cloud.calls == []


def test_online_the_guard_the_worker_and_clean_up_run_nothing_without_a_code(cloud, monkeypatch):
    monkeypatch.setenv("PUBLIC", "1")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "servers-project")
    plan = {"project": "servers-project", "create_resources": True, "steps": [
        {"id": "s1", "action": "pubsub.create_topic", "params": {"topic": "demo-news"}},
        {"id": "s2", "action": "firestore.seed_docs", "params": {"collection": "items", "documents": [{"id": "a", "data": {"n": 1}}]}}]}
    assert check_plan(plan)["status"] == "BLOCK"
    assert execute_plan(plan)["success"] is False
    book = ledger.Ledger(None, [ledger.Piece("1", "pubsub.create_topic", "demo-news", "servers-project", "", {"topic": "demo-news"}, "free", 1.0, 2.0, proof={"mark": "x"})])
    assert [r.outcome for r in clean_up.clean_up(book, ["1"])] == ["left"]
    assert runner.run_gcloud(["projects", "list"]).ok is False
    assert cloud.calls == []


def test_a_request_that_is_over_leaves_no_code_behind(cloud, monkeypatch):
    """Also on your own computer: a thread that outlives its request does not fall back to your login."""
    import contextvars

    with google_code.holding(ALPHA, "alpha-project"):
        late = contextvars.copy_context()
    assert late.run(runner.run_gcloud, ["pubsub", "topics", "list", "--project=alpha-project"]).ok is False
    with pytest.raises(PermissionError):
        late.run(google_code.credentials)
    assert cloud.calls == []


# --- whose cloud ---


def test_two_visitors_at_once_never_swap_codes_or_projects(two, cloud):
    both = threading.Barrier(2)
    met: set = set()

    def meet(args):
        if "create" in args and "topics" in args:
            met.add(threading.get_ident())
            both.wait(20)  # Both builds are in the middle at the same moment.

    cloud.before = meet
    done: dict = {}
    turns = [threading.Thread(target=lambda who=who, page=page: done.update({who: build(page, who).json()})) for who, page in zip(("alpha", "beta"), two)]
    for turn in turns:
        turn.start()
    for turn in turns:
        turn.join(60)
    assert len(met) == 2
    for who, page in zip(("alpha", "beta"), two):
        assert [r["status"] for r in done[who]["results"]] == ["created", "created"]
        assert done[who]["project"] == PROJECTS[who]
        assert "servers-project" not in json.dumps(done[who]) + sees(page)
    seen = {(env["CLOUDSDK_AUTH_ACCESS_TOKEN"], word) for args, env in cloud.calls for word in args if word.startswith("--project=")}
    assert seen == {(ALPHA, "--project=alpha-project"), (BETA, "--project=beta-project")}
    for args, env in cloud.calls:
        other = "beta" if env["CLOUDSDK_AUTH_ACCESS_TOKEN"] == ALPHA else "alpha"
        assert other not in " ".join(args) and env["CLOUDSDK_CORE_PROJECT"] != PROJECTS[other]
    folders = [env["CLOUDSDK_CONFIG"] for _args, env in cloud.calls]
    assert len(set(folders)) == len(folders) and not any(Path(folder).exists() for folder in folders)


def test_gcloud_gets_nothing_of_the_servers(two, cloud):
    say(two[0], "alpha wants news")
    for _args, env in cloud.calls:
        assert {name for name in env if name.startswith(("GOOGLE", "GEMINI"))} == set()
        assert "CLOUDSDK_CORE_ACCOUNT" not in env and env["CLOUDSDK_CORE_CHECK_GCE_METADATA"] == "0"
        assert "server@example.com" not in env.values() and env["HOME"] == env["CLOUDSDK_CONFIG"]


def test_a_plan_for_another_project_is_stopped_before_the_yes(two, cloud, monkeypatch):
    monkeypatch.setattr(fake_llm, "complete_json", lambda _prompt: json.dumps({**plan_for("alpha"), "project": "beta-project"}))
    shown = say(two[0], "alpha wants news in beta-project").json()
    assert shown["plan_id"] == "" and "isn't available here" in shown["blocked"]["reason"]
    assert not any("beta-project" in word for args, _env in cloud.calls for word in args)


@pytest.mark.parametrize("args", [
    ["pubsub", "topics", "list", "--project=beta-project"], ["pubsub", "topics", "list"], ["pubsub", "topics", "list", "--project", "alpha-project"],
    ["pubsub", "topics", "describe", "projects/beta-project/topics/x", "--project=alpha-project"],
    ["projects", "describe", "beta-project", "--project=alpha-project"], ["billing", "projects", "describe", "beta-project", "--project=alpha-project"],
    ["projects", "add-iam-policy-binding", "beta-project", "--project=alpha-project"],
    ["pubsub", "topics", "list", "--project=alpha-project", "--impersonate-service-account=x@y.z"],
])
def test_the_last_door_lets_only_the_chosen_project_through(cloud, args):
    with google_code.holding(ALPHA, "alpha-project"):
        assert google_errors.kind(runner.run_gcloud(args)) == google_errors.DENIED
        assert runner.run(["bq", "ls"]).ok is False and runner.run(["kubectl", "get", "pods"]).ok is False
        assert cloud.calls == []
        assert runner.run_gcloud(["pubsub", "topics", "list", "--project=alpha-project"]).ok


def test_a_bucket_of_another_project_is_not_touched(cloud):
    """Bucket names are shared by everybody, so --project alone does not say whose bucket it is."""
    cloud.fake.on("gcloud", "storage", "buckets", "list", stdout=json.dumps([{"name": "mine-photos"}]))
    for step in ({"action": "storage.set_lifecycle_rule", "params": {"bucket": "other-photos", "expire_after_days": 3}},
                 {"action": "storage.delete_bucket", "params": {"bucket": "other-photos"}}, {"action": "storage.set_public_read", "params": {"bucket": "other-photos"}},
                 {"action": "iam.grant_resource_role", "params": {"resource_type": "bucket", "resource": "other-photos", "member": "user:a@example.com", "role": "roles/storage.objectViewer"}}):
        with google_code.holding(ALPHA, "alpha-project"):
            [done] = execute_plan({"project": "alpha-project", "create_resources": True, "approved": ["s1"], "steps": [{"id": "s1", **step}]})["results"]
        assert done["status"] == "failed" and "not in your project" in done["message"], step
    assert not any("other-photos" in word and "list" not in args for args, _env in cloud.calls for word in args)


# --- what does not work online yet ---


def test_a_step_that_cannot_take_the_code_is_refused_before_the_yes(two, cloud, monkeypatch):
    monkeypatch.setattr(fake_llm, "complete_json", lambda _prompt: json.dumps(
        {"kind": "plan", "steps": [{"id": "s1", "action": "bigquery.create_dataset", "params": {"dataset": "demo_numbers"}}]}))
    shown = say(two[0], "a dataset for numbers").json()
    assert shown["plan_id"] == "" and "not available on the website yet" in shown["blocked"]["reason"]
    assert cloud.calls == []


def test_only_known_actions_work_online(cloud):
    actions = discover()
    assert google_code.ONLINE <= set(actions)
    assert {name.split(".")[0] for name in google_code.ONLINE}.isdisjoint({"bigquery", "vertex", "dataflow", "dataproc", "cloud_deploy", "logging"})
    assert {"storage.upload_blob", "artifacts.build_image", "gke.helm_install", "gke.scale_deployment"}.isdisjoint(google_code.ONLINE)
    with google_code.holding(ALPHA, "alpha-project"):
        [done] = execute_plan({"project": "alpha-project", "create_resources": True, "steps": [
            {"id": "s1", "action": "bigquery.create_dataset", "params": {"dataset": "demo_numbers"}}]})["results"]
    assert done["status"] == "not_supported" and "not available on the website yet" in done["message"]
    assert not any("enable" in args for args, _env in cloud.calls)


# --- Google's own Python clients ---


def test_the_python_clients_get_the_code_and_only_while_the_request_runs(cloud, monkeypatch):
    given: list = []
    monkeypatch.setattr("googleapiclient.discovery.build", lambda *_a, **more: given.append(more.get("credentials")))
    monkeypatch.setattr("google.cloud.firestore.Client", lambda **more: given.append(more.get("credentials")))
    with google_code.holding(ALPHA, "alpha-project"):
        cloud_sql._sqladmin()
        firestore._official_client("alpha-project", "(default)")
        for login in given:
            sent: dict = {}
            login.before_request(None, "GET", "https://x", sent)
            assert sent["authorization"] == f"Bearer {ALPHA}" and sent["x-goog-user-project"] == "alpha-project"
            assert ALPHA not in repr(login) + repr(vars(login))
    assert [login.token for login in given] == ["", ""]
    given.clear()
    cloud_sql._sqladmin()
    firestore._official_client("alpha-project", "(default)")
    assert given == [None, None]  # On your own computer they find your login by themselves.


# --- the check ---


def test_the_check_gives_projects_and_billing_and_nothing_else(two, cloud):
    alpha, _beta = two
    assert alpha.post("/api/gcp/check").json() == {
        "ok": True, "message": "", "projects": [{"id": "alpha-project", "name": "Mine"}], "project": "alpha-project", "billing": True}
    assert alpha.post("/api/gcp/check", headers={"X-Gcp-Project": "beta-project"}).json()["project"] == "alpha-project"
    cloud.fake.on("gcloud", "billing", "projects", "describe", stdout='{"billingEnabled": false}')
    off = alpha.post("/api/gcp/check", headers={"X-Gcp-Project": ""}).json()
    assert off["ok"] and off["billing"] is False and "Billing is off for alpha-project" in off["message"]


def test_the_check_says_in_our_words_when_the_code_does_not_work(two, cloud):
    alpha, _beta = two
    cloud.over.add(ALPHA)
    answer = alpha.post("/api/gcp/check")
    assert answer.json()["ok"] is False and answer.json()["message"] == "That Google Cloud code didn't work. Get a new one and paste it again."
    assert ALPHA not in answer.text
    assert code(alpha.post("/api/gcp/check", headers={"X-Gcp-Token": ""})) == (400, "no_token")


def test_checks_count_as_messages(two, monkeypatch):
    monkeypatch.setattr("orchestrator_core.visitors.MESSAGES_A_MINUTE", 2)
    assert [two[0].post("/api/gcp/check").status_code for _ in range(3)] == [200, 200, 429]


# --- a code that runs out ---


def test_a_code_that_is_over_while_planning_gives_the_words_back(two, cloud):
    alpha, _beta = two
    cloud.over.add(ALPHA)
    assert code(say(alpha, "alpha wants news")) == (400, "expired_token")
    assert alpha.get("/api/snapshot").json()["messages"] == []
    alpha.headers["X-Gcp-Token"] = FRESH
    cloud.owner[FRESH] = "alpha-project"
    assert say(alpha, "alpha wants news").json()["plan_id"]


def test_a_code_that_runs_out_in_the_middle_stops_lists_and_goes_on(two, cloud):
    alpha, _beta = two
    shown = say(alpha, "alpha wants news").json()
    cloud.over_after = "--data-file=-"  # Over right after the first piece is finished.
    half = build(alpha, "alpha", shown).json()
    assert half["code_problem"] == "expired_token" and "code ran out" in half["reply"] and ALPHA not in json.dumps(half)
    assert cloud.made[0] == "demo-alpha-login" and "demo-alpha-news" not in cloud.made
    assert [p["name"] for p in half["standing"]] == ["demo-alpha-login"]
    assert "Nothing was changed" in next(r for r in half["results"] if r["action"] == "pubsub.create_topic")["message"]
    # The same plan waits for a new yes, with a new code.
    assert half["plan_id"] and half["plan_id"] != shown["plan_id"] and half["plan_hash"] == shown["plan_hash"]
    calls = len(cloud.calls)
    assert code(build(alpha, "alpha", half)) == (400, "expired_token")  # The old code is still no use.
    again = alpha.get("/api/snapshot").json()
    assert again["plan_id"] and "demo-alpha-news" not in cloud.made and len(cloud.calls) > calls
    cloud.over_after = ""
    cloud.owner[FRESH] = "alpha-project"
    alpha.headers["X-Gcp-Token"] = FRESH
    done = build(alpha, "alpha", again).json()
    assert done["code_problem"] == "" and "demo-alpha-news" in [p["name"] for p in done["standing"]]


def test_a_python_client_can_say_that_the_code_is_over(cloud, monkeypatch):
    class Over:
        def collection(self, *_args):
            raise RuntimeError("401 Request had invalid authentication credentials.")

    cloud.fake.on("gcloud", "firestore", "databases", "describe", stdout="{}")
    firestore.set_client_factory(lambda _project, _database: Over())
    try:
        with google_code.holding(ALPHA, "alpha-project"):
            done = execute_plan({"project": "alpha-project", "create_resources": True, "steps": [
                {"id": "s1", "action": "firestore.seed_docs", "params": {"collection": "items", "documents": [{"id": "a", "data": {"n": 1}}]}},
                {"id": "s2", "action": "pubsub.create_topic", "params": {"topic": "demo-news"}}]})
    finally:
        firestore.set_client_factory(None)
    assert [r["status"] for r in done["results"]] == ["failed", "failed"] and "ran out before" in done["results"][1]["message"]
    assert cloud.made == []


def test_clean_up_stops_when_the_code_is_over_and_goes_on_with_a_new_one(two, cloud):
    alpha, _beta = two
    snap = build(alpha, "alpha").json()
    cloud.over.add(ALPHA)
    cloud.calls.clear()
    left = remove_all(alpha, snap).json()
    assert left["code_problem"] == "expired_token" and len(left["standing"]) == 2
    assert len(cloud.calls) == 1  # The second piece is not even looked at.
    cloud.owner[FRESH] = "alpha-project"
    cloud.fake.on("gcloud", "secrets", "describe", returncode=1, stderr="ERROR: (gcloud.x) NOT_FOUND: gone")
    cloud.fake.on("gcloud", "pubsub", "topics", "describe", returncode=1, stderr="ERROR: (gcloud.x) NOT_FOUND: gone")
    alpha.headers["X-Gcp-Token"] = FRESH
    assert remove_all(alpha, left).json()["standing"] == []


def test_clean_up_leaves_pieces_in_a_project_that_is_not_chosen(two, cloud):
    alpha, _beta = two
    snap = build(alpha, "alpha").json()
    cloud.calls.clear()
    alpha.headers["X-Gcp-Project"] = "alpha-second"
    left = remove_all(alpha, snap).json()
    assert len(left["standing"]) == 2 and cloud.calls == []
    assert "alpha-project" in left["results"][0]["message"] and "Connect step" in left["results"][0]["message"]


# --- the visitor leaves ---


def test_a_build_stops_before_the_next_step_when_the_chat_ends(two, cloud):
    alpha, _beta = two
    shown = say(alpha, "alpha wants news").json()
    [visitor] = alpha.app.state.visitors.all()

    def leave(args):
        if "--data-file=-" in args:
            alpha.app.state.visitors.end(next(iter(alpha.app.state.visitors._here)))

    cloud.before = leave
    build(alpha, "alpha", shown)
    assert cloud.made == ["demo-alpha-login"]
    assert [p.name for p in visitor.ledger.pieces] == ["demo-alpha-login"]


def test_one_closed_tab_does_not_end_the_chat_of_the_others(two):
    alpha, _beta = two
    for tab in ("tab-1", "tab-2"):
        alpha.post("/api/session/start", headers={"X-Tab": tab})
    say(alpha, "alpha wants news")
    alpha.post("/api/session/end", headers={"X-Tab": "tab-1"})
    assert alpha.get("/api/snapshot").json()["plan_id"]
    alpha.post("/api/session/end", headers={"X-Tab": "tab-2"})
    assert alpha.get("/api/snapshot").json()["empty"]  # Only that same tab, loaded again, finds it for a while.
    alpha.app.state.visitors.all()[0].last_used -= 3600
    alpha.app.state.visitors.sweep()
    assert alpha.app.state.visitors.all() == []


# --- kept nowhere ---


def test_the_code_is_kept_nowhere(two, cloud, monkeypatch, caplog, capfd, tmp_path):
    alpha, _beta = two
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("DEVLOG", "1")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    prompts: list[str] = []
    monkeypatch.setattr(fake_llm, "complete_json", lambda prompt: prompts.append(prompt) or json.dumps(plan_for("alpha")))
    checked = alpha.post("/api/gcp/check")
    shown = say(alpha, "alpha wants news")
    cloud.over_after = "--data-file=-"
    half = build(alpha, "alpha", shown.json())  # Google's refusal repeats the code.
    gone = remove_all(alpha, half.json())
    [visitor] = alpha.app.state.visitors.all()
    [session] = [s for users in visitor.backend._runner.session_service.sessions.values() for chats in users.values() for s in chats.values()]
    printed = capfd.readouterr()
    places = {
        "answers": checked.text + shown.text + half.text + gone.text + sees(alpha), "log": caplog.text + printed.out + printed.err,
        "commands": json.dumps([args for args, _env in cloud.calls]), "events": json.dumps(visitor.hub.history(), default=str),
        "session": session.model_dump_json(), "visitor": repr(vars(visitor)), "list": repr(visitor.ledger.pieces),
        "developer log": repr(devlog.get_logger().records), "prompts": "".join(prompts), "this program": repr(dict(os.environ)),
    }
    assert "alpha" in places["session"] and prompts and any(env["CLOUDSDK_AUTH_ACCESS_TOKEN"] == ALPHA for _args, env in cloud.calls)
    assert [place for place, text in places.items() if ALPHA in text] == []
    assert list(tmp_path.rglob("*")) == []
    with google_code.holding(ALPHA, "alpha-project") as held:
        assert ALPHA not in repr(held)
    assert held.code == ""


# --- your own computer ---


def test_on_your_own_computer_your_login_works_as_before(monkeypatch):
    seen: list = []
    runner.set_backend(lambda args, stdin, timeout, env: seen.append((args, env)) or RunResult(list(args), 0, "[]", ""))
    try:
        monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
        with google_code.holding("", ""):
            assert runner.run(["bq", "ls"]).ok and runner.run_gcloud(["projects", "list"]).ok
            assert google_code.default_project() == "my-project" and google_code.why_stop() == ""
        assert [env for _args, env in seen] == [None, None]
    finally:
        runner.set_backend(None)


def test_on_your_own_computer_your_list_of_projects_still_counts(cloud, monkeypatch):
    monkeypatch.setenv("ALLOWED_PROJECTS", "alpha-project, another-one")
    with google_code.holding(ALPHA, "alpha-project"):
        assert google_code.allowed_projects() == "alpha-project"
    with google_code.holding(ALPHA, "beta-project"):
        assert "beta-project" not in google_code.allowed_projects()


# --- made, then no permission to watch ---


@pytest.mark.parametrize("said, left", [
    ("Create request issued for: [demo-shelf]\nWaiting for operation [projects/x/operations/1] to complete...failed.\nERROR: (gcloud.x) PERMISSION_DENIED: no access", ["unsure"]),
    ("ERROR: (gcloud.x) PERMISSION_DENIED: no access", []),
])
def test_a_create_that_was_accepted_and_then_denied_stays_on_the_list(said, left):
    fake = FakeRunner()
    book = ledger.Ledger()
    fake.on("gcloud", "artifacts", "repositories", "describe", returncode=1, stderr="ERROR: (gcloud.x) PERMISSION_DENIED: no access")
    fake.on("gcloud", "artifacts", "repositories", "create", returncode=1, stderr=said)
    runner.set_backend(fake)
    action = discover()["artifacts.create_repo"]
    try:
        params, ctx = action.params(repository="demo-shelf"), RunContext("demo-project")
        step = book.step("artifacts.create_repo", params, ctx, "demo-shelf")
        command = ["gcloud", "artifacts", "repositories", "create", "demo-shelf", "--location=us-central1", "--project=demo-project", "--repository-format=docker", "--quiet"]
        with runner.watching(step):
            runner.run(command)
    finally:
        runner.set_backend(None)
    assert [p.left for p in book.pieces] == left


def test_the_page_words_and_the_servers_are_the_same():
    page = (Path(__file__).parents[1] / "web/assets/api.js").read_text(encoding="utf-8")
    for name, words in google_code.WORDS.items():
        assert re.search(rf'{name}: "{re.escape(words)}"', page), name
    assert visitors.GONE in page
