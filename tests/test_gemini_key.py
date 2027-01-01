"""A visitor's own Gemini key is used for their request only, and is kept nowhere."""

from __future__ import annotations

import contextvars
import gc
import json
import logging
import threading
import weakref

import google.auth
import httpx
import pytest
from fastapi.testclient import TestClient
from google import genai

from cloud_orchestrator import fake_llm
from orchestrator_core import devlog, gemini_key
from orchestrator_core.testing import fake_runner
from test_visitors import OWN_KEY, another, plan_for, say, sees
from test_web_ui import _happy_cloud, scripted_server, yes_to

# Made up, and built from pieces so that no scanner takes them for real ones.
ALPHA, BETA, SERVERS = ("AI" + "zaSy" + word * 5 for word in ("Alpha00", "Beta000", "Server0"))
BAD_KEY = {"code": 400, "status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}


def key(value: str) -> dict:
    return {"X-Gemini-Key": value}


def error(code: int, status: str, **more) -> httpx.Response:
    return httpx.Response(code, json={"error": {"code": code, "status": status, **more}})


class FakeGemini:
    """Answers in place of Google, below Google's own client. `answer` can be changed by a test."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answer = self.plan

    def __call__(self, _transport, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)

    @staticmethod
    def plan(request: httpx.Request) -> httpx.Response:
        text = json.dumps(plan_for("alpha" if b"alpha" in request.content else "beta"))
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}]})

    @property
    def keys(self) -> list[str]:
        return [request.headers.get("x-goog-api-key", "") for request in self.requests]


@pytest.fixture
def gemini(monkeypatch):
    fake = FakeGemini()
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda transport, request: fake(transport, request))
    monkeypatch.setattr("orchestrator_core.busy.WAITS", (0.0, 0.0))
    return fake


@pytest.fixture
def two(monkeypatch, gemini):
    """Two visitors online, on a server that has a key and a Google login of its own."""
    app = scripted_server(monkeypatch, [])
    monkeypatch.setattr(fake_llm, "complete_json", lambda _prompt: None)

    def never(*_args, **_kwargs):
        raise AssertionError("the server's own login was used")

    monkeypatch.setattr(google.auth, "default", never)
    monkeypatch.setattr(fake_llm.ScriptedLlm, "generate_content_async", never)  # No helper agent asks a model.
    monkeypatch.setenv("FAKE_LLM", "0")
    monkeypatch.setenv("PUBLIC", "1")
    monkeypatch.setenv("GOOGLE_API_KEY", SERVERS)
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    with fake_runner() as cloud, TestClient(app, base_url="https://testserver") as alpha:
        _happy_cloud(cloud)
        beta = keyless(alpha)
        alpha.headers.update({**OWN_KEY, **key(ALPHA)})
        beta.headers.update(key(BETA))
        yield alpha, beta


def keyless(page: TestClient) -> TestClient:
    """One more browser, without a key."""
    made = another(page)
    del made.headers["X-Gemini-Key"]
    return made


def code(answer) -> tuple[int, str]:
    return answer.status_code, answer.json()["error"]["code"]


# --- whose key ---


def test_the_key_goes_to_gemini_in_a_header_only(two, gemini):
    alpha, _beta = two
    shown = say(alpha, "alpha wants news").json()
    assert [step["name"] for step in shown["plan_steps"]] == ["demo-alpha-login", "demo-alpha-news"]
    [request] = gemini.requests
    assert request.url.host == "generativelanguage.googleapis.com"
    assert request.headers["x-goog-api-key"] == ALPHA
    assert ALPHA not in str(request.url) and ALPHA.encode() not in request.content
    built = alpha.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"value": "DummyPass-alpha9"}}}).json()
    assert [r["status"] for r in built["results"]] == ["created", "created"]
    assert len(gemini.requests) == 1  # A yes asks no model.


def test_two_visitors_at_the_same_moment_never_swap_keys(two, gemini):
    both = threading.Barrier(2)

    def together(request):
        both.wait(20)  # Neither gets an answer before both have asked.
        return FakeGemini.plan(request)

    gemini.answer = together
    answers: dict = {}
    for _round in range(3):
        turns = [threading.Thread(target=lambda who=who, page=page: answers.update({who: say(page, f"{who} wants news")}))
                 for who, page in zip(("alpha", "beta"), two)]
        for turn in turns:
            turn.start()
        for turn in turns:
            turn.join(30)
        assert [answers[who].status_code for who in ("alpha", "beta")] == [200, 200]
    sent = {(request.headers["x-goog-api-key"], b"alpha" in request.content) for request in gemini.requests}
    assert len(gemini.requests) == 6 and sent == {(ALPHA, True), (BETA, False)}


def test_the_next_request_does_not_have_the_key_of_the_last(two, gemini):
    alpha, _beta = two
    say(alpha, "alpha wants news")
    del alpha.headers["X-Gemini-Key"]
    assert code(say(alpha, "alpha wants more")) == (400, "no_key")
    assert gemini.keys == [ALPHA]


# --- online without a key ---


@pytest.mark.parametrize("sent", [{}, key(""), key("  ")])
def test_online_without_a_key_nothing_runs(two, gemini, sent):
    page = keyless(two[0])
    for answer in (page.post("/api/chat", json={"message": "alpha wants news"}, headers=sent), page.post("/api/key/check", headers=sent)):
        assert code(answer) == (400, "no_key")
        assert answer.json()["error"]["message"] == "Add your Gemini key first."
    assert gemini.requests == [] and page.app.state.visitors.all() == []


def test_online_the_servers_login_is_refused_at_the_last_door_too(two, gemini):
    with pytest.raises(gemini_key.Problem):
        gemini_key.ask("gemini-x", "hi")
    with gemini_key.holding(ALPHA):
        pass
    with pytest.raises(gemini_key.Problem):
        gemini_key.ask("gemini-x", "hi")
    assert gemini.requests == []


def test_a_key_that_was_dropped_is_not_replaced_by_the_computers_own(gemini, monkeypatch):
    """A thread that outlives its request, also on your own computer."""
    monkeypatch.setenv("GOOGLE_API_KEY", SERVERS)
    seen: list = []
    late = threading.Event()

    def thread(context):
        late.wait(20)
        try:
            context.run(gemini_key.ask, "gemini-x", "hi")
        except Exception as problem:
            seen.append(type(problem))

    with gemini_key.holding(ALPHA):
        running = threading.Thread(target=thread, args=(contextvars.copy_context(),))
        running.start()
    late.set()
    running.join(20)
    assert seen == [gemini_key.Problem] and gemini.requests == []


# --- your own computer ---


def test_on_your_own_computer_its_settings_still_work(two, gemini, monkeypatch):
    monkeypatch.delenv("PUBLIC")
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI")
    page = keyless(two[0])
    assert say(page, "alpha wants news").json()["plan_steps"]
    assert gemini.keys == [SERVERS]
    assert say(page, "alpha wants news").status_code == 200
    page.headers.update(key(ALPHA))
    say(page, "alpha wants news")
    assert gemini.keys == [SERVERS, SERVERS, ALPHA]  # A key that was given wins.


# --- a key that does not work ---


@pytest.mark.parametrize("no, status, name, words", [
    (error(**BAD_KEY, message=f"API key not valid: {ALPHA}"), 400, "bad_key", "That Gemini key didn't work. Check it and paste it again."),
    (error(401, "UNAUTHENTICATED", message=ALPHA), 400, "bad_key", "That Gemini key didn't work. Check it and paste it again."),
    (error(403, "PERMISSION_DENIED", message=ALPHA), 400, "bad_key", "That Gemini key didn't work. Check it and paste it again."),
    (error(429, "RESOURCE_EXHAUSTED", message=ALPHA), 429, "no_quota", "Your Gemini key has run out of uses for now. Try again later, or use another key."),
])
def test_a_refused_key_gives_our_own_words(two, gemini, caplog, no, status, name, words):
    alpha, _beta = two
    caplog.set_level(logging.DEBUG)
    gemini.answer = lambda _request: no
    answer = say(alpha, "alpha wants news")
    assert code(answer) == (status, name) and answer.json()["error"]["message"] == words
    assert len(gemini.requests) == (3 if name == "no_quota" else 1)  # A wrong key is not tried again.
    checked = alpha.post("/api/key/check")
    assert checked.json() == {"ok": False, "message": words}
    assert ALPHA not in caplog.text + answer.text + checked.text + sees(alpha)
    gemini.answer = gemini.plan
    assert say(alpha, "alpha wants news").json()["plan_steps"]


def test_any_other_trouble_is_not_blamed_on_the_key(two, gemini, caplog):
    alpha, _beta = two
    caplog.set_level(logging.DEBUG)
    gemini.answer = lambda _request: error(500, "INTERNAL", message=f"broke on {ALPHA}")
    answer = say(alpha, "alpha wants news")
    assert answer.status_code == 200 and answer.json()["reply"]
    checked = alpha.post("/api/key/check").json()
    assert checked == {"ok": False, "message": "We couldn't check your key just now. Try again in a minute.", "not_checked": True}
    asked = b"".join(request.content for request in gemini.requests)
    assert ALPHA not in caplog.text + answer.text + sees(alpha) and ALPHA.encode() not in asked


def test_a_busy_gemini_that_answers_the_second_time_is_fine(two, gemini):
    alpha, _beta = two
    replies = [error(429, "RESOURCE_EXHAUSTED")]
    gemini.answer = lambda request: replies.pop() if replies else gemini.plan(request)
    assert say(alpha, "alpha wants news").json()["plan_steps"]


@pytest.mark.parametrize("odd", ["short", "two words " * 3, "x" * 600, b"caf\xe9" * 8])
def test_what_cannot_be_a_key_is_never_sent(two, gemini, odd):
    page = keyless(two[0])
    assert code(page.post("/api/chat", json={"message": "alpha wants news"}, headers={"X-Gemini-Key": odd})) == (400, "bad_key")
    assert gemini.requests == []


# --- the check ---


def test_the_check_asks_gemini_with_that_key_and_makes_nothing(two, gemini):
    alpha, _beta = two
    gemini.answer = lambda _request: httpx.Response(200, json={"name": "models/x"})
    assert alpha.post("/api/key/check").json() == {"ok": True, "message": ""}
    [request] = gemini.requests
    assert request.method == "GET" and request.headers["x-goog-api-key"] == ALPHA  # Reading a model's card costs nothing.
    assert ALPHA not in str(request.url)


def test_checks_count_as_messages_so_nobody_can_try_keys_all_day(two, gemini, monkeypatch):
    alpha, _beta = two
    monkeypatch.setattr("orchestrator_core.visitors.MESSAGES_A_MINUTE", 2)
    gemini.answer = lambda _request: error(**BAD_KEY)
    assert [alpha.post("/api/key/check").status_code for _ in range(3)] == [200, 200, 429]


def test_the_fake_gemini_mode_checks_no_key(two, gemini, monkeypatch):
    monkeypatch.setenv("FAKE_LLM", "1")
    assert two[0].post("/api/key/check").json()["ok"] is True
    assert gemini.requests == []


# --- kept nowhere ---


def test_the_key_is_kept_nowhere(two, gemini, monkeypatch, caplog, capfd, tmp_path):
    alpha, _beta = two
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("DEVLOG", "1")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    clients, real = [], genai.Client.__init__

    def noted(client, **options):
        clients.append(weakref.ref(client))
        real(client, **options)

    monkeypatch.setattr(genai.Client, "__init__", noted)
    gemini.answer = lambda _request: error(401, "UNAUTHENTICATED")
    say(alpha, "alpha wants news")
    gemini.answer = gemini.plan
    answer = say(alpha, "alpha wants news")
    built = alpha.post("/api/chat", json={**yes_to(answer.json()), "secrets": {"s1": {"value": "DummyPass-alpha9"}}})
    [visitor] = alpha.app.state.visitors.all()
    [session] = [s for users in visitor.backend._runner.session_service.sessions.values() for chats in users.values() for s in chats.values()]
    printed = capfd.readouterr()
    places = {
        "answers": answer.text + built.text + sees(alpha), "log": caplog.text + printed.out + printed.err,
        "events": json.dumps(visitor.hub.history(), default=str), "session": session.model_dump_json(),
        "developer log": repr(devlog.get_logger().records), "visitor": repr(vars(visitor)),
        "prompts": "".join(request.content.decode() for request in gemini.requests), "files": "".join(p.read_text("utf-8", "replace") for p in tmp_path.rglob("*") if p.is_file()),
    }
    assert places["session"].count("alpha") and places["events"] != "[]"
    assert [place for place, text in places.items() if ALPHA in text] == []
    gemini.requests.clear()
    del visitor, session
    gc.collect()
    assert [ref() for ref in clients] == [None, None]


def test_the_holder_does_not_show_the_key():
    with gemini_key.holding(ALPHA) as held:
        assert ALPHA not in repr(held) + str(held)
    assert ALPHA not in repr([getattr(held, name) for name in held.__slots__])


# --- how long it thinks ---


@pytest.mark.parametrize("model, setting, level", [
    ("gemini-3.5-flash-lite", None, "MINIMAL"), ("gemini-3.8-flash", None, "LOW"), ("gemini-helium", None, "LOW"), ("publishers/google/models/gemini-3.5-flash-lite", None, "MINIMAL"),
    ("gemini-2.5-flash-lite", None, None), ("something-else", None, None),
    ("gemini-3.5-flash-lite", "medium", "MEDIUM"), ("gemini-2.5-flash-lite", " Low ", "LOW"), ("gemini-3.8-flash", "default", None), ("gemini-3.8-flash", "a lot", None),
])
def test_one_setting_says_how_much_gemini_thinks(gemini, monkeypatch, model, setting, level):
    monkeypatch.delenv("GEMINI_THINKING", raising=False)
    if setting:
        monkeypatch.setenv("GEMINI_THINKING", setting)
    with gemini_key.holding(ALPHA):
        gemini_key.ask(model, "alpha wants news")
    sent = json.loads(gemini.requests[-1].content)
    thinking = sent.get("generationConfig", {}).get("thinkingConfig", {})
    assert list(thinking.values()) == ([level] if level else [])  # Google's client picks the spelling of the name.


def test_the_log_says_how_long_gemini_took_and_nothing_about_the_visitor(gemini, caplog):
    with caplog.at_level("INFO"), gemini_key.holding(ALPHA):
        gemini_key.ask("gemini-3.5-flash-lite", "alpha wants news")
    [line] = [r.getMessage() for r in caplog.records if r.name == "orchestrator_core.gemini_key"]
    assert "gemini-3.5-flash-lite" in line and "thinking=minimal" in line and " s" in line
    assert ALPHA not in line and "news" not in line
