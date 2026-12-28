"""ADK 2 runner helpers: Workflow roots, event text, and tool confirmation."""

from __future__ import annotations

from typing import Any, Iterable

CONFIRM_NAME = "adk_request_confirmation"
YES = {"yes", "y", "approve", "approved", "confirm", "ok", "sí", "si"}
NO = {"no", "n", "decline", "declined", "reject", "cancel", "deny"}
APPROVAL_PROMPT = (
    "This step costs money or cannot be undone. "
    "Reply yes to approve it, or no to leave it unbuilt."
)


def make_runner(root: Any, app_name: str):
    """Build an InMemoryRunner for a BaseAgent or a Workflow node."""
    from google.adk.apps import App, ResumabilityConfig
    from google.adk.runners import InMemoryRunner

    app = App(
        name=app_name,
        root_agent=root,
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
    return InMemoryRunner(app=app)


def event_text(event: Any) -> str:
    content = getattr(event, "content", None)
    parts = getattr(content, "parts", None) or []
    chunks = [part.text for part in parts if getattr(part, "text", None)]
    return "\n".join(chunks).strip()


def confirmation_request(event: Any) -> dict[str, Any] | None:
    content = getattr(event, "content", None)
    for part in getattr(content, "parts", None) or []:
        call = getattr(part, "function_call", None)
        if call is not None and getattr(call, "name", "") == CONFIRM_NAME:
            return {
                "id": getattr(call, "id", None),
                "name": CONFIRM_NAME,
                "args": dict(getattr(call, "args", None) or {}),
            }
    return None


def user_visible_reply(events: Iterable[Any]) -> str:
    """Collect orchestrator speech. Helper tool text stays out of the reply."""
    chunks: list[str] = []
    pending = None
    for event in events:
        if getattr(event, "author", "") == "user":
            continue
        request = confirmation_request(event)
        if request:
            pending = request
            continue
        text = event_text(event)
        if not text:
            continue
        author = str(getattr(event, "author", "") or "")
        if author in {"orchestrator", "speak", "reply"}:
            chunks.append(text)
    if chunks:
        return "\n".join(chunks).strip()
    if pending:
        return APPROVAL_PROMPT
    return ""


def confirmation_response_content(request: dict[str, Any], confirmed: bool):
    from google.genai import types

    return types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    id=request.get("id"),
                    name=CONFIRM_NAME,
                    response={"confirmed": bool(confirmed)},
                )
            )
        ],
    )


def interpret_confirmation_text(text: str) -> bool | None:
    token = (text or "").strip().lower().strip(".!")
    if token in YES:
        return True
    if token in NO:
        return False
    if token.startswith("i approve") or token.startswith("apruebo"):
        return True
    return None


async def collect_run(runner: Any, *, user_id: str, session_id: str, message: Any) -> list[Any]:
    events = []
    async for event in runner.run_async(
        user_id=user_id,
        session_id=session_id,
        new_message=message,
    ):
        events.append(event)
    return events


def pending_confirmation(events: Iterable[Any]) -> dict[str, Any] | None:
    found = None
    for event in events:
        request = confirmation_request(event)
        if request:
            found = request
    return found


async def run_chat_turn(
    runner: Any,
    *,
    user_id: str,
    session_id: str,
    text: str,
    pending: dict[str, Any] | None,
) -> tuple[str, dict[str, Any] | None]:
    """Send one user message, answering a tool-confirmation pause when needed."""
    from google.genai import types

    if pending is not None:
        decision = interpret_confirmation_text(text)
        if decision is None:
            return APPROVAL_PROMPT, pending
        message = confirmation_response_content(pending, decision)
    else:
        message = types.Content(role="user", parts=[types.Part.from_text(text=text)])
    events = await collect_run(
        runner, user_id=user_id, session_id=session_id, message=message
    )
    reply = user_visible_reply(events)
    nxt = pending_confirmation(events)
    if nxt and not reply:
        reply = APPROVAL_PROMPT
    return reply, nxt
