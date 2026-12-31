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

from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.planner_agent.planner import plan_turn, visualize_plan


def _state(tool_context: Optional[ToolContext]) -> Any:
    if tool_context is None:
        return None
    return tool_context.state


def _typed_message(tool_context: Optional[ToolContext]) -> str:
    """The text the user really sent this turn, or "" when there is none."""
    if tool_context is None:
        return ""
    content = getattr(tool_context, "user_content", None)
    if content is None:
        invocation = getattr(tool_context, "_invocation_context", None)
        content = getattr(invocation, "user_content", None)
    parts = getattr(content, "parts", None) or []
    return "\n".join(part.text for part in parts if getattr(part, "text", None)).strip()


@FunctionTool
def build_tool_plan(prompt: str, tool_context: Optional[ToolContext] = None) -> dict[str, Any]:
    """Plan one user turn and store the validated Plan on the session."""
    state = _state(tool_context)
    turn_id = getattr(tool_context, "invocation_id", None)
    if turn_id and state.get(sess.PLAN_TURN_ID) == turn_id:
        # Planning the same message twice would use up a "yes" or an approval.
        return state.get(sess.PLAN_TURN_RESULT)
    # `prompt` is the model's copy and can be reworded. Create requests and
    # approvals must come from what the user typed.
    result = plan_turn(_typed_message(tool_context) or prompt, state=state).as_tool_dict()
    if turn_id:
        state[sess.PLAN_TURN_ID] = turn_id
        state[sess.PLAN_TURN_RESULT] = result
    return result


@FunctionTool
def visualize_tool_plan(
    tool_context: Optional[ToolContext] = None,
) -> dict[str, Any]:
    """Return an inline Mermaid diagram. Never creates a -dag-images bucket."""
    steps = []
    if tool_context is not None:
        steps = list(tool_context.state.get("planned_tool_calls") or [])
    return visualize_plan(steps, state=_state(tool_context))
