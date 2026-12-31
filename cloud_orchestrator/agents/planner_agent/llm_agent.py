"""Planner agent: plan and diagram only. It does not create cloud resources."""

from __future__ import annotations

import pathlib
import sys

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from google.adk.agents import Agent

from cloud_orchestrator.agents.direct_tool import silence, tool_call
from cloud_orchestrator.models import resolve_model
from orchestrator_core.devlog import attach

from . import session as sess
from .tools.planner_tool import build_tool_plan, visualize_tool_plan

_INSTRUCTION = """You plan Google Cloud work. You do not create resources.
Call build_tool_plan once for each user message, then stop.
"""


def require_planning(callback_context, llm_request):
    """Handle every new message with build_tool_plan, which reads what the user typed."""
    del llm_request
    if callback_context.state.get(sess.PLAN_TURN_ID) == callback_context.invocation_id:
        return silence()
    return tool_call("build_tool_plan", prompt="")


def make_planner_agent() -> Agent:
    return attach(Agent(
        name="planner_agent",
        model=resolve_model(),
        description="Plans Google Cloud work from plain English and draws a Mermaid diagram.",
        instruction=_INSTRUCTION,
        tools=[build_tool_plan, visualize_tool_plan],
        before_model_callback=require_planning,
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
        mode="single_turn",
    ))


root_agent = make_planner_agent()
planner_agent = root_agent
