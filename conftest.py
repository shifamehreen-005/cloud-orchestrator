"""Keep the action registry populated across the full pytest run."""

import os
import tempfile
from pathlib import Path

import pytest

# Tests must not see the developer's .env or shell. This runs before any test module
# is imported. Tests that need a value set it with monkeypatch.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
for _name in (
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "MODEL",
    "GEMINI_THINKING",
    "ALLOWED_PROJECTS",
    "NAME_PREFIX",
    "DRY_RUN",
    "PUBLIC",
):
    os.environ.pop(_name, None)

# The real list of what was built is never read or written by a test.
os.environ["LEDGER_FILE"] = os.path.join(tempfile.mkdtemp(prefix="ledger-"), "pieces.json")

# FastAPI's test client calls itself "testserver". tests/test_web_guard.py checks the real names.
os.environ["PUBLIC_HOST"] = "testserver,localhost,127.0.0.1"

# Offline tests must not call Gemini. Agents constructed after this see the fake LLM.
os.environ["FAKE_LLM"] = "1"

from orchestrator_core import google_http
from orchestrator_core.registry import discover
from scripts.check_commands import Watch

_watch = Watch()
google_http._sender = None  # No test reaches Google. tests/test_google_http.py puts a pretend one here.


@pytest.fixture(autouse=True)
def empty_saved_list():
    """Every test starts without pieces from another one."""
    for old in Path(os.environ["LEDGER_FILE"]).parent.glob("pieces*.json"):
        old.unlink()


@pytest.fixture(autouse=True)
def only_real_commands():
    """A fake cloud says yes to anything. The installed gcloud knows which commands exist."""
    _watch.wrong.clear()
    yield
    assert not _watch.wrong, f"our code runs a command that does not exist: {sorted(set(_watch.wrong))}"


def pytest_configure(config):  # noqa: ARG001
    discover()
    _watch.on()


def pytest_sessionfinish(session):  # noqa: ARG001
    _watch.save()
