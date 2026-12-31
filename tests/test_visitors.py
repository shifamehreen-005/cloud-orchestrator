"""Every visitor has a chat of their own: its events, plan, pieces and passwords reach nobody else."""

from __future__ import annotations

import gc
import json
import re
import threading
import weakref

import pytest
from fastapi.testclient import TestClient

from cloud_orchestrator import fake_llm
from orchestrator_core import devlog, events, ledger, runner, visitors
from orchestrator_core.server import create_app
from orchestrator_core.testing import fake_runner
from test_web_ui import FakeChat, _happy_cloud, scripted_server, yes_to

# Online nothing runs without these.
OWN_KEY = {"X-Gemini-Key": "PLANTED-gemini-value-1", "X-Gcp-Token": "PLANTED-cloud-code-123", "X-Gcp-Project": "demo-project"}
TYPED = {"alpha": "DummyPass-alpha9", "beta": "DummyPass-beta9"}


def plan_for(who: str) -> dict:
    return {"kind": "plan", "steps": [
        {"id": "s1", "action": "secret_manager.create_secret", "params": {"secret_id": f"demo-{who}-login"}, "depends_on": []},
        {"id": "s2", "action": "pubsub.create_topic", "params": {"topic": f"demo-{who}-news"}, "depends_on": ["s1"]},
    ]}


def another(first: TestClient) -> TestClient:
    """A second browser on the same running server."""
    made = TestClient(first.app, base_url=str(first.base_url), headers=OWN_KEY)
    made.portal = first.portal
    return made


def say(client, text, **more):
    return client.post("/api/chat", json={"message": text, **more})


def sees(client) -> str:
    return client.get("/api/snapshot").text + client.get("/dag").text


@pytest.fixture
def two(monkeypatch):
    """Two visitors on the real server and agents. The fake Gemini answers each with their own plan."""
    app = scripted_server(monkeypatch, [])
    monkeypatch.setattr(fake_llm, "complete_json", lambda prompt: json.dumps(plan_for("alpha" if "alpha" in prompt else "beta")))
    with fake_runner() as cloud, TestClient(app) as alpha:
        _happy_cloud(cloud)
        yield alpha, another(alpha), cloud


@pytest.fixture
def online(monkeypatch):
    """A site that is online, with a clock the test can move."""
    monkeypatch.setenv("PUBLIC", "1")
    now = [1000.0]
    monkeypatch.setattr(visitors, "_now", lambda: now[0])
    with TestClient(create_app(FakeChat, load_env=False), base_url="https://testserver", headers=OWN_KEY) as page:
        yield page, now


# --- the cookie ---


def test_the_cookie_names_the_chat_and_scripts_cannot_read_it(monkeypatch):
    with TestClient(create_app(FakeChat, load_env=False), base_url="http://localhost:8960") as page:
        cookie = page.post("/api/session/start").headers["set-cookie"]
        assert re.fullmatch(r"chat_8960=[\w-]{43}; Path=/; HttpOnly; SameSite=Strict", cookie)
        assert "set-cookie" not in page.post("/api/session/start").headers  # The same chat goes on.
    monkeypatch.setenv("PUBLIC", "1")
    with TestClient(create_app(FakeChat, load_env=False), base_url="https://testserver") as page:
        cookie = page.post("/api/session/start").headers["set-cookie"]
        assert re.fullmatch(r"__Host-chat=[\w-]{43}; Path=/; HttpOnly; SameSite=Strict; Secure", cookie)


def test_a_name_the_server_did_not_give_is_never_used(online):
    page, _ = online
    page.cookies.set("__Host-chat", "chosen-by-somebody-else", domain="testserver.local")
    answer = page.post("/api/session/start")
    assert "set-cookie" in answer.headers and "chosen-by-somebody-else" not in answer.headers["set-cookie"]


def test_looking_makes_no_chat(online):
    page, _ = online
    for path in ("/", "/build", "/api/config", "/api/snapshot", "/dag", "/events"):
        answer = page.get(path)
        assert answer.status_code < 300 and "set-cookie" not in answer.headers, path
    assert page.app.state.visitors.all() == []


def test_no_answer_about_a_chat_is_kept_on_the_way(online):
    page, _ = online
    for answer in (page.post("/api/session/start"), page.get("/api/snapshot"), say(page, "hi"), page.get("/dag")):
        assert answer.headers["cache-control"] == "no-store"


# --- two at once ---


def test_two_visitors_at_once_never_see_each_other(two):
    alpha, beta, cloud = two
    gate, inside = threading.Event(), threading.Event()

    def google(args, stdin, timeout, env):
        if "demo-alpha-news" in args and "create" in args:
            inside.set()
            assert gate.wait(20)
        return cloud(args, stdin, timeout, env)

    plans = {"alpha": say(alpha, "alpha wants news").json(), "beta": say(beta, "beta wants news").json()}
    runner.set_backend(google)
    done: dict = {}

    def build(who, client):
        done[who] = say(client, plans[who]["agree_text"], plan_id=plans[who]["plan_id"], plan_hash=plans[who]["plan_hash"],
                        secrets={"s1": {"value": TYPED[who]}}).json()

    slow = threading.Thread(target=build, args=("alpha", alpha))
    slow.start()
    try:
        assert inside.wait(20)
        build("beta", beta)  # Finishes while alpha's build still waits.
        assert "alpha" not in done
        assert alpha.get("/api/snapshot").json()["busy"] is True
        middle = sees(beta)
    finally:
        gate.set()
        slow.join(20)
    for who, client, other in (("alpha", alpha, "beta"), ("beta", beta, "alpha")):
        assert [r["status"] for r in done[who]["results"]] == ["created", "created"]
        assert [p["name"] for p in done[who]["standing"]] == [f"demo-{who}-login", f"demo-{who}-news"]
        heard = json.dumps(done[who]["progress"])
        assert f"demo-{who}-news" in heard
        everything = json.dumps(done[who]) + sees(client) + (middle if who == "beta" else "")
        assert other not in everything.lower()
        assert TYPED["alpha"] not in everything and TYPED["beta"] not in everything


def test_the_yes_and_the_pieces_of_one_visitor_are_no_use_to_another(two):
    alpha, beta, cloud = two
    shown = say(alpha, "alpha wants news").json()
    say(beta, "beta wants news")
    before = len(cloud.commands)
    stolen = beta.post("/api/chat", json=yes_to(shown)).json()
    assert stolen["plan_changed"] is True and len(cloud.commands) == before
    built = say(alpha, shown["agree_text"], plan_id=shown["plan_id"], plan_hash=shown["plan_hash"], secrets={"s1": {"value": TYPED["alpha"]}}).json()
    ids = [p["id"] for p in built["standing"]]
    assert len(ids) == 2
    before = len(cloud.commands)
    answer = beta.post("/api/cleanup", json={"ids": ids, "confirm": True, "list_hash": built["standing_hash"]})
    assert (answer.status_code, answer.json()["error"]["code"]) == (400, "unknown_piece") and len(cloud.commands) == before
    beta.post("/api/session/reset")
    beta.post("/api/session/end")
    assert [p["id"] for p in alpha.get("/api/snapshot").json()["standing"]] == ids


def test_an_event_outside_any_chat_reaches_no_visitor(online):
    page, _ = online
    page.post("/api/session/start")
    events.emit("info", "worker", "nobody's news")
    assert page.get("/api/snapshot").json()["progress"] == []


def test_one_turn_at_a_time(two, monkeypatch):
    alpha, _beta, _cloud = two
    thinking, go_on = threading.Event(), threading.Event()

    def slow(_prompt):
        thinking.set()
        assert go_on.wait(20)
        return json.dumps(plan_for("alpha"))

    monkeypatch.setattr(fake_llm, "complete_json", slow)
    alpha.post("/api/session/start")
    first: list = []
    turn = threading.Thread(target=lambda: first.append(say(alpha, "alpha wants news")))
    turn.start()
    try:
        assert thinking.wait(20)
        for answer in (say(alpha, "alpha again"), alpha.post("/api/session/reset"),
                       alpha.post("/api/cleanup", json={"ids": ["x"], "confirm": True, "list_hash": ""})):
            assert (answer.status_code, answer.json()["error"]["code"]) == (409, "busy")
    finally:
        go_on.set()
        turn.join(20)
    assert first[0].status_code == 200 and len(first[0].json()["messages"]) == 2


# --- the end of a chat ---


def test_the_end_forgets_everything(two):
    alpha, _beta, _cloud = two
    say(alpha, "alpha wants news")
    [visitor] = alpha.app.state.visitors.all()
    kept = [weakref.ref(visitor), weakref.ref(visitor.backend), weakref.ref(visitor.backend._runner.session_service)]
    del visitor
    assert alpha.post("/api/session/end").json() == {"ok": True}
    assert alpha.app.state.visitors.all() == []
    gc.collect()
    assert [ref() for ref in kept] == [None, None, None]
    assert alpha.get("/api/snapshot").json()["empty"] is True
    gone = say(alpha, "alpha, go on")
    assert (gone.status_code, gone.json()["error"]["code"]) == (410, "session_gone")
    assert say(alpha, "alpha wants news").status_code == 200  # That answer came with a new chat.


def test_ending_nothing_is_fine(online):
    page, _ = online
    assert page.post("/api/session/end").json() == {"ok": True}


def test_starting_over_erases_the_old_chat_from_the_agents_too(two):
    alpha, _beta, _cloud = two
    say(alpha, "alpha wants news")
    [visitor] = alpha.app.state.visitors.all()
    sessions = visitor.backend._runner.session_service
    assert "alpha" in repr(sessions.__dict__)
    assert alpha.post("/api/session/reset").json()["empty"] is True
    assert "alpha" not in repr(sessions.__dict__)
    assert alpha.app.state.visitors.all() == [visitor]


def test_thirty_idle_minutes_end_it_online(online):
    page, now = online
    say(page, "hi")
    now[0] += 29 * 60
    assert page.get("/api/snapshot").json()["messages"]
    now[0] += 29 * 60
    assert page.get("/api/snapshot").json()["messages"]  # Each use starts the count again.
    now[0] += 30 * 60 + 1
    page.app.state.visitors.sweep()
    assert page.app.state.visitors.all() == []
    assert say(page, "still there?").json()["error"]["code"] == "session_gone"


def test_a_turn_that_takes_long_is_not_idle(online):
    page, now = online
    page.post("/api/session/start")
    [visitor] = page.app.state.visitors.all()

    async def slow(_text):
        now[0] += 3600
        page.app.state.visitors.sweep()
        return "done"

    visitor.backend.send = slow
    assert say(page, "hi").json()["reply"] == "done"
    assert page.get("/api/snapshot").json()["messages"]


def test_on_your_own_computer_a_break_ends_nothing(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(visitors, "_now", lambda: now[0])
    with TestClient(create_app(FakeChat, load_env=False)) as page:
        say(page, "hi")
        now[0] += 24 * 3600
        page.app.state.visitors.sweep()
        assert page.get("/api/snapshot").json()["messages"]


def test_the_stream_of_a_chat_that_ended_stops(online):
    page, _ = online
    page.post("/api/session/start")
    [visitor] = page.app.state.visitors.all()
    seen: list = []
    listener = threading.Thread(target=lambda: seen.append(page.get("/events").text))
    listener.start()
    for _ in range(200):
        if visitor.hub._queues:
            break
        threading.Event().wait(0.02)
    page.post("/api/session/end")
    listener.join(5)
    assert seen and "event stream ready" in seen[0]


# --- limits ---


def test_too_many_messages_in_a_minute(online):
    page, now = online
    for _ in range(visitors.MESSAGES_A_MINUTE):
        assert say(page, "hi").status_code == 200
    answer = say(page, "hi")
    assert (answer.status_code, answer.json()["error"]["code"]) == (429, "too_many")
    other = another(page)
    assert say(other, "hi").status_code == 200
    now[0] += 61
    assert say(page, "hi").status_code == 200


def test_when_the_site_is_full_only_an_unused_chat_makes_room(online, monkeypatch):
    page, now = online
    monkeypatch.setattr(visitors, "MOST_VISITORS", 2)
    say(page, "hi")
    unused = another(page)
    unused.post("/api/session/start")
    now[0] += 1
    third = another(page)
    assert say(third, "hi").status_code == 200
    answer = say(another(page), "hi")
    assert (answer.status_code, answer.json()["error"]["code"]) == (503, "full")
    assert page.get("/api/snapshot").json()["messages"] and third.get("/api/snapshot").json()["messages"]


def test_only_a_few_builds_at_once(two, monkeypatch):
    alpha, beta, cloud = two
    monkeypatch.setattr(visitors, "MOST_BUILDS", 1)
    shown = say(beta, "beta wants news").json()
    before = len(cloud.commands)
    everyone = alpha.app.state.visitors
    with everyone.building():
        assert say(alpha, "alpha wants news").status_code == 200  # Planning is no build.
        answer = beta.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"value": TYPED["beta"]}}})
        assert (answer.status_code, answer.json()["error"]["code"]) == (503, "busy")
        assert [c for c in cloud.commands[before:] if "create" in c] == []
    again = beta.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"value": TYPED["beta"]}}}).json()
    assert [r["status"] for r in again["results"]] == ["created", "created"]  # The plan still waited.


# --- what stays on the computer ---


def test_online_nothing_is_written_or_kept(two, monkeypatch):
    alpha, _beta, _cloud = two
    monkeypatch.setenv("PUBLIC", "1")
    alpha.base_url = "https://testserver"
    alpha.headers.update(OWN_KEY)
    devlog.get_logger().reset()
    shown = say(alpha, "alpha wants news").json()
    built = alpha.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"value": TYPED["alpha"]}}}).json()
    assert len(built["standing"]) == 2 and built["cleanup"] == {"command": "", "earlier": 0}
    monkeypatch.delenv("PUBLIC")
    assert not ledger.default_path().exists()
    assert devlog.get_logger().records == []
