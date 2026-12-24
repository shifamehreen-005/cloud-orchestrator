"""Decide which orchestrator stages run for the current session state."""

from __future__ import annotations

from typing import Any


def _get(state: Any, key: str, default: Any = None) -> Any:
    if state is None:
        return default
    getter = getattr(state, "get", None)
    if callable(getter):
        return getter(key, default)
    return default


def stages_after_planner(state: Any) -> list[str]:
    """Return the stages that should run after the planner finishes.

    Planner always runs first and is not included here.
    """
    if _get(state, "needs_clarification"):
        return []
    steps = _get(state, "planned_tool_calls") or []
    plan = _get(state, "planned_plan") or {}
    if not steps and not (isinstance(plan, dict) and plan.get("steps")):
        return []
    stages = ["guard"]
    return stages


def should_run_worker(state: Any) -> bool:
    if _get(state, "needs_clarification"):
        return False
    if str(_get(state, "guard_status") or "").upper() == "BLOCK":
        return False
    if _get(state, "create_resources") is not True:
        return False
    steps = _get(state, "planned_tool_calls") or []
    plan = _get(state, "planned_plan") or {}
    if steps:
        return True
    return bool(isinstance(plan, dict) and plan.get("steps"))
