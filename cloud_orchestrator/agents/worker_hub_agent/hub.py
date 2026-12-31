"""Worker hub agent: the only agent that mutates Google Cloud."""

# Do not postpone annotations here. Tool declaration still reads the return
# annotation, and a string annotation can fail at request time on the Vertex
# variant. Re-checked on google-adk 2.17.1; keep the workaround.
# See cloud_orchestrator/agents/orchestrator/tests/test_tool_declarations.py.

from typing import Any, Optional

from google.adk.agents import Agent
from google.adk.tools import FunctionTool
from google.adk.tools.tool_context import ToolContext

from cloud_orchestrator.agents.consent import AGREED, may_build
from cloud_orchestrator.agents.direct_tool import always_call
from cloud_orchestrator.agents.planner_agent.session import SECRET_HOLDER
from cloud_orchestrator.models import resolve_model
from orchestrator_core import secrecy
from orchestrator_core.devlog import attach

from .execute_plan import execute_plan, format_worker_reply


def _created_from_summary(summary: dict[str, Any]) -> list[dict[str, Any]]:
    if summary.get("dry_run"):
        return []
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


def _refused(error: str) -> dict[str, Any]:
    summary: dict[str, Any] = {"success": False, "executed": False, "error": error, "results": []}
    summary["reply"] = format_worker_reply(summary)
    return summary


def execute_session_plan(tool_context: Optional[ToolContext] = None) -> dict[str, Any]:
    """Run the plan the user said yes to, once. Honors DRY_RUN."""
    state = getattr(tool_context, "state", None) if tool_context is not None else None
    if state is None or not state.get("planned_plan"):
        return _refused("No planned_plan is on the session.")
    if not may_build(state):
        return _refused("This plan has no yes from the user, or the guard has not cleared it.")
    state[AGREED] = ""  # One yes, one run.
    plan = state.get("planned_plan")
    holder = str(state.get(SECRET_HOLDER) or "")
    summary = dict(
        execute_plan(plan, approved=list(plan.get("approved") or []), reveal=lambda params: secrecy.fill(holder, params))
    )
    if not summary.get("dry_run"):
        secrecy.forget(holder, secrecy.placeholders(plan))
    summary["reply"] = format_worker_reply(summary)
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
        tools=[FunctionTool(execute_session_plan)],
        before_model_callback=always_call("execute_session_plan"),
        mode="single_turn",
    ))


root_agent = make_worker_hub_agent()
