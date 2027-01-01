"""One command starts it: start.py makes the .venv and hands over to the server."""

import json
import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest

import start
from orchestrator_core import runner, server, terminal
from orchestrator_core.testing import fake_runner
from test_terminal import screen  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A clean copy where no program really runs. `ran` holds the commands, `fails` the ones that go wrong."""
    class Computer:
        ran, fails = [], ()

    def run(command, **kw):
        Computer.ran.append(command)
        if "venv" in command:
            start.PYTHON.parent.mkdir(parents=True, exist_ok=True)
            start.PYTHON.touch()
        bad = any(word in command for word in Computer.fails)
        return subprocess.CompletedProcess(command, 1 if bad else 0, b"it broke")

    Computer.ran = []
    monkeypatch.setattr(start, "ROOT", tmp_path)
    monkeypatch.setattr(start, "VENV", tmp_path / ".venv")
    monkeypatch.setattr(start, "PYTHON", tmp_path / ".venv" / "bin" / "python")
    monkeypatch.setattr(start.subprocess, "run", run)
    monkeypatch.setattr(start, "serve", lambda args: Computer.ran.append(["serve", *args]) or 0)
    (tmp_path / "requirements.txt").write_text("one==1\n", encoding="utf-8")
    return Computer


def test_the_first_time_it_installs_and_the_second_time_it_does_not(pc, tmp_path, capsys):
    assert start.main(["--no-browser", "--port", "8123"]) == 0
    assert [("venv" in c, "pip" in c) for c in pc.ran[:2]] == [(True, False), (False, True)]
    assert pc.ran[-1] == ["serve", "--no-browser", "--port", "8123"]
    assert "few minutes" in capsys.readouterr().out
    pc.ran.clear()
    start.main([])
    assert not any("pip" in c or "venv" in c for c in pc.ran) and "few minutes" not in capsys.readouterr().out
    (tmp_path / "requirements.txt").write_text("one==2\n", encoding="utf-8")
    start.main([])
    assert any("pip" in c for c in pc.ran)  # The list changed.


@pytest.mark.parametrize("fails, words", [("venv", "python3-venv"), ("pip", "internet")])
def test_a_failed_install_is_one_plain_line_and_is_tried_again(pc, capsys, fails, words):
    pc.fails = (fails,)
    with pytest.raises(SystemExit) as stop:
        start.main([])
    assert words in str(stop.value) and "\n" not in str(stop.value)
    assert not any(c[0] == "serve" for c in pc.ran)
    pc.fails = ()
    pc.ran.clear()
    assert start.main([]) == 0 and any("pip" in c for c in pc.ran)


def test_an_old_python_is_told_what_to_do(pc, monkeypatch):
    monkeypatch.setattr(start.sys, "version_info", (3, 9, 1))
    with pytest.raises(SystemExit) as stop:
        start.main([])
    assert "3.11" in str(stop.value) and "python.org" in str(stop.value) and pc.ran == []


def test_an_old_python_can_read_the_file_at_all():
    import ast

    ast.parse((ROOT / "start.py").read_text(encoding="utf-8"), feature_version=(3, 7))


def test_the_requirements_have_no_heavy_leftovers():
    names = re.findall(r"(?m)^[\w.-]+", (ROOT / "requirements.txt").read_text(encoding="utf-8"))
    assert not {"torch", "transformers", "ultralytics", "opencv-python", "openai", "matplotlib"} & set(names)
    assert {"google-adk", "fastapi", "uvicorn", "google-cloud-firestore", "google-cloud-aiplatform"} <= set(names)


def test_a_busy_port_gives_the_next_free_one():
    with socket.create_server(("127.0.0.1", 0)) as busy:
        taken = busy.getsockname()[1]
        with server.open_port("127.0.0.1", taken) as mine:
            assert taken < mine.getsockname()[1] <= taken + 20


def test_no_free_port_is_one_plain_line(monkeypatch):
    monkeypatch.setattr(server.socket, "create_server", lambda *a, **k: (_ for _ in ()).throw(OSError("no")))
    with pytest.raises(SystemExit) as stop:
        server.open_port("127.0.0.1", 8080)
    assert "--port" in str(stop.value)


@pytest.mark.parametrize("accounts, words", [
    ([{"account": "sam@example.com", "status": "ACTIVE"}], "signed in"),
    ([], "gcloud auth login"),
])
def test_it_says_if_you_are_signed_in_and_never_as_whom(screen, accounts, words):  # noqa: F811
    with fake_runner() as cloud:
        cloud.on("gcloud", "auth", "list", stdout=json.dumps(accounts))
        terminal.google_login()
    assert words in screen.getvalue() and "sam@example.com" not in screen.getvalue()
    assert ("sample" in screen.getvalue()) is (not accounts)


def test_without_gcloud_it_says_where_to_get_it(screen, monkeypatch):  # noqa: F811
    monkeypatch.setattr(runner, "tool_problem", lambda name: f"No {name}. Install it: {runner.INSTALL}")
    terminal.google_login()
    assert runner.INSTALL in screen.getvalue() and "sample" in screen.getvalue()


def test_the_start_says_which_of_two_gclouds_is_used(screen, monkeypatch):  # noqa: F811
    with fake_runner() as cloud:
        cloud.on("gcloud", "auth", "list", stdout="[]")
        monkeypatch.setattr(runner, "tool", lambda name: runner.Tool(name, f"/new/bin/{name}", "566.0.0", 2))
        terminal.google_login()
    assert screen.getvalue().count("2 copies of gcloud") == 1 and "566.0.0" in screen.getvalue()


@pytest.mark.parametrize("public, asked, opens", [("", True, True), ("", False, False), ("1", True, False)])
def test_the_browser_opens_only_when_asked_and_never_online(monkeypatch, public, asked, opens):
    seen = []
    monkeypatch.setenv("PUBLIC", public)
    monkeypatch.setattr(server.webbrowser, "open", seen.append)
    monkeypatch.setattr(terminal, "google_login", lambda: None)

    class Up:
        started = True

    server.when_up(Up(), "http://127.0.0.1:1", asked)
    assert bool(seen) is opens


def test_start_py_is_short():
    assert len((ROOT / "start.py").read_text(encoding="utf-8").splitlines()) < 110
    assert sys.version_info >= start.OLDEST


@pytest.mark.parametrize("host, public, starts", [
    ("0.0.0.0", "", False), ("192.168.1.5", "", False), ("::", "", False), ("", "", False),
    ("0.0.0.0", "1", True), ("127.0.0.1", "", True), ("localhost", "", True),
])
def test_your_own_login_is_never_opened_to_the_network(monkeypatch, capsys, host, public, starts):
    class Started(Exception):
        pass

    def port(*_args):
        raise Started

    monkeypatch.setenv("PUBLIC", public)
    monkeypatch.setattr(server, "open_port", port)
    for name in ("set_up_logs", "start", "watch_exit"):
        monkeypatch.setattr(terminal, name, lambda *_args: None)
    monkeypatch.setattr(server.events, "subscribe", lambda _call: None)
    with pytest.raises(Started if starts else SystemExit) as stop:
        server.main([f"--host={host}"])
    if not starts:
        said = str(stop.value)
        assert "PUBLIC=1" in said and "login" in said and "\n" not in said
