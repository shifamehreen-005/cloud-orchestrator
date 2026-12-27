"""Single-voice orchestrator: helpers run internally; only this agent speaks."""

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

from cloud_orchestrator.agents.orchestrator.conversation import (
    emit_phase,
    reply_from_state,
)
from cloud_orchestrator.agents.orchestrator.flow import should_run_worker, stages_after_planner
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.planner_agent.agent import make_planner_agent
from orchestrator_core.devlog import attach
from orchestrator_core.messages import error_card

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


def _user_text(ctx: InvocationContext) -> str:
    content = getattr(ctx, "user_content", None)
    parts = getattr(content, "parts", None) or []
    return "\n".join(part.text for part in parts if getattr(part, "text", None)).strip()


def _speak(ctx: InvocationContext, text: str) -> Event:
    return Event(
        author="orchestrator",
        invocation_id=ctx.invocation_id,
        content=types.Content(
            role="model",
            parts=[types.Part(text=text)],
        ),
    )


async def _run_silently(agent, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
    """Run a helper agent and keep its state writes, without chat text."""
    async for event in agent.run_async(ctx):
        silent = event.model_copy(deep=True)
        silent.content = None
        yield silent


class Orchestrator(BaseAgent):
    """Runs planning, checking, and building. Speaks to the user once per turn."""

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
        latest = _user_text(ctx)

        emit_phase("Planning")
        async for event in _run_silently(planner, ctx):
            yield event

        state = ctx.session.state
        if state.get(sess.PLAN_TURN_ID) != ctx.invocation_id:
            # The plan on the session is from an earlier message. Do not run it again.
            language = str(state.get(sess.REPLY_LANGUAGE) or "en")
            yield _speak(
                ctx,
                error_card(
                    "This message was not planned. Nothing was created."
                    if language != "es"
                    else "Este mensaje no se planificó. No se creó nada.",
                    "Please send it again."
                    if language != "es"
                    else "Envíalo de nuevo, por favor.",
                    language,
                ),
            )
            return
        if "guard" not in stages_after_planner(state):
            yield _speak(ctx, reply_from_state(state, latest))
            return
        if guard is not None:
            emit_phase("Checking")
            async for event in _run_silently(guard, ctx):
                yield event
        if worker is not None and should_run_worker(ctx.session.state):
            emit_phase("Building")
            async for event in _run_silently(worker, ctx):
                yield event
        yield _speak(ctx, reply_from_state(ctx.session.state, latest))

    @override
    async def _run_live_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        async for event in self._run_async_impl(ctx):
            yield event


root_agent = attach(Orchestrator(
    name="orchestrator",
    description=(
        "The only agent that talks to the user. Plans, checks, and builds "
        "Google Cloud resources from plain English."
    ),
    sub_agents=build_sub_agents(),
))
