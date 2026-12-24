from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Status(str, Enum):
    CREATED = "created"
    EXISTS_OWNED = "exists_owned"
    UPDATED = "updated"
    DELETED = "deleted"
    OK = "ok"
    FAILED = "failed"
    NOT_SUPPORTED = "not_supported"
    NEEDS_APPROVAL = "needs_approval"


FAIL_STATUSES = {Status.FAILED, Status.NOT_SUPPORTED, Status.NEEDS_APPROVAL}

SECRET_KEYS = {"value", "password", "secret", "secret_value", "api_key", "token", "root_password"}

REDACTED = "***"


@dataclass
class ActionResult:
    action: str
    status: Status
    resource: str = ""
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status not in FAIL_STATUSES


def redact(obj: Any, secrets: tuple[str, ...] = ()) -> Any:
    """Return a copy with secret-looking keys and any known secret strings replaced by ***."""
    if isinstance(obj, dict):
        return {
            k: (REDACTED if str(k).lower() in SECRET_KEYS else redact(v, secrets))
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return type(obj)(redact(v, secrets) for v in obj)
    if isinstance(obj, str):
        for s in secrets:
            if s:
                obj = obj.replace(s, REDACTED)
        return obj
    if hasattr(obj, "get_secret_value"):
        return REDACTED
    return obj
