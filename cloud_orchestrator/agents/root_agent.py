"""Compatibility alias for older imports. The ADK app uses the orchestrator."""

from cloud_orchestrator.agents.orchestrator.agent import root_agent

__all__ = ["root_agent"]
