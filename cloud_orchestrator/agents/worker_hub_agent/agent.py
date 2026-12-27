"""Worker hub agent: the only agent that mutates Google Cloud."""

# Do not postpone annotations here. On the Vertex variant ADK 1.2.1 reads the
# return annotation, and for a tool that takes tool_context it first rebuilds
# the function without __annotations__. A string annotation then fails with
# KeyError: 'return' at request time, which only shows up in a live run.
# See cloud_orchestrator/agents/orchestrator/tests/test_tool_declarations.py.

import os
from typing import Any, Optional

from google.adk.agents import Agent
from google.adk.tools import FunctionTool
from google.adk.tools.tool_context import ToolContext

from cloud_orchestrator.agents.orchestrator_gate import guard_cleared
from orchestrator_core.devlog import attach

from .execute_plan import execute_plan, format_worker_reply


def _model_name() -> str:
    return os.getenv("MODEL") or "gemini-3.5-flash-lite"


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
    if getter("create_resources") is True and not guard_cleared(state):
        summary = {
            "success": False,
            "executed": False,
            "error": "The guard has not cleared this exact plan.",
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
    return attach(Agent(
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
        tools=[FunctionTool(execute_session_plan)],
    ))


root_agent = make_worker_hub_agent()
