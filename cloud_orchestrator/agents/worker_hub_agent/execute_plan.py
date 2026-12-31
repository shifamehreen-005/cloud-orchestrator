"""Execute a Plan against the plugin registry.

The worker is the only component that mutates Google Cloud. It parses and
validates the Plan, honors approval and dry-run, enables APIs once for real
creates, runs steps in dependency order, redacts secrets, and reports honest
per-status counts.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from pydantic import ValidationError

from orchestrator_core import naming, runner, validate
from orchestrator_core.events import emit
from orchestrator_core.messages import resource_from_step
from orchestrator_core.plan import Plan, PlanStep, step_fingerprint
from orchestrator_core.registry import Action, RunContext, discover, get
from orchestrator_core.results import SECRET_KEYS, ActionResult, Status, redact

logger = logging.getLogger("worker_hub.execute_plan")

_API_NAME = re.compile(r"^[a-z][a-z0-9.-]{0,62}\.googleapis\.com$")
_TRUTHY = {"1", "true", "yes", "on"}
_READ_VERBS = {"list", "get", "pull", "access", "describe", "read", "get_url", "get_external_ip", "list_sinks", "list_subnets"}

# In-process idempotency store. Tests call reset_execution_state().
_STATE: dict[str, Any] = {
    "by_hash": {},
    "last": None,
}


def reset_execution_state() -> None:
    """Clear plan-hash memory. Tests only."""
    _STATE["by_hash"] = {}
    _STATE["last"] = None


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


def _collect_secrets(obj: Any, found: list[str] | None = None) -> tuple[str, ...]:
    if found is None:
        found = []
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            if str(key).lower() in SECRET_KEYS:
                if hasattr(value, "get_secret_value"):
                    secret = value.get_secret_value()
                else:
                    secret = value
                if isinstance(secret, str) and secret:
                    found.append(secret)
            else:
                _collect_secrets(value, found)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_secrets(item, found)
    elif hasattr(obj, "get_secret_value"):
        secret = obj.get_secret_value()
        if isinstance(secret, str) and secret:
            found.append(secret)
    # Preserve order, drop duplicates.
    return tuple(dict.fromkeys(found))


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
    allowed = os.environ.get("ALLOWED_PROJECTS", "").strip()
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
            if not naming.has_prefix(value, str(key), required_prefix):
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


def _parse_params(action: Action, step: PlanStep):
    return action.params.model_validate(step.params)


def _tell_start(step: PlanStep, secrets: tuple[str, ...]) -> None:
    name = resource_from_step(step.model_dump())
    words = [step.id, step.action, "" if name == step.action else name]
    emit("step_start", "worker", str(redact(" ".join(w for w in words if w), secrets)), step_id=step.id, action=step.action)


def _tell_end(step: PlanStep, result: ActionResult, secrets: tuple[str, ...], started: float | None = None) -> None:
    """Said as soon as this piece is finished, so the page can show it land."""
    resource = str(redact(result.resource, secrets))
    data: dict[str, Any] = {"resource": resource}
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


def _run_handler(action: Action, params: Any, ctx: RunContext, secrets: tuple[str, ...]) -> ActionResult:
    try:
        outcome = action.handler(params, ctx)
    except Exception as exc:  # noqa: BLE001 - worker must never crash
        message = redact(f"{type(exc).__name__}: {exc}", secrets)
        logger.exception("handler %s raised", action.name)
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
    return ActionResult(
        action=str(redacted.get("action") or action.name),
        status=status,
        resource=str(redacted.get("resource") or ""),
        message=str(redacted.get("message") or ""),
        details=redacted.get("details") if isinstance(redacted.get("details"), dict) else {},
    )


def _snapshot_results(results: list[ActionResult]) -> list[dict[str, Any]]:
    return [
        {
            "action": r.action,
            "status": r.status.value,
            "resource": r.resource,
            "message": r.message,
            "details": dict(r.details),
            "ok": r.ok,
        }
        for r in results
    ]


def _restore_result(payload: Mapping[str, Any]) -> ActionResult:
    status_value = payload.get("status", Status.FAILED.value)
    try:
        status = Status(status_value)
    except ValueError:
        status = Status.FAILED
    return ActionResult(
        action=str(payload.get("action") or ""),
        status=status,
        resource=str(payload.get("resource") or ""),
        message=str(payload.get("message") or ""),
        details=dict(payload.get("details") or {}),
    )


def execute_plan(
    plan: Any,
    ctx: Optional[RunContext] = None,
    *,
    approved: Optional[list[str]] = None,
    dry_run: Optional[bool] = None,
    state: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Parse, validate, and optionally execute a Plan.

    Returns a redacted summary dict. Never raises to the caller.
    """
    store = state if state is not None else _STATE
    secrets: tuple[str, ...] = ()
    try:
        parsed = parse_plan(plan)
    except (ValidationError, ValueError, json.JSONDecodeError, TypeError) as exc:
        return _failed_summary(error=f"invalid plan: {exc}")

    secrets = _collect_secrets(parsed.model_dump())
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

    try:
        discover()
    except Exception as exc:  # noqa: BLE001
        logger.warning("plugin discover failed: %s", redact(str(exc), secrets))

    try:
        ordered = topo_sort(parsed.steps)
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

    previous = store.get("by_hash", {}).get(plan_hash)
    last = store.get("last")
    if (
        previous
        and previous.get("executed")
        and previous.get("success")
        and not run_ctx.dry_run
        and previous.get("project") == parsed.project
    ):
        note = "plan_hash unchanged; returning earlier results"
        restored = [_restore_result(item) for item in previous.get("results_raw", [])]
        for step, result in zip(ordered, restored):
            _tell_end(step, result, secrets)
        return _build_summary(
            plan_hash,
            restored,
            secrets,
            executed=True,
            dry_run=False,
            note=note,
            apis_enabled=list(previous.get("apis_enabled") or []),
        )

    previous_by_id: dict[str, dict[str, Any]] = {}
    previous_rerun_ids: set[str] = set()
    # Reuse only results from a real execution. Dry-run OK statuses must not
    # skip a later create with the same step fingerprints.
    if (
        last
        and last.get("project") == parsed.project
        and last.get("executed")
        and not run_ctx.dry_run
    ):
        previous_by_id = dict(last.get("by_id") or {})

    # Decide which steps need work before enabling APIs or calling handlers.
    work: list[tuple[PlanStep, Optional[Action], Any, Optional[ActionResult]]] = []
    # tuple: step, action or None, parsed params or None, reused/precomputed result or None

    for step in ordered:
        fingerprint = step_fingerprint(step)
        reused = None
        prior = previous_by_id.get(step.id)
        deps_rerun = any(dep in previous_rerun_ids for dep in step.depends_on)
        if (
            prior
            and prior.get("fingerprint") == fingerprint
            and prior.get("ok")
            and not deps_rerun
            and list(prior.get("depends_on") or []) == list(step.depends_on)
        ):
            reused = _restore_result(prior["result"])
            work.append((step, None, None, reused))
            continue

        previous_rerun_ids.add(step.id)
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
        try:
            params = _parse_params(action, step)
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
        if action.needs_approval and not _approved_for(step, run_ctx):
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
                            "(PAID or destructive)"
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
        _remember(store, parsed, plan_hash, summary, results, ordered, executed=False)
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
    if apis_to_enable:
        apis_to_enable = missing_apis(apis_to_enable, parsed.project)
    if apis_to_enable:
        enable_result = enable_apis(apis_to_enable, parsed.project)
        if not enable_result.ok:
            results = [
                ActionResult(
                    step.action,
                    Status.FAILED,
                    message=f"failed to enable APIs: {enable_result.message}",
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
            _remember(store, parsed, plan_hash, summary, results, ordered, executed=False)
            return summary
        apis_enabled = list(apis_to_enable)

    results = []
    by_id_result = {}
    executed_any = False
    for step, action, params, precomputed in work:
        known = precomputed if precomputed is not None else _blocked_by_dependency(step, by_id_result)
        if known is not None:
            results.append(known)
            by_id_result[step.id] = known
            _tell_end(step, known, secrets)
            continue
        assert action is not None and params is not None
        executed_any = True
        started = time.time()
        _tell_start(step, secrets)
        outcome = _run_handler(action, params, run_ctx, secrets)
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
    _remember(store, parsed, plan_hash, summary, results, ordered, executed=executed_any)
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


def _remember(
    store: dict[str, Any],
    plan: Plan,
    plan_hash: str,
    summary: Mapping[str, Any],
    results: list[ActionResult],
    ordered: list[PlanStep],
    *,
    executed: bool,
) -> None:
    by_id: dict[str, Any] = {}
    # results follow `ordered` only when we built them in that order.
    result_by_step_id: dict[str, ActionResult] = {}
    if len(results) == len(ordered):
        result_by_step_id = {step.id: result for step, result in zip(ordered, results)}
    for step in plan.steps:
        result = result_by_step_id.get(step.id)
        if result is None:
            continue
        by_id[step.id] = {
            "fingerprint": step_fingerprint(step),
            "depends_on": list(step.depends_on),
            "ok": result.ok,
            "result": {
                "action": result.action,
                "status": result.status.value,
                "resource": result.resource,
                "message": result.message,
                "details": dict(result.details),
            },
        }
    record = {
        "plan_hash": plan_hash,
        "project": plan.project,
        "executed": executed,
        "success": bool(summary.get("success")),
        "results_raw": _snapshot_results(results),
        "apis_enabled": list(summary.get("apis_enabled") or []),
        "by_id": by_id,
    }
    store.setdefault("by_hash", {})[plan_hash] = record
    store["last"] = record


def format_worker_reply(summary: Mapping[str, Any], secrets: tuple[str, ...] = ()) -> str:
    """Honest user-facing text. Never includes secret values or a false 'will proceed'."""
    data = redact(dict(summary), secrets)
    lines: list[str] = []
    if data.get("error"):
        lines.append(f"Plan was not run: {data['error']}")
        return "\n".join(lines)

    if data.get("dry_run"):
        lines.append("Dry run only. No Google Cloud commands were executed.")
    elif data.get("note") and "plan_hash unchanged" in str(data.get("note")):
        lines.append("This plan already ran. Returning the earlier results.")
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
