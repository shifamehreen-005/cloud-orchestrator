"""Worker hub agent: the only agent that mutates Google Cloud."""
from __future__ import annotations

from typing import Any, Optional

from google.adk.agents import Agent
from google.adk.tools import FunctionTool

from .execute_plan import execute_plan, format_worker_reply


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


root_agent = Agent(
    name="worker_hub_agent",
    model="gemini-3.5-flash-lite",
    description="Executes a validated Plan against the caller's Google Cloud project.",
    global_instruction="You are the Worker-Hub for GCP operations.",
    instruction="""You execute infrastructure plans. You do not invent resources.

Rules:
1. Call execute_plan_tool with the Plan JSON. Do not call any other cloud tool.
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
    tools=[FunctionTool(execute_plan_tool)],
)
