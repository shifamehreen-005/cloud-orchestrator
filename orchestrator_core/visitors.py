"""Who is on the site. Each visitor has a chat, events, a plan, a list of pieces and a lock of their own.

A random cookie names the visitor. It holds no secret, and only names that this server gave are known.
Everything is in this program's memory, so the site must run as one program.
"""

from __future__ import annotations

import asyncio
import contextvars
import secrets
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from functools import partial
from typing import Any, AsyncIterator, Callable, Iterator, Optional

from orchestrator_core import checks, events, gemini_key, google_code, ledger, secrecy
from orchestrator_core.web_guard import is_public

EVENT_HISTORY = 500
IDLE_S = 30 * 60
UNPROVEN_S = 2 * 60  # A chat that never had a working key or code goes after this long.
SWEEP_S = 60  # How often idle chats are looked for.
MESSAGES_A_MINUTE = 20
MOST_VISITORS = 200
MOST_BUILDS = 3  # Builds and clean-ups at the same moment, for the whole site.
MOST_CHECKS = 3  # Questions to Google about a key or a code at the same moment, for the whole site.
CHECKS_FROM_ONE = 10  # Running or waiting from one address. A class or a jury can share one.
CHECKS_IN_LINE = 27  # How many more may wait for their turn,
CHECK_WAIT_S = 40  # and for how long.
AWAY_S = 5 * 60  # How long a chat waits for its last tab to load again.
CHECKS_A_MINUTE = 20  # From one address. A class can share one.

# Builds block a thread for minutes. They get threads of their own, so the site never waits for them.
_threads = ThreadPoolExecutor(max_workers=32, thread_name_prefix="turn")
_now = time.monotonic


class Refused(Exception):
    """The answer is no, with a code and plain words for the page."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


BUSY = "Something is already running. Wait for it to finish, then try again."
BUILDS_FULL = "Too many people are building right now. Nothing was changed. Try again in a minute."
CHECKS_FULL = "Too many people are connecting right now. Wait a moment, then try again."
TOO_MANY_CHECKS = "That's a lot of tries from one place. Wait a minute, then try again."
TOO_MANY = "That's a lot of messages. Wait a minute, then try again."
FULL = "Too many people are here right now. Try again in a few minutes."
GONE = "This session has ended. Start again."


def _count(times: deque[float], most: int, words: str) -> None:
    """One more in this minute, or a refusal."""
    while times and times[0] <= _now() - 60:
        times.popleft()
    if len(times) >= most:
        raise Refused(429, "too_many", words)
    times.append(_now())


class EventHub:
    """One visitor's events, for the snapshot and for the pages that listen. Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: list[dict[str, Any]] = []
        self._queues: dict[asyncio.Queue, Optional[asyncio.AbstractEventLoop]] = {}

    def history(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history)

    def clear(self) -> None:
        with self._lock:
            self._history.clear()

    def listen(self) -> tuple[asyncio.Queue, list[dict[str, Any]]]:
        """A queue of new events, and the ones before it. No event is in both. None in the queue is the end."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        queue: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._queues[queue] = loop
            return queue, list(self._history)

    def unlisten(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._queues.pop(queue, None)

    def hear(self, event: events.Event) -> None:
        payload = secrecy.for_people(event.to_dict(), ())
        with self._lock:
            self._history = [*self._history, payload][-EVENT_HISTORY:]
        self._pass_on(payload)

    def close(self) -> None:
        self.clear()
        self._pass_on(None)

    def _pass_on(self, item: Optional[dict[str, Any]]) -> None:
        with self._lock:
            listening = list(self._queues.items())
        for queue, loop in listening:
            try:
                if loop is not None:
                    loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:
                pass  # That loop is closed, so nobody listens.


class Visitor:
    def __init__(self, backend: Any) -> None:
        self.backend = backend
        self.hub = EventHub()
        self.lock = asyncio.Lock()  # One turn, clean-up or restart at a time.
        self.messages: list[dict[str, str]] = []
        self.busy = False  # A turn is running, so no plan can get a yes.
        self.ledger = ledger.Ledger(ledger.default_path())  # What this session really made.
        self.known = checks.Known()  # What Google said about their project, for a few minutes.
        self.last_used = _now()
        self.ended = False  # Nobody can reach this chat any more, so a build must not start another step.
        self.tabs: set[str] = set()  # The visitor's open pages. They share this chat.
        self.away = ""  # The last page that closed. Only the same tab, loaded again, finds this chat.
        self.stopping = False  # The page closed, so a build that runs stops before its next step.
        self._sent: deque[float] = deque()
        self.opened = _now()
        self.proven = False  # Google took this visitor's key or code, or there is a plan.
        self.checking = 0  # Checks of a key or a code that run or wait.

    def count_message(self) -> None:
        """On your own computer there is no limit."""
        if is_public():
            _count(self._sent, MESSAGES_A_MINUTE, TOO_MANY)

    @contextmanager
    def working(self, key: str = "", code: str = "", project: str = "") -> Iterator[tuple[gemini_key.Held, google_code.Held]]:
        """Everything the agents, the worker and clean-up do for this visitor happens inside this block.

        It is the one place that says for whom the server works. `key` is the Gemini key of this one request,
        and `code` is the Google Cloud code for `project`.
        in_thread() carries them to the worker's thread, and they are gone when the block ends.
        """
        self.busy = True
        if not self.away:
            self.stopping = False  # A new request from a page that is open.
        try:
            with (events.heard_by(self.hub.hear), checks.using(self.known), ledger.using(self.ledger), gemini_key.holding(key) as gemini,
                  google_code.holding(code, project, lambda: self.ended or self.stopping) as google):
                yield gemini, google
        finally:
            self.busy = False
            self.last_used = _now()

    async def start_over(self) -> None:
        await self.backend.reset()
        self.messages.clear()
        self.hub.clear()
        self.known = checks.Known()
        self.ledger = ledger.Ledger(ledger.default_path())


async def in_thread(call: Callable[..., Any], *args: Any) -> Any:
    """Runs a call that blocks, still for the same visitor."""
    context = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(_threads, partial(context.run, call, *args))


class Visitors:
    """Everybody who is here. Only the server's own loop changes it."""

    def __init__(self, new_backend: Callable[[], Any]) -> None:
        self._new_backend = new_backend
        self._here: dict[str, Visitor] = {}
        self._builds = 0
        self._checks = asyncio.Semaphore(MOST_CHECKS)
        self._line: list[str] = []  # The address of every check that runs or waits.
        self._asked: dict[str, deque[float]] = {}  # When each address tried a key or a code.
        self._empty: deque[str] = deque(maxlen=2000)  # Chats that went with nothing in them.

    def all(self) -> list[Visitor]:
        return list(self._here.values())

    def find(self, name: str, use: bool = True, tab: str = "") -> Optional[Visitor]:
        """`use` is False for what a page does by itself, so an open tab alone keeps nothing alive."""
        visitor = self._here.get(name)
        if visitor is None or (visitor.away and visitor.away != tab):
            return None
        if self._idle(visitor):
            self._drop(name)
            return None
        if use:
            visitor.last_used = _now()
        return visitor

    def open(self) -> tuple[str, Visitor]:
        self.sweep()
        if len(self._here) >= MOST_VISITORS:
            self._make_room()
        name, visitor = secrets.token_urlsafe(32), Visitor(self._new_backend())
        self._here[name] = visitor
        return name, visitor

    def end(self, name: str) -> None:
        """Nobody can reach this chat any more. A build that still runs stops before its next step."""
        if visitor := self._here.pop(name, None):
            visitor.ended = True
            visitor.hub.close()

    def leave(self, name: str, tab: str) -> None:
        """One page closed. The chat goes on while the same visitor has another one open.

        A reload looks the same as a close, so the chat waits a little for that same tab, and for nobody else.
        """
        visitor = self._here.get(name)
        if visitor is None:
            return
        if not tab:
            return self.end(name)
        visitor.tabs.discard(tab)
        if not visitor.tabs:
            visitor.away, visitor.stopping, visitor.last_used = tab, True, _now()

    @staticmethod
    def back(visitor: Visitor, tab: str) -> None:
        """This page is open. A build that is stopping still stops: its page said so."""
        visitor.tabs.add(tab)
        visitor.away = ""

    def sweep(self) -> None:
        for name, visitor in list(self._here.items()):
            if self._idle(visitor):
                self._drop(name)
        for address, times in list(self._asked.items()):
            if times[-1] <= _now() - 60:
                del self._asked[address]

    def _drop(self, name: str) -> None:
        if self._is_unproven(self._here[name]) and not self._here[name].messages:
            self._empty.append(name)
        self.end(name)

    def was_empty(self, name: str) -> bool:
        """This chat made room before its visitor had a working key. Nothing was lost, so no error is needed."""
        return name in self._empty

    def count_check(self, address: str) -> None:
        """Somebody tries a key or a code. A new chat is free, so this counts by address."""
        if is_public():
            _count(self._asked.setdefault(address, deque()), CHECKS_A_MINUTE, TOO_MANY_CHECKS)

    @asynccontextmanager
    async def checking(self, visitor: Visitor, address: str) -> AsyncIterator[None]:
        """A place to ask Google about a key or a code. Online only a few run at once, and a few wait."""
        if not is_public():
            yield
            return
        if len(self._line) >= MOST_CHECKS + CHECKS_IN_LINE or self._line.count(address) >= CHECKS_FROM_ONE:
            raise Refused(409, "busy", CHECKS_FULL)
        self._line.append(address)
        visitor.checking += 1
        try:
            try:
                await asyncio.wait_for(self._checks.acquire(), CHECK_WAIT_S)
            except TimeoutError:
                raise Refused(409, "busy", CHECKS_FULL) from None
            try:
                yield
            finally:
                self._checks.release()
        finally:
            self._line.remove(address)
            visitor.checking -= 1

    @contextmanager
    def building(self) -> Iterator[None]:
        if self._builds >= MOST_BUILDS:
            raise Refused(503, "busy", BUILDS_FULL)
        self._builds += 1
        try:
            yield
        finally:
            self._builds -= 1

    @staticmethod
    def _idle(visitor: Visitor) -> bool:
        """On your own computer a chat stays until you end it or stop the program."""
        if visitor.lock.locked() or visitor.checking:
            return False
        if visitor.away:
            return _now() - visitor.last_used > AWAY_S
        if not is_public():
            return False
        return _now() - visitor.last_used > IDLE_S or (Visitors._is_unproven(visitor) and _now() - visitor.opened > UNPROVEN_S)

    @staticmethod
    def _is_unproven(visitor: Visitor) -> bool:
        """Nobody loses anything when this chat goes."""
        return is_public() and not (visitor.proven or visitor.checking or visitor.ledger.pieces or visitor.lock.locked())

    def _make_room(self) -> None:
        """The oldest chat without a working key goes first. Never one with a working key, a plan or pieces."""
        if is_public():
            free = [(v.opened, name) for name, v in self._here.items() if self._is_unproven(v) or (v.away and not v.lock.locked())]
        else:
            free = [(v.last_used, name) for name, v in self._here.items() if not v.lock.locked()]
        if not free:
            raise Refused(503, "full", FULL)
        self._drop(min(free)[1])
