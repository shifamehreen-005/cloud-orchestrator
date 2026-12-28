"""Chat drivers. Live mode uses ADK; tests inject a fake."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol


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
    """Drive the orchestrator through the ADK InMemoryRunner."""

    def __init__(self, agent=None, app_name: str = "cloud-orchestrator-eval"):
        from cloud_orchestrator.adk_runtime import make_runner

        if agent is None:
            from cloud_orchestrator.agents import root_agent as agent
        self._runner = make_runner(agent, app_name)
        self._app_name = app_name
        self._user_id = "eval-user"
        self._session_id = ""
        self._n = 0
        self._pending_confirmation: dict[str, Any] | None = None

    def start_scenario(self, scenario_id: str) -> None:
        self._n += 1
        self._session_id = f"{scenario_id}-{self._n}"
        self._pending_confirmation = None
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
        from cloud_orchestrator.adk_runtime import run_chat_turn

        reply, self._pending_confirmation = await run_chat_turn(
            self._runner,
            user_id=self._user_id,
            session_id=self._session_id,
            text=text,
            pending=self._pending_confirmation,
        )
        return reply
