"""Worker hub agent: the only agent that mutates Google Cloud."""

# Do not postpone annotations here. Tool declaration still reads the return
# annotation, and a string annotation can fail at request time on the Vertex
# variant. Re-checked on google-adk 2.17.1; keep the workaround.
# See cloud_orchestrator/agents/orchestrator/tests/test_tool_declarations.py.

from typing import Any, Optional

from google.adk.agents import Agent
from google.adk.tools import FunctionTool
from google.adk.tools.tool_context import ToolContext

from cloud_orchestrator.agents.orchestrator_gate import guard_cleared
from cloud_orchestrator.models import resolve_model
from orchestrator_core.devlog import attach
from orchestrator_core.registry import get

from .execute_plan import execute_plan, format_worker_reply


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


def _pending_paid_steps(state: Any) -> list[str]:
    getter = getattr(state, "get", None) if state is not None else None
    if not callable(getter):
        return []
    plan = getter("planned_plan") or {}
    if not isinstance(plan, dict):
        return []
    approved = {str(item) for item in (getter("approved") or plan.get("approved") or [])}
    pending: list[str] = []
    for step in plan.get("steps") or []:
        if not isinstance(step, dict):
            continue
        action = get(str(step.get("action") or ""))
        if action is None or not action.needs_approval:
            continue
        step_id = str(step.get("id") or "")
        action_name = str(step.get("action") or "")
        if step_id not in approved and action_name not in approved:
            pending.append(step_id or action_name)
    return pending


def execute_needs_confirmation(tool_context: Optional[ToolContext] = None) -> bool:
    """Ask ADK to pause when a paid or destructive step is not yet approved."""
    state = getattr(tool_context, "state", None) if tool_context is not None else None
    getter = getattr(state, "get", None) if state is not None else None
    if not callable(getter) or getter("create_resources") is not True:
        return False
    return bool(_pending_paid_steps(state))


def _record_confirmation(tool_context: Optional[ToolContext], state: Any) -> None:
    confirmation = getattr(tool_context, "tool_confirmation", None) if tool_context is not None else None
    if confirmation is None or not getattr(confirmation, "confirmed", False):
        return
    pending = _pending_paid_steps(state)
    if not pending or state is None:
        return
    approved = list(state.get("approved") or [])
    for step_id in pending:
        if step_id not in approved:
            approved.append(step_id)
    state["approved"] = approved
    plan = state.get("planned_plan")
    if isinstance(plan, dict):
        updated = dict(plan)
        updated["approved"] = list(approved)
        state["planned_plan"] = updated


def execute_session_plan(tool_context: Optional[ToolContext] = None) -> dict[str, Any]:
    """Run the session plan. Honors create_resources, approved, and DRY_RUN."""
    state = getattr(tool_context, "state", None) if tool_context is not None else None
    _record_confirmation(tool_context, state)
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
        model=resolve_model(),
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
        tools=[FunctionTool(execute_session_plan, require_confirmation=execute_needs_confirmation)],
        mode="single_turn",
    ))


root_agent = make_worker_hub_agent()
