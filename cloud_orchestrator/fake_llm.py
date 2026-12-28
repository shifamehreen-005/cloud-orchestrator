"""Offline BaseLlm that drives the real ADK runner with scripted tool calls.

Never talks to Gemini. Planner JSON still goes through ``complete_json``.
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any, AsyncGenerator, Callable, Optional

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

CompleteFn = Callable[[str], str]

_LOCK = threading.Lock()
_FAKE: Optional["ScriptedLlm"] = None
_JSON_QUEUE: list[Any] = []
_JSON_DEFAULT: Any = None


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def fake_enabled() -> bool:
    if _truthy(os.getenv("FAKE_LLM")):
        return True
    model = (os.getenv("MODEL") or "").strip().lower()
    return model in {"fake", "fake-llm", "scripted"}


def set_planner_script(replies: list[Any] | None, default: Any = None) -> None:
    """Queue planner JSON objects (or strings) for ``complete_json``."""
    global _JSON_DEFAULT
    with _LOCK:
        _JSON_QUEUE.clear()
        if replies:
            _JSON_QUEUE.extend(replies)
        _JSON_DEFAULT = default


def complete_json(prompt: str) -> str | None:
    """Return the next scripted planner reply, or None to use the real client."""
    del prompt
    if not fake_enabled() and not _JSON_QUEUE and _JSON_DEFAULT is None and _FAKE is None:
        return None
    with _LOCK:
        if _JSON_QUEUE:
            item = _JSON_QUEUE.pop(0)
        elif _JSON_DEFAULT is not None:
            item = _JSON_DEFAULT
        elif fake_enabled():
            item = {
                "project": os.getenv("GOOGLE_CLOUD_PROJECT") or "demo-project",
                "region": "",
                "name_prefix": "",
                "create_resources": False,
                "steps": [],
                "questions": ["What should I build?"],
                "approved": [],
                "reply": "I need a bit more detail.",
                "language": "en",
            }
        else:
            return None
    if isinstance(item, str):
        return item
    return json.dumps(item)


def _tool_names(llm_request: LlmRequest) -> set[str]:
    names = set(getattr(llm_request, "tools_dict", None) or {})
    config = getattr(llm_request, "config", None)
    for tool in getattr(config, "tools", None) or []:
        for decl in getattr(tool, "function_declarations", None) or []:
            name = getattr(decl, "name", None)
            if name:
                names.add(str(name))
    return names


def _last_user_text(llm_request: LlmRequest) -> str:
    for content in reversed(list(llm_request.contents or [])):
        if getattr(content, "role", "") != "user":
            continue
        parts = getattr(content, "parts", None) or []
        texts = [part.text for part in parts if getattr(part, "text", None)]
        if texts:
            return "\n".join(texts).strip()
    return ""


def _function_responses(llm_request: LlmRequest) -> list[str]:
    names: list[str] = []
    for content in llm_request.contents or []:
        for part in getattr(content, "parts", None) or []:
            response = getattr(part, "function_response", None)
            if response is not None and getattr(response, "name", None):
                names.append(str(response.name))
    return names


def _call(name: str, args: dict[str, Any] | None = None) -> LlmResponse:
    return LlmResponse(
        content=types.Content(
            role="model",
            parts=[types.Part(function_call=types.FunctionCall(name=name, args=args or {}))],
        )
    )


def _text(message: str) -> LlmResponse:
    return LlmResponse(
        content=types.Content(role="model", parts=[types.Part(text=message)])
    )


class ScriptedLlm(BaseLlm):
    """Calls the helper tools the live agents are instructed to call."""

    model: str = "fake-llm"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        del stream
        names = _tool_names(llm_request)
        seen = _function_responses(llm_request)
        user = _last_user_text(llm_request) or "plan"

        if "build_tool_plan" in names:
            if "build_tool_plan" not in seen:
                yield _call("build_tool_plan", {"prompt": user})
                return
            if "visualize_tool_plan" in names and "visualize_tool_plan" not in seen:
                yield _call("visualize_tool_plan", {})
                return
            yield _text("")
            return

        if "check_session_plan" in names:
            if "check_session_plan" not in seen:
                yield _call("check_session_plan", {})
                return
            yield _text("")
            return

        if "execute_session_plan" in names:
            if "execute_session_plan" not in seen:
                yield _call("execute_session_plan", {})
                return
            yield _text("")
            return

        yield _text("Ready.")


def get_fake_llm() -> ScriptedLlm:
    global _FAKE
    with _LOCK:
        if _FAKE is None:
            _FAKE = ScriptedLlm(model="fake-llm")
        return _FAKE


def install_fake_llm(planner_replies: list[Any] | None = None, default: Any = None) -> ScriptedLlm:
    """Turn on the fake LLM for this process and load planner JSON replies."""
    os.environ["FAKE_LLM"] = "1"
    set_planner_script(planner_replies, default=default)
    return get_fake_llm()
