"""Resolve the Gemini model name, or the offline fake LLM."""

from __future__ import annotations

import os
from typing import Any

DEFAULT_MODEL = "gemini-3.5-flash-lite"
LEVELS = ("minimal", "low", "medium", "high")


def _load_env() -> None:
    """Read repo-root .env so MODEL is visible before an agent is built."""
    try:
        from cloud_orchestrator.load_env import load_repo_env

        load_repo_env()
    except Exception:
        return


def model_name() -> str:
    _load_env()
    return (os.getenv("MODEL") or DEFAULT_MODEL).strip() or DEFAULT_MODEL


def thinking_level(model: str) -> str:
    """How much Gemini thinks before a plan: the GEMINI_THINKING setting, or the least that suits this model.

    "" leaves it to Google. "default" as the setting does that too. A model refuses a level it does not know:
    https://ai.google.dev/gemini-api/docs/thinking#thinking-levels
    """
    _load_env()
    asked = (os.getenv("GEMINI_THINKING") or "").strip().lower()
    if asked:
        return asked if asked in LEVELS else ""
    name = model.rpartition("/")[2]
    if not name.startswith(("gemini-3", "gemini-4", "gemini-helium")):
        return ""  # Older ones have another setting, and the small one does not think by itself.
    return "minimal" if "flash-lite" in name else "low"


def fake_llm_enabled() -> bool:
    # Off unless the process sets FAKE_LLM. .env.example does not set it.
    _load_env()
    flag = (os.getenv("FAKE_LLM") or "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        return True
    return model_name().lower() in {"fake", "fake-llm", "scripted"}


def resolve_model() -> Any:
    """Return a model string, or a BaseLlm instance when the fake LLM is on."""
    if fake_llm_enabled():
        from cloud_orchestrator.fake_llm import get_fake_llm

        return get_fake_llm()
    return model_name()
