"""What to say when the thing a step should make is already there.

The user agreed to the plan, so a handler that finds something else must say so
and stop. Every create handler ends here instead of returning "exists" itself.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Optional

from orchestrator_core.results import ActionResult, Status

# (what it is, what is there now, what the plan says). None now means Google did not tell us.
Check = tuple[str, Any, Any]

DIFFERENT = "already there, but different"


def parsed(stdout: str) -> dict[str, Any]:
    """The JSON object from a describe command, or {} when it can't be read."""
    try:
        data = json.loads(stdout or "")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def last(value: Any) -> Optional[str]:
    """The short name at the end of a Google resource path. None when there is none."""
    return str(value).rstrip("/").rsplit("/", 1)[-1] if value else None


def different(action: str, resource: str, what: str, then: str = "", details: Optional[dict] = None) -> ActionResult:
    """It is there but not as planned. `then` is what the user can do."""
    text = f"{DIFFERENT}: {what}. Nothing was changed."
    then = then or "Use another name, or ask for it as it is now."
    return ActionResult(action, Status.FAILED, resource, f"{text[:500 - len(then) - 1]} {then}", details or {})


def compare(
    action: str,
    resource: str,
    checks: Iterable[Check],
    message: str = "It already exists.",
    then: str = "",
    details: Optional[dict] = None,
) -> ActionResult:
    """EXISTS_OWNED when everything we can see matches the plan, otherwise FAILED with the difference."""
    checks = list(checks)
    wrong = [f"{name} is {_say(now)}, the plan says {_say(plan)}" for name, now, plan in checks if now is not None and now != plan]
    if wrong:
        return different(action, resource, "; ".join(wrong), then, details)
    unseen = [name for name, now, _plan in checks if now is None]
    if unseen:
        message = f"{message} I could not check: {', '.join(unseen)}."
    return ActionResult(action, Status.EXISTS_OWNED, resource, message[:500], details or {})


def _say(value: Any) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (list, tuple, set, frozenset)):
        return ", ".join(sorted(map(str, value))) or "nothing"
    return str(value) or "nothing"
