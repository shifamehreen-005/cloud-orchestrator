"""What the user asked for that the plan does not have. It is named on the plan, never dropped in silence."""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from orchestrator_core.plan import PlanStep

from .menu import service_of

_MOST = 3
# (the words for it, the services that give it, the action that makes it). Names of products come first.
_PIECES: tuple[tuple[str, frozenset[str], str], ...] = tuple((words, frozenset(services.split()), action) for words, services, action in (
    (r"cloud sql|postgres(?:ql)?|mysql", "cloud_sql", "cloud_sql.create_instance"),
    (r"big ?query", "bigquery", "bigquery.create_dataset"),
    (r"databases?|firestore", "firestore cloud_sql bigquery", "firestore.create_db"),
    (r"buckets?", "storage", "storage.create_bucket"),
    (r"pub[/ ]?sub|topics?|queues?", "pubsub", "pubsub.create_topic"),
    (r"secrets?", "secret_manager", "secret_manager.create_secret"),
    (r"dashboards?|status pages?", "monitoring", "monitoring.create_dashboard"),
    (r"alerts?", "monitoring pubsub", "monitoring.create_alert"),
    (r"virtual machines?|vms?", "compute", "compute.create_vm"),
    (r"service accounts?", "iam", "iam.create_sa"),
    (r"cloud run", "cloud_run", "cloud_run.deploy_service"),
    (r"kubernetes|gke", "gke", "gke.create_autopilot_cluster"),
    (r"firewall rules?", "vpc", "vpc.create_firewall_rule"),
))
_DATABASES = {"cloud_sql.create_instance", "bigquery.create_dataset"}
# "a bucket", "and small buckets" ask for one. "my bucket" and "the bucket" are of something that is there.
_ASKED = r"(?:^|[,;.:\n]\s*|\b(?:an?|another|one|two|three|some|new|add|create|make|want|need|and|plus|with|also|\d+)\s+)(?:(?!(?:my|the|this|that|our|your|no|not|old|existing)\b)[\w-]+\s+){0,2}?"
_NOT_WANTED = re.compile(r"\b(?:no|not|without|don'?t|never|remove|delete|drop|skip|instead of|rather than|except|already have)\b[^.,;\n]*$", re.I)
_PLAIN = re.compile(r"[A-Za-z0-9][\w '/-]{2,59}")


def _wants(words: str, text: str) -> bool:
    """The last time it is mentioned counts."""
    found = list(re.finditer(rf"{_ASKED}(?P<piece>{words})\b", text, re.I))
    return bool(found) and not _NOT_WANTED.search(text[: found[-1].start("piece")])


def _has(steps: Iterable[PlanStep], words: str, services: frozenset[str]) -> bool:
    return any(
        service_of(step.action) in services or re.search(rf"\b(?:{words})\b", json.dumps(step.params, default=str).replace("_", " "), re.I)
        for step in steps
    )


def names_sql(text: str) -> bool:
    """True when the user asks for a SQL engine by name."""
    return _wants(r"(?:cloud )?sql|postgres(?:ql)?|mysql", text)


def forgotten(text: str, steps: list[PlanStep]) -> list[str]:
    """The actions for pieces the user's words ask for and no step gives."""
    missing: list[str] = []
    for words, services, action in _PIECES:
        if action == "firestore.create_db" and _DATABASES & set(missing):
            continue  # "a cloud sql database" is one piece.
        if _wants(words, text) and not _has(steps, words, services):
            missing.append(action)
    return missing[:_MOST]


def models_list(said: Any, text: str, steps: list[PlanStep]) -> list[str]:
    """What the model says it left out. Only in words the user typed, and never a piece that is in the plan."""
    typed = set(re.findall(r"\w+", (text or "").lower()))
    kept: list[str] = []
    for item in said if isinstance(said, list) else []:
        if not isinstance(item, str) or not _PLAIN.fullmatch(item.strip()):
            continue
        item = item.strip()
        words = [word for word in re.findall(r"\w+", item.lower()) if len(word) > 3]
        known = any(re.search(rf"\b(?:{piece})\b", item, re.I) for piece, _services, _action in _PIECES)
        if words and set(words) <= typed and not known and item not in kept:
            kept.append(item)
    return kept[:_MOST]
