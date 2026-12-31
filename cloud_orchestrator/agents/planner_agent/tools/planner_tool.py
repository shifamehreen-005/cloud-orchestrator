"""ADK tools for the planner. Planning never calls gcloud or creates buckets."""

# Do not postpone annotations here. Tool declaration still rebuilds the
# signature and looks up annotations; keep real types, not postponed strings.
# Re-checked on google-adk 2.17.1.

import pathlib
import sys
from typing import Any, Optional

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from google.adk.tools import FunctionTool
from google.adk.tools.tool_context import ToolContext

from cloud_orchestrator.adk_runtime import session_holder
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
    # `prompt` can be reworded by a model. A yes must come from what the user typed.
    message = prompt if tool_context is None else _typed_message(tool_context)
    if (session := getattr(tool_context, "session", None)) is not None and hasattr(session, "app_name"):
        state[sess.SECRET_HOLDER] = session_holder(session)
    result = plan_turn(message, state=state).as_tool_dict()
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
