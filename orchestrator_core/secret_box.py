"""The one door for a real password: a box on the plan, sent with the yes.

The value lives in this turn only. It is not in the message, the plan, the session,
an event or a log, and it is gone when the turn ends. Only a field that the action's
own model declares secret (SecretStr) can receive it, by step id and field name.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from getpass import getpass
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

from orchestrator_core.registry import secret_fields

Typed = dict[str, dict[str, str]]  # step id -> field -> value
_typed: ContextVar[Optional[Typed]] = ContextVar("typed_secrets", default=None)


@contextmanager
def holding(values: Optional[Typed]) -> Iterator[None]:
    """Keep these values for one turn. None means this chat has no box."""
    mark = _typed.set(values)
    try:
        yield
    finally:
        _typed.reset(mark)
        if values is not None:
            values.clear()


def typed() -> Optional[Typed]:
    return _typed.get()


def known() -> tuple[str, ...]:
    """The values of this turn, to hide them wherever they turn up."""
    return tuple(value for fields in (typed() or {}).values() for value in fields.values() if value)


def wanted(steps: Iterable[Any]) -> list[tuple[str, str]]:
    """(step id, field) for every box this plan needs."""
    return [(step.id, field) for step in steps for field in secret_fields(step.action)]


def only_wanted(steps: Iterable[Any], sent: Mapping[str, Mapping[str, Any]] | None) -> Typed:
    """What was sent for the boxes of this plan. Anything else is dropped."""
    kept: Typed = {}
    for step_id, field in wanted(steps):
        value = ((sent or {}).get(step_id) or {}).get(field)
        if value is not None and value.strip():
            kept.setdefault(step_id, {})[field] = value
    return kept


def ask_in_terminal(message: str, state: Any, read: Optional[Callable[[str], str]] = None) -> Optional[Typed]:
    """After a yes in a terminal, asks for each password without showing it. None when nothing is needed."""
    from cloud_orchestrator.agents import consent
    from orchestrator_core.messages import resource_from_step
    from orchestrator_core.plan_facts import secret_label

    plan = consent.waiting_plan(state)
    if plan is None or not wanted(plan.steps) or not consent.reads_as_yes(message, state):
        return None
    language = str(state.get("reply_language") or "en")
    by_id = {step.id: step for step in plan.steps}
    sent: dict[str, dict[str, str]] = {}
    for step_id, field in wanted(plan.steps):
        label = f"{secret_label(field, language)} ({resource_from_step(by_id[step_id].model_dump())}): "
        sent.setdefault(step_id, {})[field] = (read or getpass)(label)
    return only_wanted(plan.steps, sent)
