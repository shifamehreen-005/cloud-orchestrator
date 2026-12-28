"""ADK package root. The live app is the Planner → Guard → Worker orchestrator."""

from cloud_orchestrator.agents.orchestrator.agent import root_agent

__all__ = ["root_agent"]
