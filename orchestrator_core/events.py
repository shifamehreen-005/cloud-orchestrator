from __future__ import annotations
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Iterator, Optional, Union

AGENTS = {"orchestrator": "🧭", "planner": "🧠", "guard": "🛡️", "worker": "🔧", "gcloud": "☁️"}
KINDS = {"phase", "question", "plan", "step_start", "step_end", "summary", "error", "info"}

@dataclass
class Event:
    kind: str
    agent: str
    message: str
    step_id: str = ""
    action: str = ""
    status: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

_subscribers: list[Callable[[Event], None]] = []

def subscribe(fn: Callable[[Event], None]) -> Callable[[], None]:
    _subscribers.append(fn)
    return lambda: _subscribers.remove(fn) if fn in _subscribers else None

_listener: ContextVar[Optional[Callable[[Event], None]]] = ContextVar("who_hears_the_events", default=None)

@contextmanager
def heard_by(fn: Callable[[Event], None]) -> Iterator[None]:
    """`fn` hears what happens inside this block, and nothing else. `subscribe` hears everybody."""
    mark = _listener.set(fn)
    try:
        yield
    finally:
        _listener.reset(mark)

def emit(kind: str, agent: str, message: str, **kw: Any) -> Event:
    from orchestrator_core.results import redact
    ev = Event(kind=kind, agent=agent, message=redact(message), **{k: redact(v) for k, v in kw.items()})
    own = _listener.get()
    for fn in [*_subscribers, *([own] if own else [])]:
        try:
            fn(ev)
        except Exception:
            pass
    return ev

EVERY_S = 4.0  # Nobody waits longer than this without a word.

@contextmanager
def still(agent: str, words: Union[str, Callable[[], str]], at_once: bool = True) -> Iterator[None]:
    """Says what is happening now, and again every few seconds until the block ends."""
    began, over = time.monotonic(), threading.Event()

    def say(waited: int = 0, again: bool = False) -> None:
        doing = words() if callable(words) else words
        emit("info", agent, f"{doing} ({waited} s)" if again else doing, data={"waited": waited, "doing": doing} if again else {})

    def go_on() -> None:
        while not over.wait(EVERY_S):
            say(int(time.monotonic() - began), again=True)

    if at_once:
        say()
    # In a copy of this context, so only the people who hear this block hear it.
    thread = threading.Thread(target=copy_context().run, args=(go_on,), daemon=True, name="still")
    thread.start()
    try:
        yield
    finally:
        over.set()
        thread.join()
