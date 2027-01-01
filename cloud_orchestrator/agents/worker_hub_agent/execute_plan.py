"""Execute a Plan against the plugin registry.

The worker is the only component that mutates Google Cloud. It parses and
validates the Plan, honors approval and dry-run, enables APIs once for real
creates, runs steps in dependency order, redacts secrets, and reports honest
per-status counts.

Nothing is kept between runs. Every run calls the handlers, and they look at
what exists now. A second click on the same yes is stopped in consent.py.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Optional

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from pydantic import ValidationError

from orchestrator_core import built, google_code, ledger, naming, plan_facts, runner, secrecy, secret_box, validate
from orchestrator_core.events import emit, still
from orchestrator_core.messages import already_gone, resource_from_step
from orchestrator_core.plain_words import type_name
from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.registry import Action, RunContext, discover, get, secret_fields
from orchestrator_core.results import ActionResult, Status, redact
from orchestrator_core.services import cloud_storage

logger = logging.getLogger("worker_hub.execute_plan")

_API_NAME = re.compile(r"^[a-z][a-z0-9.-]{0,62}\.googleapis\.com$")
_TRUTHY = {"1", "true", "yes", "on"}
_READ_VERBS = {"list", "get", "pull", "access", "describe", "read", "get_url", "get_external_ip", "list_sinks", "list_subnets"}


@dataclass
class ExecutionSummary:
    plan_hash: str
    success: bool
    executed: bool
    dry_run: bool
    counts: dict[str, int]
    results: list[dict[str, Any]]
    note: str = ""
    error: str = ""
    apis_enabled: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUTHY


def _result_dict(result: ActionResult, secrets: tuple[str, ...]) -> dict[str, Any]:
    payload = {
        "action": result.action,
        "status": result.status.value if isinstance(result.status, Status) else str(result.status),
        "resource": result.resource,
        "message": result.message,
        "details": result.details,
        "ok": result.ok,
    }
    return redact(payload, secrets)


def _counts(results: list[ActionResult]) -> dict[str, int]:
    counts = {status.value: 0 for status in Status}
    tally = Counter(
        (r.status.value if isinstance(r.status, Status) else str(r.status)) for r in results
    )
    for key, value in tally.items():
        counts[key] = value
    return counts


def _failed_summary(
    *,
    plan_hash: str = "",
    error: str,
    secrets: tuple[str, ...] = (),
    dry_run: bool = False,
) -> dict[str, Any]:
    message = redact(error, secrets)
    logger.error("execute_plan failed: %s", message)
    summary = ExecutionSummary(
        plan_hash=plan_hash,
        success=False,
        executed=False,
        dry_run=dry_run,
        counts=_counts([]),
        results=[],
        error=message,
        note=message,
    )
    return redact(summary.as_dict(), secrets)


def parse_plan(plan: Any) -> Plan:
    if isinstance(plan, Plan):
        return plan
    if isinstance(plan, str):
        text = plan.strip()
        if not text:
            raise ValueError("empty plan")
        plan = json.loads(text)
    if isinstance(plan, Mapping):
        return Plan.model_validate(plan)
    raise ValueError(f"plan must be a Plan, dict, or JSON string, got {type(plan).__name__}")


def _validate_project_and_region(plan: Plan) -> None:
    validate.check("project", plan.project)
    allowed = google_code.allowed_projects()
    if allowed:
        allowed_set = {item.strip() for item in allowed.split(",") if item.strip()}
        if plan.project not in allowed_set:
            raise validate.ValidationError(
                f"project {plan.project!r} is not in ALLOWED_PROJECTS"
            )
    if plan.region:
        validate.check("location", plan.region)
    required_prefix = os.environ.get("NAME_PREFIX", "").strip()
    if required_prefix and plan.name_prefix and not plan.name_prefix.startswith(required_prefix):
        raise validate.ValidationError(
            f"name_prefix {plan.name_prefix!r} does not start with NAME_PREFIX {required_prefix!r}"
        )
    if required_prefix and not plan.name_prefix:
        raise validate.ValidationError(
            f"name_prefix is required when NAME_PREFIX={required_prefix!r} is set"
        )
    # Last line of defense: never act on a resource outside the prefix.
    for step in plan.steps:
        for key, value in step.params.items():
            if not naming.is_name_param(step.action, str(key)) or not value:
                continue
            if not naming.has_prefix(value, str(key), required_prefix, step.action):
                raise validate.ValidationError(
                    f"step {step.id} {key}={value!r} does not start with NAME_PREFIX {required_prefix!r}"
                )


def topo_sort(steps: list[PlanStep]) -> list[PlanStep]:
    """Return steps in depends_on order. Raises ValueError on bad graphs."""
    by_id: dict[str, PlanStep] = {}
    for step in steps:
        if step.id in by_id:
            raise ValueError(f"duplicate step id: {step.id}")
        by_id[step.id] = step

    incoming: dict[str, int] = {step.id: 0 for step in steps}
    outgoing: dict[str, list[str]] = defaultdict(list)
    for step in steps:
        for dep in step.depends_on:
            if dep not in by_id:
                raise ValueError(f"step {step.id!r} depends on unknown step {dep!r}")
            if dep == step.id:
                raise ValueError(f"cycle: step {step.id!r} depends on itself")
            outgoing[dep].append(step.id)
            incoming[step.id] += 1

    # Stable: among ready steps, keep original plan order.
    ready = deque(step.id for step in steps if incoming[step.id] == 0)
    ordered: list[PlanStep] = []
    while ready:
        current = ready.popleft()
        ordered.append(by_id[current])
        for nxt in outgoing[current]:
            incoming[nxt] -= 1
            if incoming[nxt] == 0:
                ready.append(nxt)

    if len(ordered) != len(steps):
        raise ValueError("cycle in depends_on")
    return ordered


# What a step makes: action -> (kind, the params that name it).
_MAKES: dict[str, tuple[str, tuple[str, ...]]] = {
    "artifacts.create_repo": ("repository", ("repository",)),
    "artifacts.build_image": ("image", ("repository", "image")),
    "bigquery.create_dataset": ("dataset", ("dataset",)),
    "bigquery.create_table": ("table", ("dataset", "table")),
    "cloud_run.deploy_service": ("service", ("service",)),
    "cloud_sql.create_instance": ("sql server", ("instance",)),
    "cloud_sql.create_database": ("sql database", ("instance", "database")),
    "compute.create_vm": ("vm", ("instance",)),
    "firestore.create_db": ("firestore", ("database",)),
    "gke.create_autopilot_cluster": ("gke cluster", ("cluster",)),
    "iam.create_sa": ("account", ("account_id",)),
    "pubsub.create_subscription": ("subscription", ("subscription",)),
    "pubsub.create_topic": ("topic", ("topic",)),
    "secret_manager.create_secret": ("secret", ("secret_id",)),
    "storage.create_bucket": ("bucket", ("bucket",)),
    "storage.upload_blob": ("file", ("bucket", "destination")),
    "vertex.deploy_endpoint": ("endpoint", ("endpoint",)),
    "vpc.create_network": ("network", ("network",)),
}
# A param that names a piece, for any service, and for one service only.
_NAMES = {
    "bucket": "bucket", "deps_bucket": "bucket", "topic": "topic", "subscription": "subscription", "dataset": "dataset",
    "secret_id": "secret", "account_id": "account", "repository": "repository", "firestore_database": "firestore",
    "cloud_run_service": "service",
}
_NAMES_IN = {
    ("cloud_run", "service"): "service", ("cloud_sql", "instance"): "sql server", ("compute", "instance"): "vm",
    ("firestore", "database"): "firestore", ("gke", "cluster"): "gke cluster", ("vertex", "endpoint"): "endpoint",
    ("vpc", "network"): "network",
}
_SINK_KINDS = {"storage": "bucket", "bigquery": "dataset", "pubsub": "topic"}
# Pieces named inside a longer text: a file address, an image address, a topic path, an account address.
_INSIDE = (
    ("bucket", re.compile(r"\bgs://([a-z0-9][a-z0-9._-]+)")),
    ("file", re.compile(r"\bgs://([a-z0-9][a-z0-9._-]+/[^\s,]+)")),
    ("repository", re.compile(r"-docker\.pkg\.dev/[^/\s]+/([^/\s]+)/")),
    ("image", re.compile(r"-docker\.pkg\.dev/[^/\s]+/([^/\s]+/[^\s:@]+)")),
    ("topic", re.compile(r"/topics/([\w.~+%-]+)")),
    ("subscription", re.compile(r"/subscriptions/([\w.~+%-]+)")),
    ("account", re.compile(r"\b([a-z][a-z0-9-]+)@[a-z0-9.:-]+\.iam\.gserviceaccount\.com")),
    ("dataset", re.compile(r"^[a-z][a-z0-9-]+[:.](\w+)\.\w+$")),
    ("table", re.compile(r"^[a-z][a-z0-9-]+[:.](\w+\.\w+)$")),
)


def _made_by(step: PlanStep) -> Optional[tuple[str, str]]:
    kind, keys = _MAKES.get(step.action, ("", ()))
    params = dict(step.params)
    if kind == "file" and not params.get("destination"):
        params["destination"] = os.path.basename(str(params.get("source") or ""))
    parts = [str(params.get(key) or "") for key in keys]
    return (kind, _piece(kind, parts)) if kind and all(parts) else None


def _piece(kind: str, parts: list[str]) -> str:
    return ("." if kind == "table" else "/").join(parts)


def _texts(value: Any) -> list[str]:
    if isinstance(value, Mapping):
        return [text for item in value.values() for text in _texts(item)]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _texts(item)]
    return [value] if isinstance(value, str) else []


def _named_by(step: PlanStep) -> set[tuple[str, str]]:
    """Every piece this step's params name, as (kind, name). ("", name) is an app setting, of any kind."""
    service, params = step.action.split(".")[0], step.params
    found: set[tuple[str, str]] = set()
    for key, value in params.items():
        kind = _NAMES_IN.get((service, key)) or _NAMES.get(key)
        if kind and isinstance(value, str):
            found.add((kind, value))
        for text in _texts(value):
            found.update((inside, name) for inside, pattern in _INSIDE for name in pattern.findall(text))
    if step.action == "iam.grant_resource_role":
        found.add((str(params.get("resource_type")), str(params.get("resource"))))
    if step.action == "logging.create_sink" and params.get("dest_type") in _SINK_KINDS:
        found.add((_SINK_KINDS[params["dest_type"]], str(params.get("dest_id"))))
    if service == "cloud_sql" and params.get("database"):
        found.add(("sql database", _piece("sql database", [str(params.get("instance")), str(params["database"])])))
    if service == "bigquery" and params.get("table"):
        found.add(("table", _piece("table", [str(params.get("dataset")), str(params["table"])])))
    found.update(("", text) for text in _texts(params.get("env")))
    return found


def with_real_dependencies(steps: list[PlanStep]) -> list[PlanStep]:
    """Copies whose depends_on also has the steps that make what they use. The model often leaves them out.

    A step that deletes something is never moved behind a later step that makes it again.
    """
    waits = {step.id: list(step.depends_on) for step in steps}

    def reaches(start: str, goal: str) -> bool:
        seen, todo = set(), [start]
        while todo:
            here = todo.pop()
            if here == goal:
                return True
            if here not in seen:
                seen.add(here)
                todo.extend(waits.get(here, ()))
        return False

    makers = [(index, step, _made_by(step)) for index, step in enumerate(steps)]
    for index, step in enumerate(steps):
        named, action = _named_by(step), get(step.action)
        for made_at, maker, piece in makers:
            if piece is None or maker.id == step.id or piece == _made_by(step) or maker.id in waits[step.id]:
                continue
            if piece not in named and ("", piece[1]) not in named:
                continue
            if made_at > index and action is not None and action.destructive:
                continue
            if not reaches(maker.id, step.id):
                waits[step.id].append(maker.id)
    return [step.model_copy(update={"depends_on": waits[step.id]}) for step in steps]


def _merge_context(
    plan: Plan,
    ctx: Optional[RunContext],
    approved: Optional[list[str] | set[str] | frozenset],
    dry_run: Optional[bool],
) -> RunContext:
    approved_set = set(plan.approved)
    if ctx is not None:
        approved_set.update(ctx.approved)
        if ctx.project and ctx.project != plan.project:
            raise ValueError(
                f"context project {ctx.project!r} does not match plan project {plan.project!r}"
            )
    if approved:
        approved_set.update(approved)

    region = plan.region or (ctx.region if ctx is not None else "") or "us-central1"
    name_prefix = plan.name_prefix or (ctx.name_prefix if ctx is not None else "")
    env_dry = _env_truthy("DRY_RUN")
    flag_dry = bool(dry_run) if dry_run is not None else False
    ctx_dry = bool(ctx.dry_run) if ctx is not None else False
    # Plan.create_resources is per-turn intent: false means plan-only.
    is_dry = (not plan.create_resources) or flag_dry or ctx_dry or env_dry
    return RunContext(
        project=plan.project,
        region=region,
        name_prefix=name_prefix,
        approved=frozenset(approved_set),
        dry_run=is_dry,
    )


def _approved_for(step: PlanStep, ctx: RunContext) -> bool:
    return step.id in ctx.approved or step.action in ctx.approved


def _safe_apis(apis: tuple) -> list[str]:
    cleaned: list[str] = []
    for api in apis:
        name = str(api)
        if not _API_NAME.fullmatch(name):
            raise ValueError(f"refusing to enable unsafe API name: {name!r}")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def enable_apis(apis: list[str], project: str) -> ActionResult:
    """Enable the given APIs once. Command flags verified with gcloud --help."""
    validate.check("project", project)
    if not apis:
        return ActionResult("worker.enable_apis", Status.OK, message="no APIs to enable")
    args = ["services", "enable", *apis, f"--project={project}", "--quiet"]
    result = runner.run_gcloud(args)
    if result.ok:
        return ActionResult(
            "worker.enable_apis",
            Status.OK,
            resource=project,
            message="enabled: " + ", ".join(apis),
            details={"apis": list(apis)},
        )
    stderr = (result.stderr or result.stdout or "gcloud services enable failed").strip()[:500]
    return ActionResult("worker.enable_apis", Status.FAILED, project, stderr)


def missing_apis(apis: list[str], project: str) -> list[str]:
    """APIs that are not enabled yet. If the list cannot be read, return them all."""
    listed = runner.run_gcloud(
        ["services", "list", "--enabled", f"--project={project}", "--quiet", "--format=value(config.name)"]
    )
    if not listed.ok:
        return list(apis)
    enabled = set(listed.stdout.split())
    return [api for api in apis if api not in enabled]


NOT_TYPED = "The password box was empty, so this was not run."
NO_BOX = "Open the local page to type the password. This was not run."


def _parse_params(action: Action, step: PlanStep, typed: Optional[secret_box.Typed]) -> tuple[Any, str]:
    """The step's parameters, and why it can't run, or "". A secret comes from its box and nowhere else."""
    fields = secret_fields(action.name)
    values = (typed or {}).get(step.id) or {}
    if any(not values.get(field) for field in fields):
        return None, NO_BOX if typed is None else NOT_TYPED
    params = {key: value for key, value in step.params.items() if key not in fields}
    return action.params.model_validate({**params, **{field: values[field] for field in fields}}), ""


def _tell_start(step: PlanStep, secrets: tuple[str, ...]) -> None:
    name = resource_from_step(step.model_dump())
    words = [step.id, step.action, "" if name == step.action else name]
    emit("step_start", "worker", str(redact(" ".join(w for w in words if w), secrets)), step_id=step.id, action=step.action)


def _tell_end(step: PlanStep, result: ActionResult, secrets: tuple[str, ...], started: float | None = None) -> None:
    """Said as soon as this piece is finished, so the page can show it land."""
    resource = str(redact(result.resource, secrets))
    data: dict[str, Any] = {"resource": resource}
    if became := built.outcome({"action": step.action, "status": result.status.value, "message": result.message, "details": result.details}):
        data["outcome"] = became  # So the page never calls a delete, or a job that is still going, ready.
    if not result.ok:
        data["why"] = str(redact(result.message, secrets))
    if result.details.get("dry_run"):
        data["practice"] = True
    if started is not None:
        data["duration_s"] = time.time() - started
    emit(
        "step_end",
        "gcloud",
        f"{result.status.value} {resource}".strip(),
        step_id=step.id,
        action=step.action,
        status=result.status.value,
        data=data,
    )


def _somebody_elses_bucket(action: Action, params: Any, ctx: RunContext) -> Optional[ActionResult]:
    """Bucket names are shared by everybody, so online a bucket must be in the chosen project before it is changed."""
    if not google_code.visitors_own() or action.name == "storage.create_bucket":
        return None
    by_type = getattr(params, "resource", "") if getattr(params, "resource_type", "") == "bucket" else ""
    bucket = getattr(params, "bucket", "") if action.name.startswith("storage.") else by_type
    if not bucket or cloud_storage.is_in_project(bucket, ctx):
        return None
    return ActionResult(action.name, Status.FAILED, bucket, "This bucket is not in your project, or I can't see it. Nothing was changed.")


def _not_started(step: PlanStep) -> Optional[ActionResult]:
    """The code ran out or the visitor left, so no new step starts."""
    if not google_code.why_stop():
        google_code.try_out()
    if not (why := google_code.why_stop()):
        return None
    return ActionResult(step.action, Status.FAILED, resource_from_step(step.model_dump()), google_code.NOT_STARTED[why], {"not_started": True})


def _run_handler(action: Action, params: Any, ctx: RunContext, secrets: tuple[str, ...]) -> ActionResult:
    try:
        outcome = _somebody_elses_bucket(action, params, ctx) or action.handler(params, ctx)
    except Exception as exc:  # noqa: BLE001 - worker must never crash
        message = redact(f"{type(exc).__name__}: {exc}", secrets)
        logger.error("handler %s raised: %s", action.name, message)  # A traceback could hold a secret.
        return ActionResult(action.name, Status.FAILED, message=str(message)[:500])
    if not isinstance(outcome, ActionResult):
        return ActionResult(
            action.name,
            Status.FAILED,
            message=f"handler returned {type(outcome).__name__}, expected ActionResult",
        )
    # Redact message/details before they leave the worker.
    redacted = redact(
        {
            "action": outcome.action or action.name,
            "status": outcome.status,
            "resource": outcome.resource,
            "message": outcome.message,
            "details": outcome.details,
        },
        secrets,
    )
    status = outcome.status if isinstance(outcome.status, Status) else Status.FAILED
    if status == Status.DELETED and already_gone({"action": action.name, "message": outcome.message}):
        status = Status.OK  # Nothing was deleted in this run.
    return ActionResult(
        action=str(redacted.get("action") or action.name),
        status=status,
        resource=str(redacted.get("resource") or ""),
        message=str(redacted.get("message") or ""),
        details=redacted.get("details") if isinstance(redacted.get("details"), dict) else {},
    )


def execute_plan(
    plan: Any,
    ctx: Optional[RunContext] = None,
    *,
    approved: Optional[list[str]] = None,
    dry_run: Optional[bool] = None,
    typed: Optional[secret_box.Typed] = None,
) -> dict[str, Any]:
    """Parse, validate, and optionally execute a Plan.

    `typed` holds the passwords from the boxes on the plan. None means this chat has no box.
    Returns a redacted summary dict. Never raises to the caller.
    """
    secrets: tuple[str, ...] = ()
    try:
        parsed = parse_plan(plan)
    except (ValidationError, ValueError, json.JSONDecodeError, TypeError) as exc:
        return _failed_summary(error=f"invalid plan: {exc}")

    people = plan_facts.people_to_name(parsed.steps, parsed.project)
    secrets = (*secrecy.collect(parsed.model_dump()), *(v for fields in (typed or {}).values() for v in fields.values()))
    plan_hash = parsed.plan_hash()

    try:
        _validate_project_and_region(parsed)
        run_ctx = _merge_context(parsed, ctx, approved, dry_run)
    except (validate.ValidationError, ValueError) as exc:
        return _failed_summary(plan_hash=plan_hash, error=str(exc), secrets=secrets)

    if parsed.questions:
        return _failed_summary(
            plan_hash=plan_hash,
            error="plan still has unanswered questions: " + "; ".join(parsed.questions),
            secrets=secrets,
            dry_run=run_ctx.dry_run,
        )

    if not run_ctx.dry_run and (wrong := secret_box.first_problem(parsed.steps, typed)):
        # Before the first step, so that no paid server is made for a password that will fail.
        return _failed_summary(plan_hash=plan_hash, error=f"{wrong} Nothing was built.", secrets=secrets)

    try:
        discover()
    except Exception as exc:  # noqa: BLE001
        logger.warning("plugin discover failed: %s", redact(str(exc), secrets))

    try:
        topo_sort(parsed.steps)  # Reports a bad graph in the plan itself.
        ordered = topo_sort(with_real_dependencies(parsed.steps))
    except ValueError as exc:
        results = [
            ActionResult(step.action, Status.FAILED, message=str(exc))
            for step in parsed.steps
        ]
        for step, result in zip(parsed.steps, results):
            _tell_end(step, result, secrets)
        summary = _build_summary(
            plan_hash,
            results,
            secrets,
            executed=False,
            dry_run=run_ctx.dry_run,
            note=str(exc),
        )
        return summary

    # Decide which steps need work before enabling APIs or calling handlers.
    work: list[tuple[PlanStep, Optional[Action], Any, Optional[ActionResult]]] = []
    # tuple: step, action or None, parsed params or None, a result known without running, or None

    for step in ordered:
        action = get(step.action)
        if action is None:
            work.append(
                (
                    step,
                    None,
                    None,
                    ActionResult(
                        step.action,
                        Status.NOT_SUPPORTED,
                        message=f"unknown action: {step.action}",
                    ),
                )
            )
            continue
        if google_code.not_online(step.action):
            message = f"{type_name(step.action)} {google_code.NOT_ONLINE}."
            work.append((step, action, None, ActionResult(step.action, Status.NOT_SUPPORTED, message=message)))
            continue
        try:
            params, problem = _parse_params(action, step, typed)
        except ValidationError as exc:
            work.append(
                (
                    step,
                    action,
                    None,
                    ActionResult(step.action, Status.FAILED, message=str(exc)),
                )
            )
            continue
        if problem and not run_ctx.dry_run:
            work.append((step, action, None, ActionResult(step.action, Status.FAILED, resource_from_step(step.model_dump()), message=problem)))
            continue
        # Checked before any API is turned on.
        needs_approval = action.needs_approval or step.id in people or bool(plan_facts.risks(step.action, step.params))
        if needs_approval and not _approved_for(step, run_ctx):
            work.append(
                (
                    step,
                    action,
                    params,
                    ActionResult(
                        step.action,
                        Status.NEEDS_APPROVAL,
                        message=(
                            f"step {step.id} ({step.action}) needs explicit approval "
                            "(PAID, destructive, public, or gives wide access)"
                        ),
                    ),
                )
            )
            continue
        work.append((step, action, params, None))

    # Dry run: do not enable APIs and do not call handlers.
    if run_ctx.dry_run:
        results: list[ActionResult] = []
        by_id_result: dict[str, ActionResult] = {}
        for step, action, params, precomputed in work:
            if precomputed is not None:
                results.append(precomputed)
                by_id_result[step.id] = precomputed
                continue
            blocked = _blocked_by_dependency(step, by_id_result)
            if blocked is not None:
                results.append(blocked)
                by_id_result[step.id] = blocked
                continue
            dry_result = ActionResult(
                step.action,
                Status.OK,
                message="dry run: not executed",
                details={"step_id": step.id, "dry_run": True},
            )
            results.append(dry_result)
            by_id_result[step.id] = dry_result
        for step, result in zip(ordered, results):
            _tell_end(step, result, secrets)
        summary = _build_summary(
            plan_hash,
            results,
            secrets,
            executed=False,
            dry_run=True,
            note="dry run: nothing ran",
        )
        return summary

    apis_to_enable: list[str] = []
    for step, action, params, precomputed in work:
        if precomputed is not None or action is None:
            continue
        verb = action.name.split(".")[-1]
        needs_api = action.creates or action.destructive or verb not in _READ_VERBS
        if needs_api:
            try:
                for api in _safe_apis(action.apis):
                    if api not in apis_to_enable:
                        apis_to_enable.append(api)
            except ValueError as exc:
                return _failed_summary(
                    plan_hash=plan_hash, error=str(exc), secrets=secrets
                )

    apis_enabled: list[str] = []
    if apis_to_enable and not google_code.why_stop():
        with still("worker", "Turning on the Google services you need"):
            apis_to_enable = missing_apis(apis_to_enable, parsed.project)
    if apis_to_enable and not google_code.why_stop():
        with still("worker", "Turning on the Google services you need", at_once=False):
            enable_result = enable_apis(apis_to_enable, parsed.project)
        if not enable_result.ok and not google_code.why_stop():
            results = [
                ActionResult(
                    step.action,
                    Status.FAILED,
                    message=f"failed to enable APIs: {enable_result.message}",
                    details={"nothing_made": True},  # No step ran.
                )
                for step, *_ in work
            ]
            for step, result in zip(ordered, results):
                _tell_end(step, result, secrets)
            summary = _build_summary(
                plan_hash,
                results,
                secrets,
                executed=False,
                dry_run=False,
                note=enable_result.message,
            )
            return summary
        apis_enabled = list(apis_to_enable) if enable_result.ok else []

    results = []
    by_id_result = {}
    executed_any = False
    for step, action, params, precomputed in work:
        known = precomputed or _not_started(step) or _blocked_by_dependency(step, by_id_result)
        if known is not None:
            if not known.ok:
                known.details["nothing_made"] = True  # It never ran.
            results.append(known)
            by_id_result[step.id] = known
            _tell_end(step, known, secrets)
            continue
        assert action is not None
        executed_any = True
        started = time.time()
        _tell_start(step, secrets)
        # Handlers know their action, not the step id. The approval counts for this step only.
        approved_here = {step.id, step.action} if _approved_for(step, run_ctx) else set()
        called = str(redact(resource_from_step(step.model_dump()), secrets))
        noted = ledger.current().step(step.action, params, run_ctx, called)
        with runner.watching(noted), still("worker", f"Still working on it: {type_name(step.action)}", at_once=False):
            outcome = _run_handler(action, params, replace(run_ctx, approved=frozenset(approved_here)), secrets)
        if not outcome.ok:
            google_code.heard(outcome.message)
        if not outcome.ok and not outcome.resource:
            outcome.resource = called  # It broke off, so it gave no name.
        try:
            noted.finish(outcome)
        except Exception as exc:  # noqa: BLE001 - the piece is built whether or not we can note it
            logger.error("could not note what %s made: %s", step.action, type(exc).__name__)
        _tell_end(step, outcome, secrets, started)
        results.append(outcome)
        by_id_result[step.id] = outcome

    summary = _build_summary(
        plan_hash,
        results,
        secrets,
        executed=executed_any,
        dry_run=False,
        apis_enabled=apis_enabled,
    )
    return summary


def _blocked_by_dependency(
    step: PlanStep, by_id_result: Mapping[str, ActionResult]
) -> Optional[ActionResult]:
    for dep in step.depends_on:
        prior = by_id_result.get(dep)
        if prior is not None and not prior.ok:
            return ActionResult(
                step.action,
                Status.FAILED,
                message=f"blocked by dependency {dep!r} ({prior.status.value})",
            )
    return None


def _build_summary(
    plan_hash: str,
    results: list[ActionResult],
    secrets: tuple[str, ...],
    *,
    executed: bool,
    dry_run: bool,
    note: str = "",
    apis_enabled: Optional[list[str]] = None,
) -> dict[str, Any]:
    # Honest success: every step must be an ok status.
    success = all(r.ok for r in results) if results else True

    redacted_results = [_result_dict(r, secrets) for r in results]
    summary = ExecutionSummary(
        plan_hash=plan_hash,
        success=success,
        executed=executed,
        dry_run=dry_run,
        counts=_counts(results),
        results=redacted_results,
        note=redact(note, secrets) if note else "",
        apis_enabled=list(apis_enabled or []),
    )
    payload = redact(summary.as_dict(), secrets)
    logger.info(
        "execute_plan hash=%s success=%s executed=%s dry_run=%s counts=%s",
        plan_hash,
        payload.get("success"),
        payload.get("executed"),
        payload.get("dry_run"),
        payload.get("counts"),
    )
    return payload


def format_worker_reply(summary: Mapping[str, Any], secrets: tuple[str, ...] = ()) -> str:
    """Honest user-facing text. Never includes secret values or a false 'will proceed'."""
    data = redact(dict(summary), secrets)
    lines: list[str] = []
    if data.get("error"):
        lines.append(f"Plan was not run: {data['error']}")
        return "\n".join(lines)

    if data.get("dry_run"):
        lines.append("Dry run only. No Google Cloud commands were executed.")
    elif data.get("executed"):
        lines.append("The worker ran the plan.")
    else:
        lines.append("The worker did not execute any create or update steps.")

    counts = data.get("counts") or {}
    counted = [f"{name}={counts.get(name, 0)}" for name in (s.value for s in Status)]
    lines.append("Status counts: " + ", ".join(counted))
    lines.append("success=" + ("true" if data.get("success") else "false"))

    for item in data.get("results") or []:
        status = item.get("status", "")
        action = item.get("action", "")
        resource = item.get("resource", "")
        message = item.get("message", "")
        bit = f"- {action}: {status}"
        if resource:
            bit += f" ({resource})"
        if message:
            bit += f" — {message}"
        lines.append(bit)

    text = "\n".join(lines)
    lowered = text.lower()
    if "will proceed" in lowered:
        text = text.replace("will proceed", "did not proceed").replace("Will proceed", "Did not proceed")
    return str(redact(text, secrets))
