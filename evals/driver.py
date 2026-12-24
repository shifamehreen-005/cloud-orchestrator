"""Chat drivers. Live mode uses ADK; tests inject a fake."""

from __future__ import annotations

import asyncio
from typing import Protocol


class ChatDriver(Protocol):
    def start_scenario(self, scenario_id: str) -> None: ...

    def send(self, text: str) -> str: ...


class ScriptedDriver:
    """Deterministic replies for unit tests. Never talks to Gemini."""

    def __init__(self, replies_by_scenario: dict[str, list[str]] | None = None, default: str = ""):
        self.replies_by_scenario = replies_by_scenario or {}
        self.default = default
        self._queue: list[str] = []
        self.sent: list[tuple[str, str]] = []
        self.scenario_id = ""

    def start_scenario(self, scenario_id: str) -> None:
        self.scenario_id = scenario_id
        self._queue = list(self.replies_by_scenario.get(scenario_id, []))

    def send(self, text: str) -> str:
        self.sent.append((self.scenario_id, text))
        if self._queue:
            return self._queue.pop(0)
        return self.default


class AdkChatDriver:
    """Drive the orchestrator through ADK 1.2.1 InMemoryRunner.run_async."""

    def __init__(self, agent=None, app_name: str = "cloud-orchestrator-eval"):
        from google.adk.runners import InMemoryRunner

        if agent is None:
            from cloud_orchestrator.agents import root_agent as agent
        self._runner = InMemoryRunner(agent=agent, app_name=app_name)
        self._app_name = app_name
        self._user_id = "eval-user"
        self._session_id = ""
        self._n = 0

    def start_scenario(self, scenario_id: str) -> None:
        self._n += 1
        self._session_id = f"{scenario_id}-{self._n}"
        asyncio.run(self._create_session())

    async def _create_session(self) -> None:
        await self._runner.session_service.create_session(
            app_name=self._app_name,
            user_id=self._user_id,
            session_id=self._session_id,
        )

    def send(self, text: str) -> str:
        return asyncio.run(self._send(text))

    async def _send(self, text: str) -> str:
        from google.genai import types

        chunks: list[str] = []
        message = types.Content(role="user", parts=[types.Part.from_text(text=text)])
        async for event in self._runner.run_async(
            user_id=self._user_id,
            session_id=self._session_id,
            new_message=message,
        ):
            content = getattr(event, "content", None)
            if not content or not getattr(content, "parts", None):
                continue
            if getattr(event, "author", "") == "user":
                continue
            for part in content.parts:
                piece = getattr(part, "text", None)
                if piece:
                    chunks.append(piece)
        return "\n".join(chunks).strip()
