"""Keep the action registry populated across the full pytest run."""

import os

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
    "ALLOWED_PROJECTS",
    "NAME_PREFIX",
    "DRY_RUN",
):
    os.environ.pop(_name, None)

# Offline tests must not call Gemini. Agents constructed after this see the fake LLM.
os.environ.setdefault("FAKE_LLM", "1")

from orchestrator_core.registry import discover


def pytest_configure(config):  # noqa: ARG001
    discover()
