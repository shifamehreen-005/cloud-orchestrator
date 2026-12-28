"""Structured guard result. Read-only: PASS, WARN, or BLOCK."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


PASS = "PASS"
WARN = "WARN"
BLOCK = "BLOCK"


@dataclass
class GuardReport:
    status: str
    reasons: list[str] = field(default_factory=list)
    apis_to_enable: list[str] = field(default_factory=list)
    paid_steps: list[dict[str, Any]] = field(default_factory=list)
    quota: list[dict[str, Any]] = field(default_factory=list)
    budget: dict[str, Any] = field(default_factory=dict)
    project: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def worst_status(*statuses: str) -> str:
    order = {PASS: 0, WARN: 1, BLOCK: 2}
    current = PASS
    for status in statuses:
        if order.get(status, 0) > order[current]:
            current = status
    return current
