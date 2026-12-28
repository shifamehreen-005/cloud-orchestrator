"""Fail-closed check shared by the orchestrator and the worker."""

from __future__ import annotations

from typing import Any


def guard_cleared(state: Any) -> bool:
    """True only when the guard passed the plan that is on the session now."""
    if str(state.get("guard_status") or "").upper() not in {"PASS", "WARN"}:
        return False
    return state.get("guard_plan_hash") == state.get("plan_hash")
