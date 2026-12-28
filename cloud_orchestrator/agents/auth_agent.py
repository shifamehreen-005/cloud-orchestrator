"""Legacy auth helper kept so ADK can import this module.

Live login is bring-your-own-cloud: follow SETUP.md. This agent no longer
imports planner helpers that were removed.
"""

from google.adk.agents import Agent

from cloud_orchestrator.models import resolve_model

from .planner_agent.tools.planner_tool import build_tool_plan

auth_agent = Agent(
    name="cloud_auth_setup",
    model=resolve_model(),
    description="Points the user at local Google Cloud login before planning.",
    instruction=(
        "You help the user get ready to plan. You do not create resources.\n"
        "Tell them to follow SETUP.md: gcloud auth login, "
        "gcloud auth application-default login, and ./scripts/setup.sh.\n"
        "After they are signed in, they can describe the backend they want. "
        "If they already describe infrastructure, call build_tool_plan.\n"
        "Never invent a password or other secret."
    ),
    tools=[build_tool_plan],
)
