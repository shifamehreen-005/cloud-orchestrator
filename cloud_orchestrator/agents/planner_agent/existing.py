"""Steps on something that is already there: which name the user meant, and is it really there?

The prefix is for new pieces only. A thing the user named keeps the exact name they typed, because
another name is another thing. Google Cloud is only read here.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Iterable, Optional

from orchestrator_core import google_errors, naming, runner
from orchestrator_core.messages import console_url
from orchestrator_core.plain_words import type_name
from orchestrator_core.plan import Plan, PlanStep

from .menu import service_of

# The param that names the new piece. Every other name in a step is of something that must be there.
_NEW = {
    "artifacts.create_repo": "repository", "bigquery.create_dataset": "dataset", "bigquery.create_table": "table",
    "cloud_deploy.promote_release": "release", "cloud_run.deploy_service": "service", "cloud_sql.create_database": "database",
    "cloud_sql.create_instance": "instance", "compute.create_vm": "instance", "compute.snapshot_disk": "snapshot",
    "dataflow.launch_flex_template": "job_name", "firestore.create_db": "database", "gke.create_autopilot_cluster": "cluster",
    "gke.helm_install": "release", "iam.create_sa": "account_id", "logging.create_sink": "sink",
    "pubsub.create_subscription": "subscription", "pubsub.create_topic": "topic", "secret_manager.create_secret": "secret_id",
    "storage.create_bucket": "bucket", "vertex.batch_predict": "job_name", "vertex.train_custom": "job_name",
    "vpc.create_firewall_rule": "name", "vpc.create_network": "network", "vpc.create_serverless_connector": "connector",
    "vpc.create_subnet": "subnet",
}
# kind: (an action with the right plain name, the words people use for it)
_KINDS = {
    "bucket": ("storage.create_bucket", "buckets?|cubos?|dep[óo]sitos?"),
    "topic": ("pubsub.create_topic", "topics?|temas?|queues?|colas?"),
    "subscription": ("pubsub.create_subscription", "subscriptions?|suscripci[óo]n"),
    "secret": ("secret_manager.create_secret", "secrets?|secretos?"),
    "account": ("iam.create_sa", "accounts?|cuentas?"),
    "vm": ("compute.create_vm", "vms?|machines?|computers?|servers?|instances?|m[áa]quinas?|computadora|servidor"),
    "sql": ("cloud_sql.create_instance", "servers?|databases?|instances?|sql|servidor|base(?: de datos)?"),
    "web": ("cloud_run.deploy_service", "services?|sites?|websites?|apps?|servicio|sitio"),
    "database": ("firestore.create_db", "databases?|db|base(?: de datos)?"),
    "network": ("vpc.create_network", "networks?|red"),
    "firewall": ("vpc.create_firewall_rule", "rules?|regla"),
    "sink": ("logging.create_sink", "exports?|sinks?"),
}
_KIND_OF_PARAM = {
    "bucket": "bucket", "topic": "topic", "subscription": "subscription", "secret_id": "secret", "account_id": "account",
    "cloud_run_service": "web", "firestore_database": "database", "network": "network", "sink": "sink",
}
_KIND_IN = {
    ("compute", "instance"): "vm", ("cloud_sql", "instance"): "sql", ("cloud_run", "service"): "web",
    ("firestore", "database"): "database", ("vpc", "name"): "firewall",
}
_WORD = re.compile(r"[A-Za-z0-9](?:[\w.-]*[A-Za-z0-9])?")
_SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_MOST = 5  # Each look takes a moment, and one that is missing is enough to stop.


@dataclass(frozen=True)
class Used:
    """A name in a step that is of something already there."""

    step: PlanStep
    key: str
    kind: str

    @property
    def name(self) -> str:
        return str(self.step.params[self.key])


def _kind(step: PlanStep, key: str) -> str:
    if step.action == "iam.grant_resource_role":
        return str(step.params.get("resource_type") or "")
    return _KIND_IN.get((service_of(step.action), key)) or _KIND_OF_PARAM.get(key, "")


def _names(step: PlanStep, *, new: bool) -> list[str]:
    return [
        key for key, value in (step.params or {}).items()
        if isinstance(value, str) and value and naming.is_name_param(step.action, key) and (_NEW.get(step.action) == key) == new
    ]


def _made_here(plan: Plan) -> set[tuple[str, str]]:
    return {(_kind(s, key), naming.apply_prefix(s.params[key], key, naming.env_prefix(), s.action)) for s in plan.steps for key in _names(s, new=True)}


def used(plan: Plan) -> list[Used]:
    """Every name in the plan of something the plan does not make itself."""
    made = _made_here(plan)
    return [
        Used(step, key, _kind(step, key)) for step in plan.steps for key in _names(step, new=False)
        if step.params[key] not in naming.LITERAL_VALUES
        and (_kind(step, key), naming.apply_prefix(step.params[key], key, naming.env_prefix(), step.action)) not in made
    ]


def _same(a: str, b: str) -> bool:
    return a.lower().replace("_", "-") == b.lower().replace("_", "-")


def _is_a_name(word: str, kind: str, text: str) -> bool:
    """club-files and orders2 are names. "Photos" is one in "the bucket photos", not in "my photos bucket"."""
    if re.search(r"[-_.\d]", word):
        return True
    kinds = _KINDS.get(kind, ("", "thing"))[1]
    return bool(re.search(rf"\b(?:{kinds}|called|named|llamad[oa]|nombre)\s+[\"'`]?{re.escape(word)}\b", text, re.I))


def exact_name(value: str, kind: str, project: str, messages: Iterable[str], built: Iterable[str]) -> str:
    """The name the user typed for this, or the piece from this chat they mean by it. "" when they typed neither."""
    prefix = naming.env_prefix().rstrip("-")
    text = "\n".join(messages)
    typed = list(dict.fromkeys(_WORD.findall(text)))
    short = [value]
    for start in (f"{prefix}-{project}-" if prefix else "", f"{project}-", f"{prefix}-" if prefix else ""):
        if start and _same(value[: len(start)], start) and value[len(start):]:
            short.append(value[len(start):])
    if project and f"-{project}-" in value:  # The model likes to add the project id.
        short.append(value.rpartition(f"-{project}-")[2])
    for name in built:
        if any(_same(name, s) or _same(name[-len(s) - 1:], f"-{s}") for s in short if _is_a_name(s, kind, text) or s == value):
            return name
    # The full name, typed after the short one, is the one that counts.
    full = [t for t in typed if prefix and _same(t[: len(prefix) + 1], f"{prefix}-") and any(_same(t[-len(s) - 1:], f"-{s}") for s in short)]
    for candidate in [*full, *short]:
        for word in reversed(typed):
            if _same(word, candidate) and _is_a_name(word, kind, text):
                return word
    return ""


def keep_typed_names(plan: Plan, messages: list[str], built: Iterable[str]) -> frozenset[tuple[str, str]]:
    """Put the user's own names back. Returns the (param, name) pairs that must not get a prefix."""
    built, kept = list(built), set()
    for item in used(plan):
        name = exact_name(item.name, item.kind, plan.project, messages, built)
        if name:
            item.step.params[item.key] = name
            kept.add((item.key, name))
    return frozenset(kept)


def out_of_reach(plan: Plan) -> Optional[Used]:
    """A thing whose name does not start with NAME_PREFIX. The guard and the worker refuse to touch it."""
    prefix = naming.env_prefix()
    return next((u for u in used(plan) if prefix and not naming.has_prefix(u.name, u.key, prefix, u.step.action)), None)


def look(kind: str, name: str, project: str) -> Optional[bool]:
    """True when it is there, False when Google clearly says it is not, None when nobody can say."""
    if not _SAFE.fullmatch(name):
        return None
    flags = [f"--project={project}", "--quiet", "--format=json"]
    listed = {
        # A machine or a service can be in any place, so a look in one place is not enough.
        "vm": ["compute", "instances", "list", f"--filter=name={name}"],
        "web": ["run", "services", "list", f"--filter=metadata.name={name}"],
    }.get(kind)
    one = {
        "bucket": ["storage", "buckets", "describe", f"gs://{name}"],
        "topic": ["pubsub", "topics", "describe", name],
        "subscription": ["pubsub", "subscriptions", "describe", name],
        "secret": ["secrets", "describe", name],
        "account": ["iam", "service-accounts", "describe", f"{name}@{project}.iam.gserviceaccount.com"],
        "sql": ["sql", "instances", "describe", name],
        "database": ["firestore", "databases", "describe", f"--database={name}"],
        "network": ["compute", "networks", "describe", name],
        "firewall": ["compute", "firewall-rules", "describe", name],
        "sink": ["logging", "sinks", "describe", name],
    }.get(kind)
    if not (listed or one):
        return None
    try:
        said = runner.run_gcloud([*(listed or one or []), *flags], timeout=60)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if listed and said.ok:
        try:
            rows = json.loads(said.stdout or "null")
        except ValueError:
            return None
        return bool(rows) if isinstance(rows, list) else None
    if said.ok:
        return True
    return False if google_errors.not_found(said) else None


def _may_ask(project: str) -> bool:
    allowed = [p.strip() for p in os.environ.get("ALLOWED_PROJECTS", "").split(",") if p.strip()]
    return bool(re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project)) and (not allowed or project in allowed)


def missing(plan: Plan, built: Iterable[str]) -> tuple[Optional[Used], list[str]]:
    """The first thing in the plan that is not there, and the names nobody could check."""
    built, unsure, seen = set(built), [], set()
    if not _may_ask(plan.project):
        return None, []
    for item in used(plan):
        if item.kind not in _KINDS or item.name in built or (item.kind, item.name) in seen or len(seen) >= _MOST:
            continue
        seen.add((item.kind, item.name))
        there = look(item.kind, item.name, plan.project)
        if there is False:
            return item, unsure
        if there is None:
            unsure.append(item.name)
    return None, unsure


# --- Words ---------------------------------------------------------------------


def _t(language: str, english: str, spanish: str) -> str:
    return spanish if language == "es" else english


def _link(item: Used, project: str, *, page: bool) -> str:
    """The thing's own page, or the list it would be on."""
    action = _KINDS.get(item.kind, (item.step.action,))[0]
    return console_url(action, item.name if page else "", project, {"zone": item.step.params.get("zone") or ""})


def not_there(item: Used, project: str, language: str) -> str:
    name, what = item.name, type_name(_KINDS[item.kind][0], language).lower()
    link = _link(item, project, page=False)
    article = "an" if what[0] in "aeiou" else "a"
    return _t(
        language,
        f"I can't find {article} {what} called `{name}` in `{project}`, so there is nothing to change. "
        f"[See the names in Google Cloud]({link}). What is its exact name?",
        f"No encuentro `{name}` ({what}) en `{project}`, así que no hay nada que cambiar. "
        f"[Mira los nombres en Google Cloud]({link}). ¿Cuál es su nombre exacto?",
    )


def not_ours(item: Used, project: str, language: str) -> str:
    prefix, name = naming.env_prefix(), item.name
    link = _link(item, project, page=True)
    member = str(item.step.params.get("member") or "").partition(":")[2]
    if member and item.kind == "bucket":
        how = _t(
            language,
            f"open [`{name}`]({link}), choose Permissions, then Grant access. Type {member}, pick the role Storage Object Viewer, and save.",
            f"abre [`{name}`]({link}), elige Permisos y luego Otorgar acceso. Escribe {member}, elige el rol Visualizador de objetos de Storage y guarda.",
        )
    else:
        how = _t(language, f"open [`{name}`]({link}) in Google Cloud.", f"abre [`{name}`]({link}) en Google Cloud.")
    return _t(
        language,
        f"I only change things whose names start with `{prefix}`, so I can't change `{name}`. You can do it yourself: {how}",
        f"Solo cambio cosas cuyo nombre empieza con `{prefix}`, así que no puedo cambiar `{name}`. Puedes hacerlo tú: {how}",
    )


def not_checked(names: Iterable[str], language: str) -> list[str]:
    return [_t(language, f"I couldn't check that `{name}` is there.", f"No pude comprobar que `{name}` existe.") for name in names]
