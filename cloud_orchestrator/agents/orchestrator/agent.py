"""Single-voice orchestrator: a Workflow of helper nodes, one spoken reply."""

from __future__ import annotations

import logging
import pathlib
import sys
from typing import Any

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from google.adk import Event, Workflow
from google.adk.agents.context import Context

from cloud_orchestrator.adk_runtime import web_app
from cloud_orchestrator.agents.orchestrator.conversation import (
    emit_phase,
    reply_from_state,
)
from cloud_orchestrator.agents.orchestrator.flow import should_run_worker, stages_after_planner
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.planner_agent.llm_agent import make_planner_agent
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
        from cloud_orchestrator.agents.worker_hub_agent.hub import make_worker_hub_agent

        return make_worker_hub_agent()
    except Exception:
        try:
            from cloud_orchestrator.agents.worker_hub_agent.hub import root_agent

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


def _user_text(ctx: Context) -> str:
    content = getattr(ctx, "user_content", None)
    parts = getattr(content, "parts", None) or []
    return "\n".join(part.text for part in parts if getattr(part, "text", None)).strip()


def _state(ctx: Context) -> Any:
    state = getattr(ctx, "state", None)
    if state is not None:
        return state
    session = getattr(ctx, "session", None)
    return getattr(session, "state", None) or {}


def speak(ctx: Context) -> Event:
    """The only node that talks to the user."""
    state = _state(ctx)
    latest = _user_text(ctx)
    if state.get(sess.PLAN_TURN_ID) != ctx.invocation_id:
        language = str(state.get(sess.REPLY_LANGUAGE) or "en")
        return Event(
            message=error_card(
                "This message was not planned. Nothing was created."
                if language != "es"
                else "Este mensaje no se planificó. No se creó nada.",
                "Please send it again."
                if language != "es"
                else "Envíalo de nuevo, por favor.",
                language,
            )
        )
    return Event(message=reply_from_state(state, latest))


def route_after_planner(ctx: Context) -> Event:
    state = _state(ctx)
    emit_phase("Planning")
    if state.get(sess.PLAN_TURN_ID) != ctx.invocation_id:
        return Event(route="SPEAK")
    if "guard" not in stages_after_planner(state):
        return Event(route="SPEAK")
    return Event(route="CHECK")


def route_after_guard(ctx: Context) -> Event:
    state = _state(ctx)
    emit_phase("Checking")
    if should_run_worker(state):
        emit_phase("Building")
        return Event(route="BUILD")
    return Event(route="SPEAK")


def build_workflow(
    planner=None,
    guard=None,
    worker=None,
    *,
    load_helpers: bool = True,
    sub_agents=None,
) -> Workflow:
    """Plan, optionally check and build, then speak once."""
    if sub_agents is not None:
        by_name = {getattr(agent, "name", ""): agent for agent in sub_agents}
        planner = by_name.get("planner_agent") or (sub_agents[0] if sub_agents else None)
        guard = by_name.get("guard_agent_v1")
        worker = by_name.get("worker_hub_agent")
        load_helpers = False
    if planner is None and load_helpers:
        planner = make_planner_agent()
    if guard is None and load_helpers:
        guard = _load_guard_agent()
    if worker is None and load_helpers:
        worker = _load_worker_agent()

    edges: list[Any] = [("START", planner, route_after_planner)]
    if guard is not None:
        edges.append((route_after_planner, {"CHECK": guard, "SPEAK": speak}))
        if worker is not None:
            edges.append((guard, route_after_guard))
            edges.append((route_after_guard, {"BUILD": worker, "SPEAK": speak}))
            edges.append((worker, speak))
        else:
            edges.append((guard, speak))
    else:
        edges.append((route_after_planner, {"SPEAK": speak, "CHECK": speak}))
    return Workflow(
        name="orchestrator",
        description=(
            "The only agent that talks to the user. Plans, checks, and builds "
            "Google Cloud resources from plain English."
        ),
        edges=edges,
    )


def Orchestrator(name: str = "orchestrator", sub_agents=None, description: str = "", **_kwargs):
    """Compatibility constructor used by safety tests. Returns a Workflow."""
    del name, description
    if sub_agents is None:
        return attach_workflow(build_workflow())
    return attach_workflow(build_workflow(sub_agents=sub_agents))


def attach_workflow(workflow: Workflow) -> Workflow:
    attach(workflow)
    return workflow


root_agent = attach_workflow(build_workflow())
app = web_app(root_agent, "orchestrator")
