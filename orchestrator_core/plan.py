from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field


class PlanStep(BaseModel):
    id: str
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)


class Plan(BaseModel):
    project: str
    region: str = ""
    name_prefix: str = ""
    create_resources: bool = False
    steps: list[PlanStep] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    approved: list[str] = Field(default_factory=list)

    def plan_hash(self) -> str:
        core = {
            "project": self.project,
            "region": self.region,
            "steps": [s.model_dump() for s in self.steps],
        }
        blob = json.dumps(core, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]


def step_fingerprint(step: PlanStep) -> str:
    blob = json.dumps({"a": step.action, "p": step.params}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]
