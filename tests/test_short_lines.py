"""What the terminal shows while the server works: short lines, one emoji each, and no logs."""

import io
import logging
import time

import pytest
from fastapi.testclient import TestClient

from orchestrator_core import events, ledger, server, terminal
from orchestrator_core.clean_up import Result
from orchestrator_core.testing import fake_runner
from test_terminal import piece, screen  # noqa: F401
from test_web_ui import PASSWORD, TWO_PIECES, FakeChat, _happy_cloud, scripted_server, yes_to


@pytest.fixture
def lines(screen):  # noqa: F811
    stop = events.subscribe(terminal.progress)
    yield lambda: [line for line in screen.getvalue().splitlines() if line]
    stop()


@pytest.mark.parametrize("every_s", [events.EVERY_S, 0.002], ids=["quick", "slow"])
def test_a_whole_build_in_short_lines(monkeypatch, lines, screen, every_s):  # noqa: F811
    monkeypatch.setattr(events, "EVERY_S", every_s)  # On a busy computer any part can wait, and the count then comes and goes.
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        cloud.on("gcloud", "pubsub", "topics", "create", returncode=1, stderr="ERROR: PERMISSION_DENIED: you may not make topics")
        with TestClient(scripted_server(monkeypatch, [TWO_PIECES])) as client:
            shown = client.post("/api/chat", json={"message": "a place for photos and a mailbox"}).json()
            planned = on_screen(screen.getvalue())
            client.post("/api/chat", json=yes_to(shown))
    built = [line for line in on_screen(screen.getvalue())[len(planned):] if line[0] not in "🧠🔍"]
    # The mailbox also gets a subscription.
    assert [line for line in planned if line[0] in "🧠🔍📋✋"] == [
        "🧠 Thinking", "🔍 Checking the plan", "📋 Plan ready: 3 pieces", "✋ Waiting for your yes"]
    assert planned[-1] == "✋ Waiting for your yes"
    assert built[0].startswith("🔧 Building ") and built[1].startswith("✅ Built ") and "demo-photos" in built[0] and "demo-photos" in built[1]
    assert any(line.startswith("❌ Failed: Message topic: demo-found. Google says this account is not allowed to do this.") for line in built)
    assert not any("PERMISSION_DENIED" in line for line in built)
    assert "❌ Failed: Subscription. Something it needs was not built." in built
    assert any("Still in your Google Cloud" in line for line in built)
    assert not any("{" in line or "INFO" in line for line in planned + built)


@pytest.mark.parametrize("status, data, said", [
    ("created", {}, "✅ Built"),
    ("exists_owned", {}, "✅ Already there"),
    ("exists_owned", {"outcome": "not_saved"}, "⚠️ Already there, and the new password was not saved"),
    ("created", {"outcome": "asked"}, "⏳ Google is still working on"),
    ("deleted", {"outcome": "removed"}, "🧹 Removed"),
    ("deleted", {"outcome": "gone"}, "🧹 Already gone"),
    ("failed", {"why": "no permission\nmore"}, "❌ Failed"),
])
def test_every_end_of_a_piece(lines, status, data, said):
    events.emit("step_end", "gcloud", f"{status} demo-x", action="storage.create_bucket", status=status, data={"resource": "demo-x", **data})
    [line] = lines()
    assert line.startswith(said) and "demo-x" in line and "more" not in line
    assert ("no permission" in line) is (status == "failed")


RAW = f"ERROR: (gcloud.x) PERMISSION_DENIED: no, password={PASSWORD}"


@pytest.mark.parametrize("verbose", [False, True])
def test_googles_words_are_only_shown_with_verbose(lines, monkeypatch, verbose):
    monkeypatch.setattr(logging.getLogger(), "level", logging.INFO if verbose else logging.ERROR)
    events.emit("step_end", "gcloud", "failed demo-x", action="storage.create_bucket", status="failed", data={"resource": "demo-x", "why": RAW})
    terminal.after_clean_up([Result(piece("demo-sql"), "failed", f"Google said no: {RAW}")], ledger.Ledger())
    said = lines()
    assert "not allowed to do this" in said[0] and "Ask the project owner" in said[0]
    assert any(line.startswith("❌ demo-sql: ") and "not allowed to do this" in line for line in said)
    assert ("PERMISSION_DENIED" in "".join(said)) is verbose
    assert PASSWORD not in "".join(said)


def test_a_practice_run_builds_nothing_and_says_so(lines):
    events.emit("step_end", "gcloud", "ok", action="storage.create_bucket", status="ok", data={"resource": "", "practice": True})
    events.emit("summary", "orchestrator", "practice run")
    assert lines() == ["🧪 Practice run. Nothing was built."]


def test_a_failure_is_one_short_line_without_json_or_control_signs(lines):
    terminal.problem("404 NOT_FOUND. {'error': {'code': 404}}\n\x1b[2Jsecond line " + "x" * 900)
    assert lines() == ["❌ 404 NOT_FOUND."]


def test_a_failed_turn_says_why_and_never_the_password(monkeypatch, lines):
    class Broken(FakeChat):
        async def send(self, text):
            raise RuntimeError(f"the model is away, password: {PASSWORD}")

    with TestClient(server.create_app(Broken, load_env=False)) as client:
        client.post("/api/chat", json={"message": "hello"})
    assert any(line.startswith("❌ That message failed: ") and "the model is away" in line for line in lines())
    assert PASSWORD not in "".join(lines())


def test_removing_says_what_went_and_what_stays(lines):
    kept = piece("demo-sql")
    book = ledger.Ledger(items=[kept])
    terminal.after_clean_up([Result(piece("demo-photos"), "removed", "It is gone."), Result(kept, "failed", "Google said no.")], book)
    said = lines()
    assert said[0] == "🧹 Removed demo-photos" and said[1] == "❌ demo-sql: Google said no."
    assert "Still in your Google Cloud: demo-sql" in said[2] and "keep costing money" in said[-1]


@pytest.mark.parametrize("why", ["cp1252", "dumb"])
def test_a_terminal_without_emoji_gets_a_dash(screen, lines, monkeypatch, why):  # noqa: F811
    monkeypatch.setattr(screen, "encoding", why, raising=False) if why == "cp1252" else monkeypatch.setenv("TERM", "dumb")
    terminal.progress(events.Event("phase", "planner", "start planner", data={"handoff": "start"}))
    terminal.start()
    assert lines()[0] == "- Thinking" and all(line.startswith("- ") for line in lines())
    assert "?" not in lines()[0] and screen.getvalue().isascii()


@pytest.fixture
def logs(monkeypatch):
    """The root logger and its handlers as they were, after the test."""
    root, out = logging.getLogger(), io.StringIO()
    before = root.handlers[:], root.level
    monkeypatch.setattr(terminal, "_stream", lambda: out)
    monkeypatch.setenv("DEVLOG", "")
    yield out
    root.handlers[:], root.level = before


def test_logs_stay_away_and_an_error_inside_is_one_line(logs):
    terminal.set_up_logs(verbose=False)
    logging.getLogger("google_adk").info("Sending out request, model: x")
    logging.getLogger("google_adk").warning("something old")
    logging.getLogger("uvicorn.error").error('{"model": "json"}', exc_info=ValueError(PASSWORD))
    assert logs.getvalue().strip() == "❌ An error in uvicorn.error (ValueError). Start with --verbose to see it."


def test_a_browser_that_hangs_up_is_not_an_error(logs):
    terminal.set_up_logs(verbose=False)
    logging.getLogger("asyncio").error("Exception in callback", exc_info=ConnectionResetError(10054))
    assert logs.getvalue() == ""


def test_verbose_brings_the_logs_back_without_secrets(logs):
    terminal.set_up_logs(verbose=True)
    try:
        raise ValueError(f"password: {PASSWORD}")
    except ValueError:
        logging.getLogger("google_adk").info("Sending with password=%s", PASSWORD, exc_info=True)
    assert "Sending with" in logs.getvalue() and "ValueError" in logs.getvalue() and PASSWORD not in logs.getvalue()


# --- a long wait ---


class Plain(io.StringIO):
    encoding = "utf-8"


def wait(words, waited):
    terminal.progress(events.Event("info", "guard", f"{words} ({waited} s)", data={"waited": waited, "doing": words}))


def on_screen(text: str) -> list[str]:
    """The lines a terminal shows after it did what the text says."""
    shown: list[str] = []
    for part in text.splitlines():
        while part.startswith(terminal._UP):
            part = part[len(terminal._UP):]
            shown.pop()
        shown.append(part)
    return [line for line in shown if line]


def test_a_wait_is_one_line_that_counts_and_goes_when_there_is_news(screen):  # noqa: F811
    terminal.line("🔍", "Checking the plan")
    for waited in (4, 8):
        wait("Checking your budget", waited)
        assert on_screen(screen.getvalue()) == ["🔍 Checking the plan", f"⏳ Checking your budget ({waited} s)"]
    terminal.line("📋", "Plan ready: 1 piece")
    assert on_screen(screen.getvalue()) == ["🔍 Checking the plan", "📋 Plan ready: 1 piece"]


def test_an_error_line_is_never_wiped_by_a_wait(screen, logs):  # noqa: F811
    wait("Checking your budget", 4)
    terminal.set_up_logs(verbose=False)
    logging.getLogger("uvicorn.error").error("x")
    wait("Checking your budget", 8)
    assert screen.getvalue().count(terminal._UP) == 0


def test_in_a_file_a_wait_is_said_when_it_changes_and_each_half_minute(monkeypatch):
    out = Plain()
    monkeypatch.setattr(terminal, "_stream", lambda: out)
    monkeypatch.setattr(terminal, "_quiet", lambda: False)
    terminal.line("🔧", "Building Database")
    for waited in range(4, 70, 4):
        wait("Still working on it: Database", waited)
    wait("Checking your budget", 4)
    assert out.getvalue().splitlines() == [
        "🔧 Building Database", *(f"⏳ Still working on it: Database ({n} s)" for n in (4, 36, 68)), "⏳ Checking your budget (4 s)"]


def test_the_first_word_of_a_wait_is_not_said_twice(lines):
    with events.still("planner", "Working out your plan"):
        pass
    assert lines() == []


def test_a_real_wait_reaches_the_terminal(lines, screen, monkeypatch):  # noqa: F811
    monkeypatch.setattr(events, "EVERY_S", 0.03)
    with events.still("planner", "Working out your plan"):
        time.sleep(0.2)
    assert on_screen(screen.getvalue()) == ["⏳ Working out your plan (0 s)"]
