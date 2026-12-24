"""ADK tools for the planner. Planning never calls gcloud or creates buckets."""

# Do not postpone annotations here. ADK 1.2.1 rebuilds the tool signature and
# then looks up string annotations with get_type_hints(), which misses names
# such as `prompt` after that rebuild.

import pathlib
import sys
from typing import Any, Optional

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from google.adk.tools import FunctionTool
from google.adk.tools.tool_context import ToolContext

from cloud_orchestrator.agents.planner_agent.planner import plan_turn, visualize_plan


def _state(tool_context: Optional[ToolContext]) -> Any:
    if tool_context is None:
        return None
    return tool_context.state


@FunctionTool
def build_tool_plan(prompt: str, tool_context: Optional[ToolContext] = None) -> dict[str, Any]:
    """Plan one user turn and store the validated Plan on the session."""
    result = plan_turn(prompt, state=_state(tool_context))
    return result.as_tool_dict()


@FunctionTool
def visualize_tool_plan(
    tool_calls: Optional[list] = None,
    tool_context: Optional[ToolContext] = None,
) -> dict[str, Any]:
    """Return an inline Mermaid diagram. Never creates a -dag-images bucket."""
    steps = tool_calls
    if not steps and tool_context is not None:
        steps = list(tool_context.state.get("planned_tool_calls") or [])
    return visualize_plan(steps or [], state=_state(tool_context))
