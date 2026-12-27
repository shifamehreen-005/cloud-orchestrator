"""Planner, then Guard, then Worker Hub. One user message, no mega provision tool."""

from __future__ import annotations

import logging
import pathlib
import sys
from typing import AsyncGenerator

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events.event import Event
from google.genai import types
from typing_extensions import override

from cloud_orchestrator.agents.orchestrator.flow import should_run_worker, stages_after_planner
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.planner_agent.agent import make_planner_agent
from orchestrator_core.devlog import attach

logger = logging.getLogger("cloud_orchestrator.orchestrator")


def _fresh(agent):
    """ADK refuses to attach an agent that already has a parent."""
    if agent is None:
        return None
    parent = getattr(agent, "parent_agent", None)
    if parent is None:
        return agent
    clone = agent.model_copy(deep=True)
    # A copied agent must not keep the old parent pointer.
    try:
        object.__setattr__(clone, "parent_agent", None)
    except Exception:
        pass
    return clone


def _load_guard_agent():
    try:
        from cloud_orchestrator.agents.guard_agent.guard import make_guard_agent

        return make_guard_agent()
    except Exception:
        try:
            from cloud_orchestrator.agents.guard_agent.guard import guard_agent

            return _fresh(guard_agent)
        except Exception as exc:
            logger.info("guard agent unavailable: %s", exc)
            return None


def _load_worker_agent():
    try:
        from cloud_orchestrator.agents.worker_hub_agent.agent import make_worker_hub_agent

        return make_worker_hub_agent()
    except Exception:
        try:
            from cloud_orchestrator.agents.worker_hub_agent.agent import root_agent

            return _fresh(root_agent)
        except Exception as exc:
            logger.info("worker agent unavailable: %s", exc)
            return None


def build_sub_agents():
    agents = [make_planner_agent()]
    guard = _load_guard_agent()
    worker = _load_worker_agent()
    if guard is not None:
        agents.append(guard)
    if worker is not None:
        agents.append(worker)
    return agents


class Orchestrator(BaseAgent):
    """Runs Planner, then Guard, then Worker Hub when this turn asks to create."""

    @override
    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        planner = self.sub_agents[0]
        # By name, not position: if the guard failed to load, the worker must
        # not take its place.
        by_name = {agent.name: agent for agent in self.sub_agents}
        guard = by_name.get("guard_agent_v1")
        worker = by_name.get("worker_hub_agent")

        async for event in planner.run_async(ctx):
            yield event

        state = ctx.session.state
        if state.get(sess.PLAN_TURN_ID) != ctx.invocation_id:
            # The plan on the session is from an earlier message. Do not run it again.
            yield Event(
                author=self.name,
                invocation_id=ctx.invocation_id,
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="This message was not planned. Nothing was created. Please send it again.")],
                ),
            )
            return
        if "guard" not in stages_after_planner(state):
            return
        if guard is not None:
            async for event in guard.run_async(ctx):
                yield event
        if worker is not None and should_run_worker(ctx.session.state):
            async for event in worker.run_async(ctx):
                yield event
        elif ctx.session.state.get("create_resources") is True:
            status = ctx.session.state.get("guard_status") or "no verdict"
            yield Event(
                author=self.name,
                invocation_id=ctx.invocation_id,
                content=types.Content(
                    role="model",
                    parts=[types.Part(text=f"Nothing was created. Guard result: {status}.")],
                ),
            )

    @override
    async def _run_live_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        async for event in self._run_async_impl(ctx):
            yield event


root_agent = attach(Orchestrator(
    name="orchestrator",
    description=(
        "Runs Planner, then Guard, then Worker Hub once per message. "
        "Stops when the planner asks a question or the turn is plan-only."
    ),
    sub_agents=build_sub_agents(),
))
