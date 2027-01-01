"""Worker hub: registry-backed plan execution."""

from cloud_orchestrator.adk_runtime import web_app

from .hub import make_worker_hub_agent, root_agent

app = web_app(root_agent, "worker_hub_agent")

__all__ = ["app", "make_worker_hub_agent", "root_agent"]
