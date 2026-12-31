"""The one door for a real password: a box on the plan, sent with the yes.

The value lives in this turn only. It is not in the message, the plan, the session,
an event or a log, and it is gone when the turn ends. Only a field that the action's
own model declares secret (SecretStr) can receive it, by step id and field name.
"""

from __future__ import annotations

import sys
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from getpass import getpass
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

from orchestrator_core.registry import secret_fields
from orchestrator_core.results import Status

Typed = dict[str, dict[str, str]]  # step id -> field -> value
_typed: ContextVar[Optional[Typed]] = ContextVar("typed_secrets", default=None)


# Our own floor for a database that can be reached over a network. Google has no fixed rule: a server
# can have a password policy, but a new one has none until its owner turns it on.
# https://cloud.google.com/sql/docs/postgres/built-in-authentication#instance_password_policies
MIN_LENGTH = {"cloud_sql.create_instance": 8, "cloud_sql.create_user": 8}


def problem(action: str, value: str, language: str = "en") -> str:
    """Why this password would fail, or "". Never repeats it."""
    shortest = MIN_LENGTH.get(action)
    if not shortest:
        return ""
    if any(unicodedata.category(letter) == "Cc" for letter in value):
        return "It has a character that can't be used in a password." if language != "es" else "Tiene un carácter que no se puede usar en una contraseña."
    if len(value) < shortest:
        return f"Use at least {shortest} characters." if language != "es" else f"Usa al menos {shortest} caracteres."
    return ""


def _too_plain(step: Any, value: str, language: str) -> str:
    """A password that is also a name in its step, or a status word. Hiding it would hide that word and point at it."""
    word = value.strip().lower()
    names = {str(setting).lower() for setting in step.params.values() if isinstance(setting, str)}
    if word in names or word in {status.value for status in Status}:
        return "It's too easy to guess." if language != "es" else "Es demasiado fácil de adivinar."
    return ""


def first_problem(steps: Iterable[Any], sent: Optional[Typed], language: str = "en") -> str:
    """The first typed password of this plan that would fail, or "". An empty box is not checked here."""
    for step in steps:
        for value in ((sent or {}).get(step.id) or {}).values():
            if wrong := problem(step.action, value, language) or _too_plain(step, value, language):
                start = "A password won't work." if language != "es" else "Una contraseña no va a funcionar."
                return f"{start} {wrong}"
    return ""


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
        for _try in range(3):
            value = (read or getpass)(label)
            wrong = problem(by_id[step_id].action, value, language)
            if not value or not wrong:
                break
            print(wrong, file=sys.stderr)
        sent.setdefault(step_id, {})[field] = value
    return only_wanted(plan.steps, sent)
