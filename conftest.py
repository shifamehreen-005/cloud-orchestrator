"""Keep the action registry populated across the full pytest run."""

import os

# Offline tests must not call Gemini. Agents constructed after this see the fake LLM.
os.environ.setdefault("FAKE_LLM", "1")

from orchestrator_core.registry import discover


def pytest_configure(config):  # noqa: ARG001
    discover()
