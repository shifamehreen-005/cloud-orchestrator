"""Worker hub agent: the only agent that mutates Google Cloud."""
from __future__ import annotations

import os
from typing import Any, Optional

from google.adk.agents import Agent
from google.adk.tools import FunctionTool
from google.adk.tools.tool_context import ToolContext

from .execute_plan import execute_plan, format_worker_reply


def _model_name() -> str:
    return os.getenv("MODEL") or "gemini-3.5-flash-lite"


def execute_plan_tool(
    plan_json: str,
    approved: Optional[list[str]] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Execute a Plan JSON object through the plugin registry.

    Args:
        plan_json: A JSON object matching orchestrator_core.plan.Plan.
        approved: Step IDs or action names the user explicitly approved.
        dry_run: If true, validate and report without running gcloud.

    Returns:
        A redacted summary with per-step statuses and counts. Secret values
        are never included.
    """
    summary = execute_plan(plan_json, approved=approved, dry_run=dry_run)
    reply = format_worker_reply(summary)
    summary = dict(summary)
    summary["reply"] = reply
    return summary


def _created_from_summary(summary: dict[str, Any]) -> list[dict[str, Any]]:
    created = []
    for item in summary.get("results") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "") in {"created", "exists_owned", "updated", "ok"}:
            created.append(
                {
                    "action": item.get("action"),
                    "resource": item.get("resource"),
                    "status": item.get("status"),
                }
            )
    return created


def execute_session_plan(tool_context: Optional[ToolContext] = None) -> dict[str, Any]:
    """Run the session plan. Honors create_resources, approved, and DRY_RUN."""
    state = getattr(tool_context, "state", None) if tool_context is not None else None
    getter = getattr(state, "get", None) if state is not None else None
    plan = getter("planned_plan") if callable(getter) else None
    if not plan:
        summary = {
            "success": False,
            "executed": False,
            "error": "No planned_plan is on the session.",
            "results": [],
        }
        summary["reply"] = format_worker_reply(summary)
        return summary
    approved = list((getter("approved") if callable(getter) else None) or plan.get("approved") or [])
    dry_run = getter("create_resources") is not True if callable(getter) else not plan.get("create_resources")
    summary = execute_plan(plan, approved=approved, dry_run=dry_run)
    reply = format_worker_reply(summary)
    summary = dict(summary)
    summary["reply"] = reply
    if state is not None:
        state["worker_results"] = list(summary.get("results") or [])
        state["worker_summary"] = summary
        existing = list(state.get("created_resources") or [])
        for item in _created_from_summary(summary):
            if item not in existing:
                existing.append(item)
        state["created_resources"] = existing
    return summary


def make_worker_hub_agent() -> Agent:
    return Agent(
        name="worker_hub_agent",
        model=_model_name(),
        description="Executes a validated Plan against the caller's Google Cloud project.",
        global_instruction="You are the Worker-Hub for GCP operations.",
        instruction="""You execute infrastructure plans. You do not invent resources.

Rules:
1. Call execute_session_plan so the current session plan runs. Do not call any other cloud tool.
2. Repeat only the tool's reply and status counts. Never repeat secret values,
   passwords, tokens, or secret payloads, even if the user asks.
3. Never say the worker "will proceed", "is creating", or "created" a resource
   unless the tool result has executed=true and that step's status is created,
   exists_owned, updated, deleted, or ok.
4. If a step is needs_approval, ask the user to approve that step ID or action
   name. Do not run it until approval is recorded.
5. If a step is not_supported or failed, say so. Do not claim success when
   success is false.
6. A dry run or create_resources=false plan must be described as not executed.
""",
        tools=[FunctionTool(execute_session_plan), FunctionTool(execute_plan_tool)],
    )


root_agent = make_worker_hub_agent()
