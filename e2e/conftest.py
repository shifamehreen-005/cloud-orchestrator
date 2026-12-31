"""A real browser on the real website and agents, with a scripted Gemini and a fake Google Cloud.

    python -m pip install -r e2e/requirements.txt
    python -m pytest -q e2e

Uses the Chrome that is installed. A plain `pytest` run leaves this folder out.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from cloud_orchestrator import fake_llm  # noqa: E402
from orchestrator_core import runner  # noqa: E402
from orchestrator_core.testing import fake_runner  # noqa: E402
from test_web_ui import _free_port, _happy_cloud, scripted_server  # noqa: E402


class Site:
    """The server under test. It can be stopped and started again on the same port."""

    def __init__(self, monkeypatch, cloud) -> None:
        self.monkeypatch, self.cloud = monkeypatch, cloud
        self.answers: list[dict] = []  # What Gemini will say, in order.
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.hold = threading.Event()  # Cleared: Gemini keeps thinking.
        self.hold.set()
        self.cloud_ok = threading.Event()  # Cleared: Google Cloud keeps working.
        self.cloud_ok.set()
        self.waiting = threading.Event()  # Set when a command waits for cloud_ok.
        self.block_on = ""  # Only commands with this word wait.
        self.fails: set[str] = set()  # Names of pieces that Google Cloud refuses to make.
        self.shows: dict[str, dict] = {}  # What "describe" says about a piece, by name.
        self.marks: dict[str, dict] = {}  # The label our create put on a piece, by name.
        self.refuses_delete = ""  # A bucket with this name is not empty.
        monkeypatch.setattr(fake_llm, "complete_json", self._model)
        runner.set_backend(self._google)
        self.start()

    def _model(self, _prompt: str) -> str:
        answer = self.answers.pop(0)
        assert self.hold.wait(20)
        return json.dumps(answer)

    def _google(self, args, stdin, timeout, env):
        if mark := next((arg.partition("cloud-orchestrator-id=")[2] for arg in args if "cloud-orchestrator-id=" in arg), ""):
            self.marks[args[4].removeprefix("gs://")] = {"cloud-orchestrator-id": mark}
        if self.changes([args]):
            if not self.cloud_ok.is_set() and self.block_on in args:
                self.waiting.set()
                assert self.cloud_ok.wait(20)
            if any(name in str(arg) for name in self.fails for arg in args):
                return runner.RunResult(list(args), 1, "", "ERROR: (gcloud.x) PERMISSION_DENIED: the name is taken")
        name = next((n for n in self.shows if any(str(arg).endswith(n) for arg in args)), "")
        if name and "describe" in args:
            return runner.RunResult(list(args), 0, json.dumps({"labels": self.marks.get(name, {}), **self.shows[name]}), "")
        if name and "delete" in args:
            if name == self.refuses_delete:
                return runner.RunResult(list(args), 1, "", "ERROR: (gcloud.x) HTTPError 409: The bucket you tried to delete is not empty.")
            del self.shows[name]
            self.cloud.on(*args[:3], "describe", returncode=1, stderr="ERROR: (gcloud.x) NOT_FOUND: gone")
        return self.cloud(args, stdin, timeout, env)

    def changes(self, commands=None) -> list:
        """Commands that make or delete something."""
        return [c for c in (self.cloud.commands if commands is None else commands) if {"create", "delete", "rm"} & set(c)]

    def start(self) -> None:
        if old := getattr(self, "thread", None):
            old.join(timeout=20)
        app = self.app = scripted_server(self.monkeypatch, [])
        self.monkeypatch.setattr(fake_llm, "complete_json", self._model)
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning", timeout_graceful_shutdown=1)
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.time() + 10
        while time.time() < deadline and not self.server.started:
            time.sleep(0.02)
        assert self.server.started

    def stop(self) -> None:
        self.server.should_exit = self.server.force_exit = True
        self.thread.join(timeout=1)  # A turn may still be running. start() waits for it.


@pytest.fixture
def site(monkeypatch, tmp_path):
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path))
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        made = Site(monkeypatch, cloud)
        yield made
        made.hold.set()
        made.cloud_ok.set()
        made.stop()


@pytest.fixture(scope="session")
def browser():
    """The Chrome that is already installed, with an empty profile of its own."""
    with sync_playwright() as play:
        chrome = play.chromium.launch(channel=os.environ.get("E2E_CHANNEL", "chrome"))
        yield chrome
        chrome.close()


@pytest.fixture
def context(browser, site):
    made = browser.new_context(base_url=site.url, viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
    made.set_default_timeout(8000)
    made.route(lambda url: not url.startswith(site.url), lambda route: route.abort())  # Nothing leaves this computer.
    yield made
    made.close()


@pytest.fixture
def page(context):
    made = context.new_page()
    made.errors = []
    made.on("pageerror", lambda error: made.errors.append(str(error)))
    yield made
    assert made.errors == []
