from google.adk.agents import Agent
from google.adk.tools.function_tool import FunctionTool
from google.adk.tools.tool_context import ToolContext

import logging
import sys
from pathlib import Path
from typing import Any, Optional

_DIR = str(Path(__file__).resolve().parent)
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)

try:
    from .tools.check import check_budget, check_plan, check_quota, fetch_budget_list
except ImportError:  # pragma: no cover
    from tools.check import check_budget, check_plan, check_quota, fetch_budget_list

from cloud_orchestrator.agents.direct_tool import always_call
from cloud_orchestrator.models import resolve_model
from orchestrator_core.devlog import attach


logger = logging.getLogger("cloud_orchestrator.guard")


def check_session_plan(tool_context: Optional[ToolContext] = None) -> dict[str, Any]:
    """Check the plan stored on the session and write guard_status / guard_message."""
    state = getattr(tool_context, "state", None) if tool_context is not None else None
    plan = None
    if state is not None:
        getter = getattr(state, "get", None)
        if callable(getter):
            plan = getter("planned_plan") or getter("planned_tool_calls")
            if isinstance(plan, list):
                plan = {
                    "project": getter("planned_project_id") or "",
                    "region": "",
                    "steps": plan,
                    "create_resources": bool(getter("create_resources")),
                    "approved": list(getter("approved") or []),
                }
    if not plan:
        report = {
            "status": "BLOCK",
            "reasons": ["No planned_plan is on the session."],
            "apis_to_enable": [],
        }
    else:
        try:
            report = check_plan(plan)
        except Exception as error:  # A crashed check must not end the chat, and never clears a plan.
            logger.warning("project check crashed: %s", type(error).__name__)
            report = {"status": "ERROR", "reasons": [], "apis_to_enable": []}
    if state is not None:
        state["guard_status"] = report.get("status")
        # Ties the verdict to this plan, so it cannot clear a later one.
        state["guard_plan_hash"] = getter("plan_hash") if callable(getter) else None
        reasons = report.get("reasons") or []
        state["guard_message"] = "; ".join(str(item) for item in reasons)
        state["guard_reasons"] = [str(item) for item in reasons] if report.get("status") == "WARN" else []
        state["apis_to_enable"] = list(report.get("apis_to_enable") or [])
    return report


def make_guard_agent() -> Agent:
    return attach(Agent(
        name="guard_agent_v1",
        model=resolve_model(),
        description=(
            "Read-only Google Cloud guard. Checks project, billing, allow-lists, "
            "budgets, quotas, and paid steps. Never enables APIs or creates budgets."
        ),
        instruction=(
            "You are the Cloud Orchestrator guard. You are read-only.\n\n"
            "- Call check_session_plan so the current session plan is reviewed.\n"
            "- check_session_plan already includes quota results. If a metric cannot be mapped, report unknown.\n"
            "- Use check_budget or fetch_budget_list only to read budgets. Never create a budget.\n"
            "- Never enable APIs. If APIs are missing, report apis_to_enable and leave enabling to the worker.\n"
            "- Never invent spend, quota, or success.\n\n"
            "When the report status is WARN or BLOCK, return the full reasons verbatim. "
            "Always lead with PASS, WARN, or BLOCK."
        ),
        tools=[
            FunctionTool(check_session_plan),
            FunctionTool(check_budget),
            FunctionTool(fetch_budget_list),
        ],
        before_model_callback=always_call("check_session_plan"),
        mode="single_turn",
    ))


guard_agent = make_guard_agent()
