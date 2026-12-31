"""ADK 2 runner helpers: Workflow roots and the one reply the user sees."""

from __future__ import annotations

from typing import Any, Iterable, Optional

from google.adk.plugins.base_plugin import BasePlugin

from orchestrator_core import secrecy, secret_box


class KeepSecretsOut(BasePlugin):
    """Hides what the user typed before ADK saves it or shows it to any agent."""

    def __init__(self) -> None:
        super().__init__(name="keep_secrets_out")

    async def on_user_message_callback(self, *, invocation_context: Any, user_message: Any) -> Any:
        message = user_message.model_copy(deep=True)
        for part in message.parts or []:
            if part.text:
                part.text = secrecy.hide_typed(part.text, invocation_context.session.state)
        return message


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


async def run_chat_turn(
    runner: Any, *, user_id: str, session_id: str, text: str, secrets: Optional[secret_box.Typed] = None
) -> str:
    """Send one user message and return the reply. Consent is decided in agents/consent.py.

    `secrets` were typed in the boxes on the plan. None means this chat has no such box.
    """
    from google.genai import types

    message = types.Content(role="user", parts=[types.Part.from_text(text=text)])
    with secret_box.holding(secrets):
        events = [
            event async for event in runner.run_async(user_id=user_id, session_id=session_id, new_message=message)
        ]
    return user_visible_reply(events)
