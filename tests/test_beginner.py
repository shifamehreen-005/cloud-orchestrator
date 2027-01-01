"""What a beginner meets: no Gemini, no login, billing that is off, a reload, a busy moment."""

from __future__ import annotations

import json
import re
import threading

import google.auth.exceptions
import pytest
from fastapi.testclient import TestClient

from cloud_orchestrator import fake_llm
from orchestrator_core import gemini_key, login, runner, terminal, visitors
from orchestrator_core.registry import discover
from orchestrator_core.server import WEB_DIR, create_app
from orchestrator_core.testing import fake_runner
from test_terminal import screen  # noqa: F401
from test_visitors import OWN_KEY, another, name_of, online, say  # noqa: F401
from test_web_ui import REPO_ROOT, TWO_PIECES, FakeChat, _happy_cloud, scripted_server, yes_to

TAB = {"X-Tab": "0123456789abcdef"}


# --- Gemini does not answer ---


def _with_gemini(monkeypatch, error):
    """The real server on this computer, whose Gemini client breaks with `error`."""
    app = scripted_server(monkeypatch, [])
    monkeypatch.setattr(fake_llm, "complete_json", lambda _prompt: None)
    monkeypatch.setenv("FAKE_LLM", "0")
    monkeypatch.setattr("orchestrator_core.busy.WAITS", (0.0, 0.0))

    def broken(_make):
        raise error

    monkeypatch.setattr(gemini_key, "_own_client", broken)
    return app


class Api(Exception):
    def __init__(self, code):
        super().__init__(f"{code} PLANTED-google-words")
        self.code = code


@pytest.mark.parametrize("error, words", [
    (ValueError("No API key was provided. PLANTED-google-words"), "Gemini isn't connected"),
    (google.auth.exceptions.DefaultCredentialsError("PLANTED-google-words"), "Gemini isn't connected"),
    (google.auth.exceptions.RefreshError("PLANTED-google-words"), "Gemini isn't connected"),
    (Api(403), "Gemini isn't connected"),
    (Api(404), "`MODEL`"),
    (google.auth.exceptions.TransportError("PLANTED-google-words"), "didn't answer"),
    (Api(500), "didn't answer"),
    (Api(503), "Google is busy"),
])
def test_when_gemini_fails_the_user_hears_what_is_wrong(monkeypatch, error, words):
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        with TestClient(_with_gemini(monkeypatch, error)) as client:
            reply = say(client, "a place for photos").json()["reply"]
    assert words in reply and "rephrase" not in reply.lower() and "PLANTED" not in reply
    assert ("docs/run-it-yourself.md" in reply) is ("isn't connected" in words)


def test_an_answer_nobody_can_read_is_not_the_users_fault(monkeypatch):
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        app = scripted_server(monkeypatch, [])
        monkeypatch.setattr(fake_llm, "complete_json", lambda _prompt: "no json here")
        with TestClient(app) as client:
            reply = say(client, "a place for photos").json()["reply"]
    assert "rephrase" not in reply.lower() and "Your message is fine" in reply


def test_nothing_ever_asks_the_user_to_rephrase():
    for folder in ("cloud_orchestrator", "orchestrator_core", "web"):
        for file in (REPO_ROOT / folder).rglob("*"):
            if file.suffix in (".py", ".js", ".html") and not {"tests", ".venv"} & set(file.parts):
                assert "rephrase" not in file.read_text(encoding="utf-8").lower(), file


# --- is this computer ready? ---


def _login(monkeypatch, accounts="[]", problem="", vertex=""):
    monkeypatch.setattr(gemini_key, "own_problem", lambda _model: problem)
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", vertex)
    with fake_runner() as cloud:
        cloud.on("gcloud", "auth", "list", stdout=accounts)
        with TestClient(create_app(FakeChat, load_env=False)) as client:
            return client.post("/api/login/check").json()


ME = json.dumps([{"account": "sam@example.com", "status": "ACTIVE"}])


def test_the_page_hears_what_is_missing_and_the_one_command(monkeypatch):
    assert _login(monkeypatch, ME) == {"ready": True, "google": True, "gemini": True, "message": "", "command": ""}
    no = _login(monkeypatch, "[]", "not_connected", "true")
    assert (no["ready"], no["command"]) == (False, "gcloud auth login") and "Google Cloud" in no["message"]
    no = _login(monkeypatch, ME, "not_connected", "true")
    assert (no["google"], no["gemini"], no["command"]) == (True, False, "gcloud auth application-default login")
    no = _login(monkeypatch, ME, "not_connected")
    assert "setup_cloud.py" in no["command"] and "sam@example.com" not in str(no)
    no = _login(monkeypatch, ME, "no_answer")
    assert no["command"] == "" and "didn't answer" in no["message"] and not no["ready"]


def test_online_nobody_learns_about_the_servers_login(online):  # noqa: F811
    page, _ = online
    assert page.post("/api/login/check").status_code == 404


def test_the_terminal_says_the_same(screen, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gemini_key, "own_problem", lambda _model: "not_connected")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    with fake_runner() as cloud:
        cloud.on("gcloud", "auth", "list", stdout=ME)
        terminal.google_login()
    assert "signed in" in screen.getvalue() and "gcloud auth application-default login" in screen.getvalue()
    assert login.DOCS.rpartition("/")[2] == "run-it-yourself.md"


# --- a plan that is blocked ---


def _billing(cloud, on):
    cloud.on("gcloud", "billing", "projects", "describe", stdout=json.dumps({"projectId": "demo-project", "billingEnabled": on, "billingAccountName": "billingAccounts/A" if on else ""}))


def test_a_blocked_plan_can_be_checked_again_without_a_new_plan(monkeypatch):
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        _billing(cloud, False)
        with TestClient(scripted_server(monkeypatch, [TWO_PIECES])) as client:
            shown = say(client, "a place for photos and a mailbox").json()
            assert shown["blocked"]["code"] == "no_billing" and not shown["agree_text"]
            still = client.post("/api/plan/check").json()
            assert still["blocked"]["code"] == "no_billing" and still["plan_steps"] == shown["plan_steps"]
            _billing(cloud, True)
            fine = client.post("/api/plan/check").json()  # Gemini has no answers left, so it was not asked.
            assert fine["blocked"] is None and fine["plan_steps"] == shown["plan_steps"] and fine["agree_text"]
            assert [m["role"] for m in fine["messages"]] == ["user", "assistant"]
            assert not any("create" in c for c in cloud.commands)
            done = client.post("/api/chat", json=yes_to(fine)).json()
            assert {r["status"] for r in done["results"]} == {"created"}


def test_checking_again_without_a_blocked_plan_changes_nothing(monkeypatch):
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        with TestClient(scripted_server(monkeypatch, [TWO_PIECES])) as client:
            assert client.post("/api/plan/check").json()["plan_steps"] == []
            shown = say(client, "a place for photos and a mailbox").json()
            assert client.post("/api/plan/check").json()["plan_id"] == shown["plan_id"]


# --- a reload online ---


def _reload(page):
    """What the browser sends when the page is loaded again."""
    page.post("/api/session/end", headers=TAB)


def test_a_reload_keeps_the_chat_for_that_tab_only(online):  # noqa: F811
    page, now = online
    page.post("/api/session/start", headers=TAB)
    name = name_of(page)
    [visitor] = page.app.state.visitors.all()
    visitor.messages.append({"role": "user", "text": "alpha"})
    _reload(page)
    assert page.get("/api/snapshot", headers={"X-Tab": "another-tab"}).json()["empty"]  # Somebody else at this computer.
    assert page.get("/api/snapshot").json()["empty"]
    assert page.get("/api/snapshot", headers=TAB).json()["messages"]
    assert page.post("/api/session/start", headers=TAB).json()["messages"] and name_of(page) == name
    _reload(page)
    now[0] += visitors.AWAY_S + 1
    page.app.state.visitors.sweep()
    assert page.app.state.visitors.all() == []


def test_a_build_goes_on_to_the_end_of_its_piece_and_the_tab_hears_about_it(monkeypatch):
    app = scripted_server(monkeypatch, [TWO_PIECES])
    with fake_runner() as cloud, TestClient(app) as page:
        _happy_cloud(cloud)
        page.headers.update(TAB)
        shown = say(page, "a place for photos and a mailbox").json()
        begun, go_on = threading.Event(), threading.Event()

        def slow(args, stdin, timeout, env):
            if "create" in args:
                begun.set()
                assert go_on.wait(20)
            return cloud(args, stdin, timeout, env)

        runner.set_backend(slow)
        build = threading.Thread(target=another(page).post, args=("/api/chat",), kwargs={"json": yes_to(shown), "headers": TAB, "cookies": dict(page.cookies)})
        build.start()
        assert begun.wait(20)
        _reload(page)
        assert page.post("/api/session/start").json()["busy"] is True
        go_on.set()
        build.join(20)
        snap = page.get("/api/snapshot").json()
    made = [p["name"] for p in snap["standing"]]
    assert made == ["demo-photos"]  # It stopped after the piece it was on, as the page promised.
    assert not snap["busy"] and snap["standing"][0]["can_remove"]
    assert app.state.visitors.all()[0].away == ""


# --- a busy moment ---


def test_ten_checks_from_one_address_wait_and_the_eleventh_hears_why(online, monkeypatch):  # noqa: F811
    page, _ = online
    go_on, got = threading.Event(), []

    def check():
        go_on.wait(20)
        return {"ok": True, "message": "", "projects": [], "project": "", "billing": None}

    monkeypatch.setattr("orchestrator_core.google_code.check", check)
    threads = [threading.Thread(target=lambda: got.append(another(page).post("/api/gcp/check"))) for _ in range(11)]
    for thread in threads:
        thread.start()
    for _ in range(500):
        if got:
            break
        threading.Event().wait(0.02)
    assert [a.status_code for a in got] == [409] and "Wait a moment" in got[0].text
    go_on.set()
    for thread in threads:
        thread.join(20)
    assert [a.status_code for a in got].count(200) == 10


def test_a_check_that_did_not_happen_says_so(monkeypatch):
    with fake_runner() as cloud:
        cloud.on("gcloud", "projects", "list", returncode=1, stderr="ERROR: no network")
        with TestClient(create_app(FakeChat, load_env=False), headers=OWN_KEY) as page:
            answer = page.post("/api/gcp/check").json()
            assert answer["ok"] is False and answer["not_checked"] is True  # So the page keeps what was pasted.
            cloud.on("gcloud", "projects", "list", stdout="[]")
            assert not page.post("/api/gcp/check").json().get("not_checked")


# --- the same answer twice ---


def test_the_same_long_answer_is_not_said_twice_in_a_row(monkeypatch):
    long = "A bucket keeps files such as photos. " * 10
    answers = [{"kind": "answer", "reply": long}] * 3 + [{"kind": "answer", "reply": "A topic passes messages on. " * 10}, {"kind": "answer", "reply": long}]
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        with TestClient(scripted_server(monkeypatch, answers)) as client:
            first, second, third, other, again = (say(client, "what is a bucket?").json()["reply"] for _ in range(5))
    assert "keeps files" in first and second == third and "still stands" in second and len(second) < 160
    assert "passes messages" in other and "keeps files" in again


# --- numbers on the pages ---


def test_the_pages_count_what_the_program_can_do(monkeypatch):
    names = list(discover())
    actions, services = len(names), len({name.partition(".")[0] for name in names})
    with TestClient(create_app(FakeChat, load_env=False)) as client:
        assert f"{actions} actions across {services} services" in client.get("/tech").text
        assert not any("{{" in client.get(path).text for path in ("/", "/build", "/tech", "/tests", "/sources"))
    for file in (*WEB_DIR.glob("*.html"), WEB_DIR / "assets" / "results.json", REPO_ROOT / "README.md", *(REPO_ROOT / "docs").glob("*.md")):
        for number, what in re.findall(r"\b(\d+) (actions|services)\b", file.read_text(encoding="utf-8")):
            assert file.suffix == ".md" and int(number) == {"actions": actions, "services": services}[what], file
