from google.adk.agents import Agent
from google.adk.tools.function_tool import FunctionTool

import sys
from pathlib import Path

_DIR = str(Path(__file__).resolve().parent)
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)

try:
    from .tools.check import check_budget, check_plan, check_quota, fetch_budget_list
except ImportError:  # pragma: no cover
    from tools.check import check_budget, check_plan, check_quota, fetch_budget_list

guard_agent = Agent(
    name="guard_agent_v1",
    model="gemini-3.5-flash-lite",
    description=(
        "Read-only Google Cloud guard. Checks project, billing, allow-lists, "
        "budgets, quotas, and paid steps. Never enables APIs or creates budgets."
    ),
    instruction=(
        "You are the Cloud Orchestrator guard. You are read-only.\n\n"
        "- Call check_plan with the current plan. It returns a GuardReport with "
        "status PASS, WARN, or BLOCK, plus reasons.\n"
        "- Use check_budget or fetch_budget_list only to read budgets. Never create a budget.\n"
        "- Use check_quota only to read quotas. If a metric cannot be mapped, report unknown.\n"
        "- Never enable APIs. If APIs are missing, report apis_to_enable and leave enabling to the worker.\n"
        "- Never invent spend, quota, or success.\n\n"
        "When the report status is WARN or BLOCK, return the full reasons verbatim. "
        "Always lead with PASS, WARN, or BLOCK."
    ),
    tools=[
        FunctionTool(check_plan),
        FunctionTool(check_budget),
        FunctionTool(check_quota),
        FunctionTool(fetch_budget_list),
    ],
)
