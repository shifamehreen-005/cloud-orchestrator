"""Planner agent: plan and diagram only. It does not create cloud resources."""

from __future__ import annotations

import os
import pathlib
import sys

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from google.adk.agents import Agent

from .tools.planner_tool import build_tool_plan, visualize_tool_plan

_INSTRUCTION = """You are the Planner in the Cloud Orchestrator. You only plan and draw.
You do not create Google Cloud resources.

Never call transfer_to_agent. When your work is done, reply and stop.

Reply in the user's language.

Call build_tool_plan once with the latest user message. The tool keeps earlier
answers in the session. Do not invent a questionnaire before that tool returns.
Never invent a password or other secret.

When the tool returns needs_clarification=true:
- Ask every returned question in one message
- Invite the user to answer them in a single reply
- Do not show an old plan; stop after the questions

When the tool returns a plan:
1. Call visualize_tool_plan
2. Reply with the summary, the Mermaid diagram, and the step list
3. If create_resources is false, say this is a plan only
4. If a resource was already created and the plan changed, say so and offer a delete step
5. Stop

If the tool returns an error, show it and stop.
Do not claim resources already exist unless the session says they were created.
"""


def make_planner_agent() -> Agent:
    return Agent(
        name="planner_agent",
        model=os.getenv("MODEL") or "gemini-3.5-flash-lite",
        description="Plans Google Cloud work from plain English and draws a Mermaid diagram.",
        instruction=_INSTRUCTION,
        tools=[build_tool_plan, visualize_tool_plan],
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )


root_agent = make_planner_agent()
planner_agent = root_agent
