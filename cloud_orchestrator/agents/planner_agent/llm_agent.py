"""Planner agent: plan and diagram only. It does not create cloud resources."""

from __future__ import annotations

import pathlib
import sys

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from google.adk.agents import Agent
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from cloud_orchestrator.models import resolve_model
from orchestrator_core.devlog import attach

from . import session as sess
from .replies import MESSAGE_KINDS
from .tools.planner_tool import build_tool_plan, visualize_tool_plan

_INSTRUCTION = """You plan Google Cloud work and draw a diagram. You do not create resources.

Never call transfer_to_agent. When your work is done, reply and stop.

Reply in the user's language. Do not mention helper roles, tool names, or raw JSON.

Call build_tool_plan once with the latest user message. The tool keeps earlier
answers in the session. Do not invent a questionnaire before that tool returns.
Never invent a password or other secret.

Ask at most 3 questions at once. Never ask about something the user already said.

When the tool returns needs_clarification=true:
- Ask every returned question in one message, at most 3
- Invite the user to answer them in a single reply
- Do not show an old plan; stop after the questions

When the tool returns a plan:
1. Call visualize_tool_plan
2. Reply with the summary, the Mermaid diagram, and the step list
3. If create_resources is false, say this is a plan only
4. If a resource was already created and the plan changed, say so and offer a delete step
5. Name every resource exactly as it appears in the tool result steps
6. Stop

If the tool returns an error, show it and stop.
Do not claim resources already exist unless the session says they were created.
"""


def require_planning(callback_context, llm_request):
    """Make the model call build_tool_plan before it may reply to a new message."""
    if callback_context.state.get(sess.PLAN_TURN_ID) == callback_context.invocation_id:
        result = callback_context.state.get(sess.PLAN_TURN_RESULT) or {}
        if result.get("kind") in MESSAGE_KINDS:
            # Our reply is final. A second model call could still write the poem.
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=str(result.get("reply") or ""))])
            )
        return None
    llm_request.config.tool_config = types.ToolConfig(
        function_calling_config=types.FunctionCallingConfig(
            mode=types.FunctionCallingConfigMode.ANY,
            allowed_function_names=["build_tool_plan"],
        )
    )
    return None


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
