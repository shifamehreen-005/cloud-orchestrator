"""The short money lines in the terminal: at the start, before and after a build, and on the way out."""

import io
import subprocess
import sys
from pathlib import Path

import pytest

from cloud_orchestrator.agents.orchestrator.tests.test_consent import BUCKET, VM, Chat, _env, plan  # noqa: F401
from orchestrator_core import ledger, terminal

ROOT = Path(__file__).resolve().parents[1]
RED = "\x1b[1;31m"


class Screen(io.StringIO):
    """A terminal with colour. It counts the writes, because another log line could land between two."""

    encoding = "utf-8"
    writes = 0

    def isatty(self):
        return True

    def write(self, text):
        self.writes += 1
        return super().write(text)


@pytest.fixture
def screen(monkeypatch):
    shown = Screen()
    monkeypatch.setattr(terminal, "_stream", lambda: shown)
    monkeypatch.setattr(terminal, "_quiet", lambda: False)
    monkeypatch.setattr(terminal, "_on_exit", True)  # Nothing is registered for the end of the test run.
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(terminal, "own_language", lambda: "en")
    ledger.default_path().unlink(missing_ok=True)
    return shown


def piece(name="demo-sql", action="cloud_sql.create_instance", cost="paid", **more):
    return ledger.Piece(name, action, name, "demo-project", "us-central1", {"instance": name}, cost, 1.0, 2.0, **more)


@pytest.mark.parametrize("language, words", [
    ("en", ["$300", "90 days", "upgrade", "Already paying", "doesn't stop"]),
    ("es", ["$300", "90 días", "de pago", "Ya pagas", "no detiene"]),
])
def test_the_start_covers_new_used_up_and_paying(screen, language, words):
    terminal.start(language)
    lines = screen.getvalue().strip().splitlines()
    assert 1 <= len(lines) <= 4 and screen.writes == 1
    assert all(word in screen.getvalue() for word in words)
    assert "https://cloud.google.com/free" in screen.getvalue() and "https://console.cloud.google.com/billing/budgets" in screen.getvalue()
    assert "left" not in screen.getvalue()  # Nobody can know how much credit is left.


def test_before_a_build_every_piece_has_its_cost(screen):
    chat = Chat()
    chat.say("photos and a computer", plan(BUCKET, VM))
    said = screen.getvalue()
    assert "usually $0 for a small test" in said and "can cost money even when nobody uses it" in said
    assert said.count("needs its own yes") == 1  # Only the paid piece.
    assert RED in said and "\u26a0" in said and screen.writes == 1


def test_after_a_build_it_says_what_stays_and_how_to_remove_it(screen):
    book = ledger.Ledger()
    chat = Chat()
    with ledger.using(book):
        chat.say("a place for photos", plan(BUCKET))
        screen.seek(0)
        screen.truncate()
        chat.say("yes")
    said = screen.getvalue()
    assert BUCKET["params"]["bucket"] in said and "python scripts/cleanup.py" in said and "keep costing money" in said


def test_a_build_that_made_nothing_says_nothing(screen):
    terminal.after_build(ledger.Ledger())
    assert screen.getvalue() == ""


def test_on_the_way_out_it_lists_what_is_there_and_deletes_nothing(screen):
    terminal.on_exit()
    assert screen.getvalue() == ""  # Nothing is running, so nothing to say.
    book = ledger.saved()
    for i in range(14):
        book.add(piece(f"demo-{i}"))
    book.add(piece("demo-maybe", left="unsure"))
    terminal.on_exit()
    said = screen.getvalue()
    assert "demo-0" in said and "and 5 more" in said and "python scripts/cleanup.py" in said
    assert len(ledger.saved().pieces) == 15


def test_a_damaged_list_is_not_called_empty(screen):
    ledger.default_path().parent.mkdir(parents=True, exist_ok=True)
    ledger.default_path().write_text("{", encoding="utf-8")
    terminal.on_exit()
    assert "couldn't read" in screen.getvalue()


@pytest.mark.parametrize("why", ["NO_COLOR", "not a terminal"])
def test_no_colour_where_it_is_not_wanted(screen, monkeypatch, why):
    monkeypatch.setenv("NO_COLOR", "1") if why == "NO_COLOR" else monkeypatch.setattr(screen, "isatty", lambda: False)
    terminal.after_build(ledger.Ledger(items=[piece()]))
    assert "\x1b" not in screen.getvalue() and "demo-sql" in screen.getvalue()


def test_an_old_terminal_without_emoji_still_gets_the_words(screen, monkeypatch):
    monkeypatch.setattr(screen, "encoding", "cp1252", raising=False)
    terminal.start("en")
    assert "$300" in screen.getvalue()
    screen.getvalue().encode("cp1252")


def test_online_and_in_tests_it_is_silent(monkeypatch):
    monkeypatch.setenv("PUBLIC", "1")
    monkeypatch.delenv("PYTEST_VERSION", raising=False)
    assert terminal._quiet()
    monkeypatch.delenv("PUBLIC")
    assert not terminal._quiet()


def test_stopping_the_program_shows_the_list(tmp_path):
    """A real program that ends with Ctrl+C."""
    code = (
        "from orchestrator_core import ledger, terminal\n"
        "ledger.saved().add(ledger.Piece('a', 'cloud_sql.create_instance', 'demo-sql', 'demo-project', 'us-central1', {}, 'paid', 1.0, 2.0))\n"
        "terminal.watch_exit()\n"
        "raise KeyboardInterrupt\n"
    )
    import os

    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_VERSION", "PUBLIC")}
    env.update(LEDGER_FILE=str(tmp_path / "pieces.json"), PYTHONUTF8="1", PYTHONPATH=str(ROOT))
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", env=env, cwd=tmp_path, timeout=60)
    assert "demo-sql" in ran.stderr and "python scripts/cleanup.py" in ran.stderr
