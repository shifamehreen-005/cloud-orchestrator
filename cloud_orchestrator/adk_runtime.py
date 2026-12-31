"""ADK 2 runner helpers: Workflow roots and the one reply the user sees."""

from __future__ import annotations

from typing import Any, Iterable

from google.adk.plugins.base_plugin import BasePlugin

from orchestrator_core import secrecy


def holder_key(app_name: str, user_id: str, session_id: str) -> str:
    """Which secrets belong to a session. See orchestrator_core/secrecy.py."""
    return f"{app_name}/{user_id}/{session_id}"


def session_holder(session: Any) -> str:
    return holder_key(session.app_name, session.user_id, session.id)


class KeepSecretsOut(BasePlugin):
    """Masks what the user typed before ADK saves it or shows it to any agent."""

    def __init__(self) -> None:
        super().__init__(name="keep_secrets_out")
        self._sessions: set[str] = set()

    async def on_user_message_callback(self, *, invocation_context: Any, user_message: Any) -> Any:
        session = invocation_context.session
        holder = session_holder(session)
        self._sessions.add(holder)
        asked, seen = secrecy.asked_for(session.state), str(dict(session.state))
        message = user_message.model_copy(deep=True)
        for part in message.parts or []:
            if part.text:
                part.text = secrecy.take(holder, part.text, asked=asked, seen=seen)
        return message

    async def close(self) -> None:
        for holder in self._sessions:
            secrecy.forget(holder)


def web_app(root: Any, name: str):
    """What `adk web` loads: the agent, with secrets kept out of its sessions."""
    from google.adk.apps import App

    return App(name=name, root_agent=root, plugins=[KeepSecretsOut()])


def make_runner(root: Any, app_name: str):
    """Build an InMemoryRunner for a BaseAgent or a Workflow node."""
    from google.adk.apps import App, ResumabilityConfig
    from google.adk.runners import InMemoryRunner

    app = App(
        name=app_name,
        root_agent=root,
        plugins=[KeepSecretsOut()],
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
    return InMemoryRunner(app=app)


def event_text(event: Any) -> str:
    content = getattr(event, "content", None)
    parts = getattr(content, "parts", None) or []
    chunks = [part.text for part in parts if getattr(part, "text", None)]
    return "\n".join(chunks).strip()


def user_visible_reply(events: Iterable[Any]) -> str:
    """Collect orchestrator speech. Helper tool text stays out of the reply."""
    chunks = [
        event_text(event)
        for event in events
        if str(getattr(event, "author", "") or "") in {"orchestrator", "speak", "reply"}
    ]
    return "\n".join(chunk for chunk in chunks if chunk).strip()


async def run_chat_turn(runner: Any, *, user_id: str, session_id: str, text: str) -> str:
    """Send one user message and return the reply. Consent is decided in agents/consent.py."""
    from google.genai import types

    message = types.Content(role="user", parts=[types.Part.from_text(text=text)])
    events = [
        event async for event in runner.run_async(user_id=user_id, session_id=session_id, new_message=message)
    ]
    return user_visible_reply(events)
