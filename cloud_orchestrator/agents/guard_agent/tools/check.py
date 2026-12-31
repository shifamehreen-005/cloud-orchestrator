"""Read-only Google Cloud guard checks.

Never enables APIs, never creates budgets, never prints, and never uses a shell.
Commands go through orchestrator_core.runner.run_gcloud as argument lists.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from orchestrator_core import busy, checks, google_code, naming, registry, runner, validate
from orchestrator_core.events import still
from orchestrator_core.plain_words import type_name
from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.results import redact
from orchestrator_core.services import monitoring
from orchestrator_core.validate import ValidationError

import sys
from pathlib import Path

_GUARD_DIR = str(Path(__file__).resolve().parents[1])
if _GUARD_DIR not in sys.path:
    sys.path.insert(0, _GUARD_DIR)

try:
    from ..report import BLOCK, PASS, WARN, GuardReport, worst_status
except ImportError:  # pragma: no cover
    from report import BLOCK, PASS, WARN, GuardReport, worst_status

# Documented Compute Engine allocation metrics with limit+usage on describe.
# Source: https://cloud.google.com/compute/resource-usage
# and the Compute Engine Quota.metric enum.
COMPUTE_CPU_METRIC_BY_FAMILY = {
    "e2": "CPUS",
    "n1": "CPUS",
    "f1": "CPUS",
    "g1": "CPUS",
    "n2": "N2_CPUS",
    "n2d": "N2D_CPUS",
    "t2d": "T2D_CPUS",
    "t2a": "T2A_CPUS",
    "m1": "M1_CPUS",
    "m2": "M2_CPUS",
    "m3": "M3_CPUS",
    "c2": "C2_CPUS",
    "c2d": "C2D_CPUS",
    "c3": "C3_CPUS",
}

# Used only when the action is not yet in the registry (S-agents land later).
# Each name is the public Google API service id for that product.
FALLBACK_APIS = {
    "storage": ("storage.googleapis.com",),
    "pubsub": ("pubsub.googleapis.com",),
    "firestore": ("firestore.googleapis.com",),
    "iam": ("iam.googleapis.com",),
    "secret": ("secretmanager.googleapis.com",),
    "secretmanager": ("secretmanager.googleapis.com",),
    "secret_manager": ("secretmanager.googleapis.com",),
    "monitoring": ("monitoring.googleapis.com",),
    "bigquery": ("bigquery.googleapis.com",),
    "compute": ("compute.googleapis.com",),
    "sql": ("sqladmin.googleapis.com",),
    "cloudsql": ("sqladmin.googleapis.com",),
    "cloud_sql": ("sqladmin.googleapis.com",),
    "run": ("run.googleapis.com",),
    "cloudrun": ("run.googleapis.com",),
    "cloud_run": ("run.googleapis.com",),
    "artifact": ("artifactregistry.googleapis.com",),
    "artifactregistry": ("artifactregistry.googleapis.com",),
    "artifacts": ("artifactregistry.googleapis.com", "cloudbuild.googleapis.com"),
    "cloudbuild": ("cloudbuild.googleapis.com",),
    "logging": ("logging.googleapis.com",),
    "vpc": ("compute.googleapis.com",),
    "gke": ("container.googleapis.com",),
    "vertex": ("aiplatform.googleapis.com",),
    "dataflow": ("dataflow.googleapis.com",),
    "dataproc": ("dataproc.googleapis.com",),
    "deploy": ("clouddeploy.googleapis.com",),
    "clouddeploy": ("clouddeploy.googleapis.com",),
    "cloud_deploy": ("clouddeploy.googleapis.com",),
}

FALLBACK_PAID_PREFIXES = (
    "compute.",
    "sql.",
    "cloudsql.",
    "gke.",
    "vertex.",
    "dataflow.",
    "dataproc.",
    "deploy.",
    "cloud_deploy.",
    "clouddeploy.",
)

PAID_NOTES = {
    "compute": "Compute Engine VMs bill while they exist. Prefer the smallest size (e2-micro) and delete after use.",
    "sql": "Cloud SQL instances bill while they exist. Use the smallest tier and delete after use.",
    "cloudsql": "Cloud SQL instances bill while they exist. Use the smallest tier and delete after use.",
    "gke": "GKE clusters bill while they exist and are expensive to leave running.",
    "vertex": "Vertex AI training and endpoints bill while they run.",
    "dataflow": "Dataflow jobs bill for worker time while they run.",
    "dataproc": "Dataproc clusters and serverless batches bill while they run.",
    "deploy": "Cloud Deploy itself is not the costly part; the workloads it rolls out can be.",
    "clouddeploy": "Cloud Deploy itself is not the costly part; the workloads it rolls out can be.",
    "cloud_deploy": "Cloud Deploy itself is not the costly part; the workloads it rolls out can be.",
    "vpc": "A Serverless VPC Access connector bills while it exists.",
    "cloudbuild": "Cloud Build bills for build minutes.",
    "run": "Cloud Run bills for requests and allocated CPU/memory; it scales to zero when idle.",
}

# The planner applies the prefix from the same module, so the two agree.
NAME_PARAM_KEYS = naming.NAME_PARAM_KEYS

BILLING_ACCOUNT_RE = re.compile(r"^[0-9A-Fa-f]{6}-[0-9A-Fa-f]{6}-[0-9A-Fa-f]{6}$")
MACHINE_FAMILY_RE = re.compile(r"^([a-z][a-z0-9]*)-")
ZONE_SUFFIX_RE = re.compile(r"-[a-z]$")

LOGIN_MARKERS = (
    "no active account",
    "do not currently have an active account",
    "reauthentication",
    "invalid_grant",
    "please run:\n\n  $ gcloud auth login",
    "gcloud auth login",
)
PERMISSION_MARKERS = (
    "permission",
    "forbidden",
    "does not have",
    "access denied",
    "403",
)
NOT_FOUND_MARKERS = (
    "not found",
    "does not exist",
    "could not find",
    "404",
)


def _allowed() -> list[str]:
    raw = google_code.allowed_projects()
    parts = [p.strip() for p in re.split(r"[,\s]+", raw) if p.strip()]
    return parts


def _command(project: str, *args: str) -> list[str]:
    return [*args, f"--project={project}", "--quiet", "--format=json"]


# What is said while the answer is on its way. The first match on the command counts.
_DOING = (
    (("projects",), "Checking your project"),
    (("billing", "budgets"), "Checking your budget"),
    (("billing",), "Checking that billing is on"),
    (("services",), "Checking which Google services are on"),
    (("compute",), "Checking Google's limits"),
)


def _doing(command: tuple[str, ...]) -> str:
    return next((words for start, words in _DOING if command[:len(start)] == start), "Checking your project")


def _gcloud(project: str, args: list[str]) -> runner.RunResult:
    """Run one read-only command. Google's temporary limits get two more tries."""
    command = _command(project, *args)
    return busy.retry(lambda: runner.run_gcloud(command), lambda r: "" if r.ok else r.stderr or r.stdout)


def _parse_json(text: str) -> Any:
    if not text or not text.strip():
        return None
    return json.loads(text)


def _stderr_kind(stderr: str) -> str:
    low = (stderr or "").lower()
    if any(m in low for m in LOGIN_MARKERS):
        return "login"
    if any(m in low for m in PERMISSION_MARKERS):
        return "permission"
    if any(m in low for m in NOT_FOUND_MARKERS):
        return "not_found"
    return "error"


def _as_plan(plan: Plan | dict[str, Any] | str) -> Plan:
    if isinstance(plan, Plan):
        return plan
    if isinstance(plan, str):
        return Plan.model_validate_json(plan)
    return Plan.model_validate(plan)


def _service_of(action: str) -> str:
    return action.split(".", 1)[0] if action else ""


def _lookup_action(name: str):
    found = registry.get(name)
    if found is not None:
        return found
    registry.discover()
    return registry.get(name)


def _resource_names(step: PlanStep) -> list[tuple[str, str]]:
    names: list[tuple[str, str]] = []
    for key, value in (step.params or {}).items():
        if not naming.is_name_param(step.action, str(key)):
            continue
        if isinstance(value, str) and value:
            names.append((key, value))
    return names


def _region_of(plan: Plan, step: PlanStep) -> str:
    zone = step.params.get("zone")
    if isinstance(zone, str) and ZONE_SUFFIX_RE.search(zone):
        return ZONE_SUFFIX_RE.sub("", zone)
    region = step.params.get("region") or plan.region
    return region if isinstance(region, str) else ""


def _zone_of(plan: Plan, step: PlanStep) -> str:
    zone = step.params.get("zone")
    if isinstance(zone, str) and zone:
        return zone
    region = _region_of(plan, step)
    if region:
        return f"{region}-a"
    return ""


def _machine_type(step: PlanStep) -> str:
    value = step.params.get("machine_type") or step.params.get("machineType") or "e2-micro"
    return value if isinstance(value, str) and value else "e2-micro"


def _family_of(machine_type: str) -> str:
    match = MACHINE_FAMILY_RE.match(machine_type)
    return match.group(1) if match else ""


def _quota_index(quotas: Any) -> dict[str, dict[str, float]]:
    index: dict[str, dict[str, float]] = {}
    if not isinstance(quotas, list):
        return index
    for item in quotas:
        if not isinstance(item, dict):
            continue
        metric = item.get("metric")
        if not isinstance(metric, str) or not metric:
            continue
        try:
            limit = float(item.get("limit"))
            usage = float(item.get("usage", 0) or 0)
        except (TypeError, ValueError):
            continue
        index[metric] = {"limit": limit, "usage": usage}
    return index


def _quota_verdict(metric: str, location: str, planned: float, found: dict[str, float] | None) -> dict[str, Any]:
    if found is None:
        return {
            "metric": metric,
            "location": location,
            "planned": planned,
            "status": "unknown",
            "reason": f"No live quota reading for {metric} in {location or 'global'}.",
        }
    limit = found["limit"]
    usage = found["usage"]
    remaining = limit - usage
    row = {
        "metric": metric,
        "location": location,
        "planned": planned,
        "limit": limit,
        "usage": usage,
        "remaining": remaining,
    }
    if limit < 0:
        row["status"] = "ok"
        row["reason"] = f"{metric} in {location or 'global'} is unlimited."
        return row
    if planned > remaining:
        row["status"] = "block"
        row["reason"] = (
            f"{metric} in {location or 'global'}: planned {planned:g} exceeds remaining {remaining:g} "
            f"(usage {usage:g} / limit {limit:g})."
        )
        return row
    if limit > 0 and (usage + planned) >= 0.9 * limit:
        row["status"] = "warn"
        row["reason"] = (
            f"{metric} in {location or 'global'}: planned {planned:g} fits, but usage would reach "
            f"{usage + planned:g} of {limit:g}."
        )
        return row
    row["status"] = "ok"
    row["reason"] = (
        f"{metric} in {location or 'global'}: planned {planned:g} fits in remaining {remaining:g}."
    )
    return row


def _enabled_services(payload: Any) -> set[str]:
    names: set[str] = set()
    if not isinstance(payload, list):
        return names
    for item in payload:
        if not isinstance(item, dict):
            continue
        config = item.get("config") if isinstance(item.get("config"), dict) else {}
        raw = config.get("name") or item.get("name") or item.get("serviceName") or ""
        if not isinstance(raw, str) or not raw:
            continue
        names.add(raw.rsplit("/", 1)[-1])
    return names


def _billing_account_id(info: dict[str, Any]) -> str:
    raw = str(info.get("billingAccountName") or "")
    if raw.startswith("billingAccounts/"):
        raw = raw.split("/", 1)[1]
    return raw


def _budget_projects(budget: dict[str, Any]) -> list[str]:
    filt = budget.get("budgetFilter") if isinstance(budget.get("budgetFilter"), dict) else {}
    projects = filt.get("projects") if isinstance(filt, dict) else None
    if not isinstance(projects, list):
        return []
    return [str(p) for p in projects]


def _budget_matches(budget: dict[str, Any], project: str, project_number: str) -> bool:
    projects = _budget_projects(budget)
    if not projects:
        return True
    wanted = {f"projects/{project}"}
    if project_number:
        wanted.add(f"projects/{project_number}")
    return any(p in wanted for p in projects)


def _budget_amount(budget: dict[str, Any]) -> float | None:
    amount = budget.get("amount") if isinstance(budget.get("amount"), dict) else {}
    specified = amount.get("specifiedAmount") if isinstance(amount, dict) else None
    if not isinstance(specified, dict):
        return None
    units = specified.get("units")
    nanos = specified.get("nanos") or 0
    try:
        return float(units or 0) + float(nanos) / 1_000_000_000
    except (TypeError, ValueError):
        return None


def _budget_spend(budget: dict[str, Any]) -> float | None:
    spent = budget.get("amountSpent")
    if isinstance(spent, dict):
        try:
            return float(spent.get("units") or 0) + float(spent.get("nanos") or 0) / 1_000_000_000
        except (TypeError, ValueError):
            return None
    if isinstance(spent, (int, float)):
        return float(spent)
    return None


def _paid_note(action: str) -> str:
    service = _service_of(action)
    return PAID_NOTES.get(
        service,
        "This step is marked PAID and needs explicit approval before the worker runs it.",
    )


def _apis_for_step(step: PlanStep) -> tuple[str, ...]:
    action = _lookup_action(step.action)
    if action is not None and action.apis:
        return tuple(action.apis)
    return FALLBACK_APIS.get(_service_of(step.action), ())


def _is_paid(step: PlanStep) -> bool:
    action = _lookup_action(step.action)
    if action is not None:
        return action.cost == registry.Cost.PAID
    return step.action.startswith(FALLBACK_PAID_PREFIXES)


def _is_destructive(step: PlanStep) -> bool:
    action = _lookup_action(step.action)
    if action is not None:
        return bool(action.destructive)
    verb = step.action.split(".")[-1]
    return verb.startswith("delete") or verb in {"set_public_read", "grant_role"}


def _tools_problem(plan: Plan) -> str:
    """Why this computer's gcloud or bq can't do this plan, or ""."""
    for name in ("gcloud", *(["bq"] if any(_service_of(s.action) == "bigquery" for s in plan.steps) else [])):
        if said := runner.tool_problem(name):
            return said
    gcloud = runner.tool("gcloud")
    if gcloud and gcloud.older_than(*monitoring.ALERTS_SINCE) and any(s.action in monitoring.ALERT_ACTIONS for s in plan.steps):
        return monitoring.alerts_problem(gcloud.version)
    if gcloud and gcloud.older_than(566) and any(s.action == "firestore.set_ttl" and s.params.get("expiration_offset") for s in plan.steps):
        return (f"Deleting records some time after a date needs gcloud 566 or newer (yours is {gcloud.version}). "
                "Run `gcloud components update` in your terminal, or leave out the waiting time.")
    return ""


def check_plan(plan: Plan | dict[str, Any] | str) -> dict[str, Any]:
    """Evaluate a plan. Read-only. Returns a GuardReport dict."""
    with checks.asking() as questions, still("guard", lambda: _doing(questions.now)):
        report = _check_plan(plan, questions)
        if report["status"] == BLOCK:
            checks.forget()
        else:
            questions.keep()
    return report


def _start_all(plan: Plan, project: str, questions: checks.Questions) -> None:
    """Ask everything this plan needs to know now. The checks below read the answers one by one."""
    questions.start(_command(project, "projects", "describe", project), keep=True)
    questions.start(_command(project, "billing", "projects", "describe", project), keep=True)
    questions.start(_services_command(project), keep=True)
    for command in _quota_commands(plan, project):
        questions.start(command)


def _services_command(project: str) -> list[str]:
    return ["services", "list", "--enabled", f"--project={project}", "--quiet", "--format=json", "--limit=1000"]


def _check_plan(plan: Plan | dict[str, Any] | str, questions: checks.Questions) -> dict[str, Any]:
    reasons: list[str] = []
    statuses: list[str] = [PASS]
    quota_rows: list[dict[str, Any]] = []
    paid_steps: list[dict[str, Any]] = []
    apis_needed: list[str] = []
    budget_info: dict[str, Any] = {"status": "unknown", "budgets": []}
    project = ""

    try:
        parsed = _as_plan(plan)
    except Exception as exc:  # pydantic validation
        report = GuardReport(
            status=BLOCK,
            reasons=[f"Plan is invalid: {exc}"],
        )
        return redact(report.to_dict())

    project = parsed.project
    try:
        validate.check("project", project)
    except ValidationError as exc:
        report = GuardReport(status=BLOCK, reasons=[str(exc)], project=project)
        return redact(report.to_dict())

    allowed = _allowed()
    if allowed:
        bad_allowed = []
        for item in allowed:
            try:
                validate.check("project", item)
            except ValidationError:
                bad_allowed.append(item)
        if bad_allowed:
            statuses.append(BLOCK)
            reasons.append(
                "ALLOWED_PROJECTS contains invalid project ids: " + ", ".join(bad_allowed)
            )
        elif project not in allowed:
            statuses.append(BLOCK)
            reasons.append(
                f"Project {project} is not in ALLOWED_PROJECTS ({', '.join(allowed)})."
            )

    prefix = (os.environ.get("NAME_PREFIX") or "").strip()
    if prefix:
        if parsed.name_prefix and parsed.name_prefix != prefix:
            statuses.append(BLOCK)
            reasons.append(
                f"Plan name_prefix {parsed.name_prefix!r} does not match NAME_PREFIX {prefix!r}."
            )
        for step in parsed.steps:
            for key, value in _resource_names(step):
                if naming.has_prefix(value, key, prefix, step.action):
                    continue
                statuses.append(BLOCK)
                reasons.append(
                    f"Step {step.id} {key}={value!r} does not start with NAME_PREFIX "
                    f"{naming.normalized_prefix(key, prefix, step.action)!r}."
                )

    if parsed.questions:
        statuses.append(WARN)
        reasons.append("Plan still has unanswered questions: " + "; ".join(parsed.questions))

    if not parsed.create_resources:
        reasons.append("Plan is plan-only (create_resources is false). Guard still checks safety.")

    if google_code.visitors_own():
        # Said before Google is asked for anything.
        if BLOCK not in statuses and not google_code.is_here():
            statuses.append(BLOCK)
            reasons.append(google_code.WORDS["no_token"])
        for name in dict.fromkeys(type_name(s.action) for s in parsed.steps if google_code.not_online(s.action)):
            statuses.append(BLOCK)
            reasons.append(f"{name} {google_code.NOT_ONLINE}.")
        if BLOCK in statuses:
            return redact(GuardReport(status=BLOCK, reasons=reasons, project=project).to_dict())

    if said := _tools_problem(parsed):
        # Nothing else can be checked without them, so this is all there is to say.
        return redact(GuardReport(status=BLOCK, reasons=[said], project=project).to_dict())
    for tool_name in ("gcloud", "bq"):
        needed_here = tool_name == "gcloud" or any(_service_of(s.action) == "bigquery" for s in parsed.steps)
        if needed_here and not google_code.visitors_own() and (which := runner.tool_choice(tool_name)):
            statuses.append(WARN)  # Only a warning is shown before the yes.
            reasons.append(which)

    # Login. A visitor's code is not in gcloud's own list; the next command shows if it works.
    who = _command(project, "auth", "list", "--filter=status:ACTIVE")
    if parsed.create_resources:
        checks.forget()  # A build never relies on an earlier answer.
    elif google_code.visitors_own():
        questions.remember(google_code.login_mark(), project)
    elif checks.anything_kept():
        questions.remember(_account(questions.ask(who)), project)
    if not google_code.visitors_own():
        questions.start(who)
    _start_all(parsed, project, questions)
    auth = runner.RunResult([], 0, '["code"]', "") if google_code.visitors_own() else questions.ask(who)
    if not auth.ok:
        kind = _stderr_kind(auth.stderr)
        statuses.append(BLOCK)
        if kind == "login":
            reasons.append("No Google Cloud login. Run gcloud auth login and gcloud auth application-default login.")
        else:
            reasons.append(f"Could not read gcloud login state: {(auth.stderr or auth.stdout).strip()[:300]}")
        return redact(
            GuardReport(
                status=worst_status(*statuses),
                reasons=reasons,
                project=project,
            ).to_dict()
        )
    try:
        accounts = _parse_json(auth.stdout) or []
    except json.JSONDecodeError:
        accounts = []
    if not accounts:
        statuses.append(BLOCK)
        reasons.append("No Google Cloud login. Run gcloud auth login and gcloud auth application-default login.")
        return redact(
            GuardReport(
                status=worst_status(*statuses),
                reasons=reasons,
                project=project,
            ).to_dict()
        )

    if not parsed.create_resources and not google_code.visitors_own():
        questions.remember(_account(auth), project)
    described = questions.ask(_command(project, "projects", "describe", project), keep=True)
    if not described.ok:
        kind = _stderr_kind(described.stderr)
        statuses.append(BLOCK)
        if kind == "login":
            reasons.append("No Google Cloud login or credentials expired. Run gcloud auth login.")
        elif kind == "permission":
            reasons.append(
                f"No permission to read project {project}. Grant the caller access to that project."
            )
        elif kind == "not_found":
            reasons.append(f"Project {project} does not exist or is not visible to this login.")
        else:
            reasons.append(
                f"Could not describe project {project}: {(described.stderr or described.stdout).strip()[:300]}"
            )
        return redact(
            GuardReport(
                status=worst_status(*statuses),
                reasons=reasons,
                project=project,
            ).to_dict()
        )

    try:
        project_meta = _parse_json(described.stdout) or {}
    except json.JSONDecodeError:
        statuses.append(BLOCK)
        reasons.append(f"Project describe for {project} did not return JSON.")
        return redact(
            GuardReport(status=BLOCK, reasons=reasons, project=project).to_dict()
        )

    lifecycle = str(project_meta.get("lifecycleState") or "")
    if lifecycle and lifecycle != "ACTIVE":
        statuses.append(BLOCK)
        reasons.append(f"Project {project} lifecycleState is {lifecycle}, not ACTIVE.")

    project_number = str(project_meta.get("projectNumber") or "")

    billing = questions.ask(_command(project, "billing", "projects", "describe", project), keep=True)
    billing_account = ""
    if not billing.ok:
        kind = _stderr_kind(billing.stderr)
        # Some people may build in a project but not see its billing. Google stops the build if it is off.
        statuses.append(WARN if kind == "permission" else BLOCK)
        if kind == "login":
            reasons.append("No Google Cloud login while reading billing.")
        elif kind == "permission":
            reasons.append("I couldn't check billing.")
        else:
            reasons.append(
                f"Could not read billing for project {project}: {(billing.stderr or billing.stdout).strip()[:300]}"
            )
    else:
        try:
            billing_meta = _parse_json(billing.stdout) or {}
        except json.JSONDecodeError:
            billing_meta = {}
            statuses.append(BLOCK)
            reasons.append("Billing describe did not return JSON.")
        if billing_meta:
            enabled = billing_meta.get("billingEnabled")
            billing_account = _billing_account_id(billing_meta)
            if enabled is not True:
                statuses.append(BLOCK)
                reasons.append(f"Billing is not enabled on project {project}.")
            elif not billing_account or not BILLING_ACCOUNT_RE.fullmatch(billing_account):
                statuses.append(WARN)
                reasons.append("Billing is on, but the billing account id could not be parsed.")

    # Budget: read-only. Never create.
    if billing_account and BILLING_ACCOUNT_RE.fullmatch(billing_account):
        listed = questions.ask(
            _command(project, "billing", "budgets", "list", f"--billing-account={billing_account}"), keep=True
        )
        if not listed.ok:
            statuses.append(WARN)
            reasons.append(
                "Could not list budgets (read-only). Spend is unknown. "
                + (listed.stderr or listed.stdout).strip()[:200]
            )
            budget_info = {"status": "unknown", "budgets": [], "billing_account": billing_account}
        else:
            try:
                budgets = _parse_json(listed.stdout) or []
            except json.JSONDecodeError:
                budgets = []
                statuses.append(WARN)
                reasons.append("Budget list did not return JSON. Spend is unknown.")
            if not isinstance(budgets, list):
                budgets = []
            matched = [
                b for b in budgets if isinstance(b, dict) and _budget_matches(b, project, project_number)
            ]
            budget_rows = []
            if not matched:
                statuses.append(WARN)
                reasons.append(
                    f"No budget covers project {project}. The guard does not create budgets."
                )
                budget_info = {
                    "status": "warn",
                    "budgets": [],
                    "billing_account": billing_account,
                }
            else:
                budget_status = PASS
                spend_known = False
                for budget in matched:
                    name = str(budget.get("displayName") or budget.get("name") or "unnamed")
                    amount = _budget_amount(budget)
                    spent = _budget_spend(budget)
                    row = {"name": name, "amount": amount, "spent": spent}
                    if spent is None:
                        row["status"] = "unknown"
                        reasons.append(
                            f"Budget {name} limit is {amount}; current spend is not in the Budget API list response."
                        )
                    else:
                        spend_known = True
                        if amount and amount > 0 and spent >= amount:
                            row["status"] = "block"
                            budget_status = BLOCK
                            reasons.append(f"Budget {name} exceeded: {spent} / {amount}.")
                        elif amount and amount > 0 and spent >= 0.9 * amount:
                            row["status"] = "warn"
                            budget_status = worst_status(budget_status, WARN)
                            reasons.append(f"Budget {name} is near its limit: {spent} / {amount}.")
                        else:
                            row["status"] = "ok"
                    budget_rows.append(row)
                if not spend_known:
                    budget_status = worst_status(budget_status, WARN)
                statuses.append(budget_status)
                budget_info = {
                    "status": budget_status.lower() if budget_status != PASS else "ok",
                    "budgets": budget_rows,
                    "billing_account": billing_account,
                }

    # APIs to enable: list only. Never enable.
    needed: list[str] = []
    for step in parsed.steps:
        for api in _apis_for_step(step):
            if api not in needed:
                needed.append(api)
    enabled_payload = questions.ask(_services_command(project), keep=True)
    if enabled_payload.ok:
        try:
            enabled = _enabled_services(_parse_json(enabled_payload.stdout))
        except json.JSONDecodeError:
            enabled = set()
            reasons.append("Enabled-services list did not return JSON; reporting every needed API.")
            apis_needed = list(needed)
        else:
            apis_needed = [api for api in needed if api not in enabled]
    else:
        apis_needed = list(needed)
        reasons.append(
            "Could not list enabled APIs; reporting every API the plan needs. The guard does not enable APIs."
        )

    # PAID steps
    for step in parsed.steps:
        if _is_paid(step):
            paid_steps.append(
                {
                    "id": step.id,
                    "action": step.action,
                    "note": _paid_note(step.action),
                    "approved": step.id in parsed.approved or step.action in parsed.approved,
                }
            )
        if _is_destructive(step):
            statuses.append(WARN)
            reasons.append(
                f"Step {step.id} ({step.action}) is destructive and needs explicit approval."
            )
    if paid_steps:
        statuses.append(WARN)
        reasons.append(
            "PAID steps: "
            + "; ".join(f"{p['id']} {p['action']}: {p['note']}" for p in paid_steps)
        )

    # Quota
    quota_rows.extend(_check_quotas(parsed, project, questions))
    for row in quota_rows:
        if row.get("status") == "block":
            statuses.append(BLOCK)
            reasons.append(row.get("reason") or "Quota exceeded.")
        elif row.get("status") == "warn":
            statuses.append(WARN)
            reasons.append(row.get("reason") or "Quota is close to the limit.")
        elif row.get("status") == "unknown":
            reasons.append(row.get("reason") or "Quota is unknown.")

    report = GuardReport(
        status=worst_status(*statuses),
        reasons=reasons,
        apis_to_enable=apis_needed,
        paid_steps=paid_steps,
        quota=quota_rows,
        budget=budget_info,
        project=project,
        details={"plan_hash": parsed.plan_hash(), "create_resources": parsed.create_resources},
    )
    return redact(report.to_dict())


_VMS = {"compute.create_vm", "compute_engine.create_vm"}
_NETWORK_PARTS = {
    "vpc.create_network", "compute.create_network", "vpc.create_subnet", "compute.create_subnet",
    "vpc.create_firewall_rule", "compute.create_firewall_rule",
}


def _region_command(project: str, region: str) -> list[str]:
    """Raises ValidationError for a region that can't be one."""
    validate.check("location", region)
    return _command(project, "compute", "regions", "describe", region)


def _machine_command(project: str, machine_type: str, zone: str) -> list[str]:
    validate.check("location", zone)
    validate.check("resource", machine_type)
    return _command(project, "compute", "machine-types", "describe", machine_type, f"--zone={zone}")


def _project_command(project: str) -> list[str]:
    return _command(project, "compute", "project-info", "describe")


def _quota_commands(plan: Plan, project: str) -> list[list[str]]:
    """What _check_quotas will ask. One that is missing here only costs time, because it is asked there."""
    commands: list[list[str]] = []
    vms = [step for step in plan.steps if step.action in _VMS]
    for step in vms:
        if zone := _zone_of(plan, step):
            try:
                commands.append(_machine_command(project, _machine_type(step), zone))
            except ValidationError:
                pass
        if region := _region_of(plan, step):
            try:
                commands.append(_region_command(project, region))
            except ValidationError:
                pass
    shared_cpus = any(COMPUTE_CPU_METRIC_BY_FAMILY.get(_family_of(_machine_type(step))) == "CPUS" for step in vms)
    if shared_cpus or any(step.action in _NETWORK_PARTS for step in plan.steps):
        commands.append(_project_command(project))
    return commands


def _account(auth: runner.RunResult) -> str:
    """The login gcloud uses, or "" when that is not clear."""
    try:
        rows = _parse_json(auth.stdout) if auth.ok else None
        return str(rows[0]["account"]) if rows and len(rows) == 1 else ""
    except (json.JSONDecodeError, KeyError, TypeError):
        return ""


def _check_quotas(plan: Plan, project: str, questions: checks.Questions) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    vm_steps = [s for s in plan.steps if s.action in _VMS]
    net_steps = [s for s in plan.steps if s.action in {"vpc.create_network", "compute.create_network"}]
    subnet_steps = [s for s in plan.steps if s.action in {"vpc.create_subnet", "compute.create_subnet"}]
    fw_steps = [s for s in plan.steps if s.action in {"vpc.create_firewall_rule", "compute.create_firewall_rule"}]

    region_cache: dict[str, dict[str, dict[str, float]] | None] = {}
    project_quotas: dict[str, dict[str, float]] | None = None

    def load_region(region: str) -> dict[str, dict[str, float]] | None:
        if region in region_cache:
            return region_cache[region]
        try:
            command = _region_command(project, region)
        except ValidationError:
            region_cache[region] = None
            return None
        result = questions.ask(command)
        if not result.ok:
            region_cache[region] = None
            return None
        try:
            payload = _parse_json(result.stdout) or {}
        except json.JSONDecodeError:
            region_cache[region] = None
            return None
        region_cache[region] = _quota_index(payload.get("quotas") if isinstance(payload, dict) else None)
        return region_cache[region]

    def load_project_quotas() -> dict[str, dict[str, float]] | None:
        nonlocal project_quotas
        if project_quotas is not None:
            return project_quotas
        result = questions.ask(_project_command(project))
        if not result.ok:
            return None
        try:
            payload = _parse_json(result.stdout) or {}
        except json.JSONDecodeError:
            return None
        project_quotas = _quota_index(payload.get("quotas") if isinstance(payload, dict) else None)
        return project_quotas

    planned_by_region: dict[str, dict[str, float]] = {}
    global_cpus = 0.0
    for step in vm_steps:
        region = _region_of(plan, step)
        machine = _machine_type(step)
        family = _family_of(machine)
        metric = COMPUTE_CPU_METRIC_BY_FAMILY.get(family)
        zone = _zone_of(plan, step)
        cpus = _guest_cpus(project, machine, zone, questions)
        bucket = planned_by_region.setdefault(region or "unknown", {"INSTANCES": 0.0})
        bucket["INSTANCES"] = bucket.get("INSTANCES", 0.0) + 1
        if metric and cpus is not None:
            bucket[metric] = bucket.get(metric, 0.0) + cpus
            if metric == "CPUS":
                global_cpus += cpus
        else:
            rows.append(
                {
                    "service": "compute.googleapis.com",
                    "metric": metric or "CPUS",
                    "location": region,
                    "planned": cpus,
                    "status": "unknown",
                    "reason": (
                        f"Cannot map CPU quota for machine type {machine} on step {step.id}."
                    ),
                }
            )

    for region, planned in planned_by_region.items():
        if not region or region == "unknown":
            rows.append(
                {
                    "service": "compute.googleapis.com",
                    "metric": "INSTANCES",
                    "location": region,
                    "status": "unknown",
                    "reason": "VM step has no region or zone, so regional quota cannot be read.",
                }
            )
            continue
        found = load_region(region)
        for metric, amount in planned.items():
            row = _quota_verdict(metric, region, amount, None if found is None else found.get(metric))
            row["service"] = "compute.googleapis.com"
            rows.append(row)

    if global_cpus:
        found = load_project_quotas()
        metric = "CPUS_ALL_REGIONS"
        if found is not None and metric in found:
            row = _quota_verdict(metric, "global", global_cpus, found.get(metric))
            row["service"] = "compute.googleapis.com"
            rows.append(row)

    global_needed = {
        "NETWORKS": float(len(net_steps)),
        "SUBNETWORKS": float(len(subnet_steps)),
        "FIREWALLS": float(len(fw_steps)),
    }
    if any(global_needed.values()):
        found = load_project_quotas()
        for metric, amount in global_needed.items():
            if not amount:
                continue
            row = _quota_verdict(metric, "global", amount, None if found is None else found.get(metric))
            row["service"] = "compute.googleapis.com"
            rows.append(row)

    mapped_actions = {
        "compute.create_vm",
        "compute_engine.create_vm",
        "vpc.create_network",
        "compute.create_network",
        "vpc.create_subnet",
        "compute.create_subnet",
        "vpc.create_firewall_rule",
        "compute.create_firewall_rule",
        "storage.create_bucket",
    }
    for step in plan.steps:
        if step.action in mapped_actions:
            if step.action == "storage.create_bucket":
                rows.append(
                    {
                        "service": "storage.googleapis.com",
                        "metric": "buckets",
                        "location": "global",
                        "planned": 1,
                        "status": "ok",
                        "reason": (
                            "Cloud Storage documents no per-project bucket-count limit. "
                            "See https://cloud.google.com/storage/quotas."
                        ),
                    }
                )
            continue
        if step.action.split(".")[-1].startswith(("delete", "get", "list", "start", "stop")):
            continue
        rows.append(
            {
                "service": _service_of(step.action),
                "action": step.action,
                "status": "unknown",
                "reason": (
                    f"No verified live quota metric mapping for {step.action}; reporting unknown."
                ),
            }
        )
    return rows


def _guest_cpus(project: str, machine_type: str, zone: str, questions: checks.Questions) -> float | None:
    documented = {
        "e2-micro": 2.0,
        "e2-small": 2.0,
        "e2-medium": 2.0,
        "f1-micro": 1.0,
        "g1-small": 1.0,
    }
    if zone:
        try:
            command = _machine_command(project, machine_type, zone)
        except ValidationError:
            return documented.get(machine_type)
        result = questions.ask(command)
        if result.ok:
            try:
                payload = _parse_json(result.stdout) or {}
            except json.JSONDecodeError:
                payload = {}
            guest = payload.get("guestCpus") if isinstance(payload, dict) else None
            try:
                if guest is not None:
                    return float(guest)
            except (TypeError, ValueError):
                pass
    if machine_type in documented:
        return documented[machine_type]
    match = re.search(r"-(?:standard|highmem|highcpu)-(\d+)$", machine_type)
    if match:
        return float(match.group(1))
    return None


def check_budget(project_id: str, billing_account_id: str = "") -> dict[str, Any]:
    """Read-only budget check. Never creates a budget."""
    plan = {
        "project": project_id,
        "create_resources": False,
        "steps": [],
    }
    report = check_plan(plan)
    if billing_account_id:
        report.setdefault("details", {})["requested_billing_account"] = billing_account_id
    return report


def fetch_budget_list(billing_account_id: str, project_id: str = "") -> dict[str, Any]:
    """Read-only list of budgets. Never creates a budget."""
    account = billing_account_id
    if account.startswith("billingAccounts/"):
        account = account.split("/", 1)[1]
    if not BILLING_ACCOUNT_RE.fullmatch(account):
        return {"status": BLOCK, "message": f"Invalid billing account id: {billing_account_id!r}"}
    project = project_id or google_code.default_project()
    if project:
        try:
            validate.check("project", project)
        except ValidationError as exc:
            return {"status": BLOCK, "message": str(exc)}
        result = _gcloud(project, ["billing", "budgets", "list", f"--billing-account={account}"])
    else:
        result = runner.run_gcloud(
            [
                "billing",
                "budgets",
                "list",
                f"--billing-account={account}",
                "--quiet",
                "--format=json",
            ]
        )
    if not result.ok:
        return {
            "status": BLOCK,
            "message": (result.stderr or result.stdout).strip()[:300] or "Failed to list budgets.",
        }
    try:
        budgets = _parse_json(result.stdout) or []
    except json.JSONDecodeError:
        return {"status": BLOCK, "message": "Budget list did not return JSON."}
    out: dict[str, Any] = {}
    if isinstance(budgets, list):
        for budget in budgets:
            if not isinstance(budget, dict):
                continue
            name = str(budget.get("displayName") or budget.get("name") or "unnamed")
            out[name] = {
                "amount": _budget_amount(budget),
                "spent": _budget_spend(budget),
            }
    return {"status": PASS, "budgets": out}


def check_quota(project_id: str, planned_usage: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read-only quota check for a planned-usage map. Unmapped metrics are unknown."""
    try:
        validate.check("project", project_id)
    except ValidationError as exc:
        return {"status": BLOCK, "message": str(exc), "quota": []}

    planned_usage = planned_usage or {}
    rows: list[dict[str, Any]] = []
    statuses = [PASS]
    for service, region_map in planned_usage.items():
        if not isinstance(region_map, dict):
            rows.append(
                {
                    "service": service,
                    "status": "unknown",
                    "reason": "planned usage is not a region map",
                }
            )
            continue
        for region, metrics in region_map.items():
            if not isinstance(metrics, dict):
                continue
            found = None
            if service in {"compute.googleapis.com", "compute"} and region not in {"global", ""}:
                try:
                    validate.check("location", str(region))
                except ValidationError:
                    found = None
                else:
                    result = _gcloud(project_id, ["compute", "regions", "describe", str(region)])
                    if result.ok:
                        try:
                            payload = _parse_json(result.stdout) or {}
                        except json.JSONDecodeError:
                            payload = {}
                        found = _quota_index(payload.get("quotas") if isinstance(payload, dict) else None)
            elif service in {"compute.googleapis.com", "compute"}:
                result = _gcloud(project_id, ["compute", "project-info", "describe"])
                if result.ok:
                    try:
                        payload = _parse_json(result.stdout) or {}
                    except json.JSONDecodeError:
                        payload = {}
                    found = _quota_index(payload.get("quotas") if isinstance(payload, dict) else None)
            for metric, planned in metrics.items():
                metric_name = str(metric).upper()
                known = {
                    "CPUS",
                    "INSTANCES",
                    "N2_CPUS",
                    "N2D_CPUS",
                    "NETWORKS",
                    "SUBNETWORKS",
                    "FIREWALLS",
                    "CPUS_ALL_REGIONS",
                    "IN_USE_ADDRESSES",
                    "DISKS_TOTAL_GB",
                }
                try:
                    amount = float(planned)
                except (TypeError, ValueError):
                    rows.append(
                        {
                            "service": service,
                            "metric": metric_name,
                            "status": "unknown",
                            "reason": f"planned value for {metric} is not a number",
                        }
                    )
                    continue
                if metric_name not in known or found is None:
                    rows.append(
                        {
                            "service": service,
                            "metric": metric_name,
                            "location": region,
                            "planned": amount,
                            "status": "unknown",
                            "reason": f"No verified live quota mapping for {service} {metric_name}.",
                        }
                    )
                    continue
                row = _quota_verdict(metric_name, str(region), amount, found.get(metric_name))
                row["service"] = service
                rows.append(row)
                if row["status"] == "block":
                    statuses.append(BLOCK)
                elif row["status"] == "warn":
                    statuses.append(WARN)
    return {
        "status": worst_status(*statuses),
        "quota": rows,
        "message": "; ".join(r.get("reason", "") for r in rows if r.get("reason")),
    }


def enable_service_api(project_id: str, service_name: str) -> dict[str, Any]:
    """The guard is read-only. API enabling belongs to the worker."""
    return {
        "status": BLOCK,
        "message": (
            "The guard is read-only and does not enable APIs. "
            f"Requested {service_name} on {project_id}. The worker enables APIs on real creates."
        ),
        "apis_to_enable": [service_name] if service_name else [],
    }
