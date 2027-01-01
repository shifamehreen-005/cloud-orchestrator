"""Run an agent's one tool without asking Gemini which tool to use.

Each helper agent has one job, and code already knows which tool does it. Asking
the model would only add a chance to skip the tool, or to stop on a busy Google.
"""

from __future__ import annotations

from typing import Any, Callable

from google.adk.models.llm_response import LlmResponse
from google.genai import types


def _reply(part: types.Part) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[part]))


def tool_call(name: str, **args: Any) -> LlmResponse:
    return _reply(types.Part(function_call=types.FunctionCall(name=name, args=args)))


def silence() -> LlmResponse:
    """End the agent's turn. Only the orchestrator talks to the user."""
    return _reply(types.Part(text=""))


def always_call(name: str) -> Callable[..., LlmResponse]:
    """A before_model_callback: call the tool once, then stop."""

    def before_model(callback_context: Any, llm_request: Any) -> LlmResponse:
        del callback_context
        last = (llm_request.contents or [None])[-1]
        for part in getattr(last, "parts", None) or []:
            if getattr(part.function_response, "name", None) == name:
                return silence()
        return tool_call(name)

    return before_model
