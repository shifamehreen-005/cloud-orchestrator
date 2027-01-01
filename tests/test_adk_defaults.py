"""ADK web discovery, MODEL from .env, and FAKE_LLM defaults."""

from __future__ import annotations

from pathlib import Path

from google.adk.cli.utils._nested_agent_loader import NestedAgentLoader

from cloud_orchestrator.load_env import REPO_ROOT
from cloud_orchestrator.models import fake_llm_enabled, model_name

AGENTS = REPO_ROOT / "cloud_orchestrator" / "agents"


def test_adk_web_lists_only_the_orchestrator():
    names = NestedAgentLoader(str(AGENTS)).list_agents()
    assert names == ["orchestrator"]


def test_env_example_does_not_set_fake_llm():
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "FAKE_LLM" not in text
    assert "MODEL=gemini-3.5-flash-lite" in text


def test_fake_llm_is_off_unless_the_process_sets_it(monkeypatch):
    monkeypatch.delenv("FAKE_LLM", raising=False)
    monkeypatch.setenv("MODEL", "gemini-3.5-flash-lite")
    assert fake_llm_enabled() is False


def test_model_name_reads_repo_env(monkeypatch):
    seen = {"loaded": False}

    def fake_load() -> Path:
        seen["loaded"] = True
        monkeypatch.setenv("MODEL", "from-dotenv-test")
        return REPO_ROOT

    monkeypatch.delenv("MODEL", raising=False)
    monkeypatch.setattr("cloud_orchestrator.load_env.load_repo_env", fake_load)
    assert model_name() == "from-dotenv-test"
    assert seen["loaded"] is True
