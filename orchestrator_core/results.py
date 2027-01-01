from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from orchestrator_core.secrecy import HIDDEN as REDACTED, clean as redact  # noqa: F401 - used by every service


class Status(str, Enum):
    CREATED = "created"
    EXISTS_OWNED = "exists_owned"
    UPDATED = "updated"
    DELETED = "deleted"
    OK = "ok"
    FAILED = "failed"
    NOT_SUPPORTED = "not_supported"
    NEEDS_APPROVAL = "needs_approval"


def refused(error: BaseException) -> bool:
    """True when Google's answer was a clear no (4xx), so nothing was made."""
    code = getattr(error, "code", None) or getattr(error, "status_code", None)
    return isinstance(code, int) and 400 <= code < 500 and code != 408  # 408 is a timeout.


FAIL_STATUSES = {Status.FAILED, Status.NOT_SUPPORTED, Status.NEEDS_APPROVAL}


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
