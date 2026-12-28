from __future__ import annotations
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Callable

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

def emit(kind: str, agent: str, message: str, **kw: Any) -> Event:
    from orchestrator_core.results import redact
    ev = Event(kind=kind, agent=agent, message=redact(message), **{k: redact(v) for k, v in kw.items()})
    for fn in list(_subscribers):
        try:
            fn(ev)
        except Exception:
            pass
    return ev
