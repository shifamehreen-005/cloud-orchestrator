"""Markdown templates for the single-voice chat.

Question cards, plan cards, progress lines, results cards, and error
explanations. User-visible text never includes agent names, raw JSON, or
secret values. Console links follow official Google Cloud console URL
patterns and always carry the project id.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import quote

from orchestrator_core import built, notes as result_notes
from orchestrator_core.built import already_gone
from orchestrator_core.costs import cost_line, removes, tier, tier_label
from orchestrator_core.plain_words import message_note, purpose, type_name
from orchestrator_core.plan_facts import facts
from orchestrator_core.results import redact
from orchestrator_core.secrecy import for_people

CONSOLE = "https://console.cloud.google.com"
MAX_QUESTIONS = 3

# Official console entry points, checked against Google Cloud docs:
# Storage: https://cloud.google.com/storage/docs/request-endpoints
# Pub/Sub topics: https://cloud.google.com/pubsub/docs/publish-receive-messages-console
# Pub/Sub create: https://cloud.google.com/pubsub/docs/create-topic
# Firestore: https://cloud.google.com/firestore/docs/manage-databases
# Secret Manager: https://cloud.google.com/secret-manager/docs/view-secret-details
# IAM service accounts: https://cloud.google.com/iam/docs/service-accounts-create
# Monitoring dashboards: https://cloud.google.com/monitoring/charts/dashboards
# BigQuery: https://cloud.google.com/bigquery/docs/tables
# Compute: https://cloud.google.com/compute/docs/instances/create-start-instance
# Cloud SQL: https://cloud.google.com/sql/docs/mysql/create-instance
# Cloud Run: https://cloud.google.com/run/docs/managing/services
# Artifact Registry: https://cloud.google.com/artifact-registry/docs/repositories/create-repos
# Logging sinks: https://cloud.google.com/logging/docs/export/configure_export_v2
# VPC: https://cloud.google.com/vpc/docs/create-modify-vpc-networks
# GKE: https://cloud.google.com/kubernetes-engine/docs/how-to/creating-an-autopilot-cluster

_AGENT_NAME_RE = re.compile(
    r"\b(planner_agent|guard_agent(?:_v1)?|worker_hub_agent|planner|guard|worker|"
    r"orchestrator|sub-?agent|agenttool)\b",
    re.I,
)
_JSONISH_RE = re.compile(r"(\{\s*\"|\[\s*\{|\"needs_clarification\"|\"tool_calls\")")

_QUESTION_TOPICS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("region", ("region", "location", "zone")),
    ("prefix", ("prefix")),
    ("password", ("password", "secret")),
    ("project", ("project",)),
    ("approval", ("approv",)),
)

def _project_q(project: str) -> str:
    project = (project or "").strip()
    if not project:
        return ""
    return f"?project={quote(project, safe='')}"


def _seg(value: str) -> str:
    return quote(str(value or ""), safe="-_.~")


def console_url(
    action: str,
    resource: str = "",
    project: str = "",
    params: Mapping[str, Any] | None = None,
    region: str = "",
) -> str:
    """Build a Google Cloud console URL from the action, resource, and project."""
    params = dict(params or {})
    service = (action or "").split(".", 1)[0]
    name = str(resource or "")
    q = _project_q(project)
    zone = str(params.get("zone") or "")
    location = str(params.get("location") or params.get("region") or region or "")

    if service == "storage":
        bucket = str(params.get("bucket") or params.get("bucket_name") or name)
        if bucket:
            return f"{CONSOLE}/storage/browser/{_seg(bucket)}{q}"
        return f"{CONSOLE}/storage/browser{q}"
    if service == "pubsub":
        if "subscription" in (action or "") or params.get("subscription"):
            sub = str(params.get("subscription") or name)
            if sub:
                return f"{CONSOLE}/cloudpubsub/subscription/detail/{_seg(sub)}{q}"
            return f"{CONSOLE}/cloudpubsub/subscription/list{q}"
        topic = str(params.get("topic") or name)
        if topic:
            return f"{CONSOLE}/cloudpubsub/topic/detail/{_seg(topic)}{q}"
        return f"{CONSOLE}/cloudpubsub/topicList{q}"
    if service == "firestore":
        db = str(params.get("database") or params.get("database_id") or name or "(default)")
        db_path = "-default-" if db == "(default)" else _seg(db)
        return f"{CONSOLE}/firestore/databases/{db_path}/data{q}"
    if service in {"secret_manager", "secretmanager", "secret"}:
        secret = str(params.get("secret_id") or name)
        if secret:
            return f"{CONSOLE}/security/secret-manager/secret/{_seg(secret)}/versions{q}"
        return f"{CONSOLE}/security/secret-manager{q}"
    if action == "iam.grant_role":
        return f"{CONSOLE}/iam-admin/iam{q}"  # Who has access.
    if service == "iam":
        return f"{CONSOLE}/iam-admin/serviceaccounts{q}"
    if service in {"monitoring", "cloudmonitoring"}:
        return f"{CONSOLE}/monitoring/dashboards{q}"
    if service == "bigquery":
        dataset = str(params.get("dataset") or params.get("dataset_id") or "")
        table = str(params.get("table") or params.get("table_id") or "")
        if dataset and table:
            return (
                f"{CONSOLE}/bigquery?p={quote(project, safe='')}&d={_seg(dataset)}"
                f"&t={_seg(table)}&page=table"
            )
        if dataset:
            return f"{CONSOLE}/bigquery?p={quote(project, safe='')}&d={_seg(dataset)}&page=dataset"
        return f"{CONSOLE}/bigquery{q}"
    if service == "compute":
        instance = str(params.get("instance") or name)
        if instance and zone:
            return (
                f"{CONSOLE}/compute/instancesDetail/zones/{_seg(zone)}"
                f"/instances/{_seg(instance)}{q}"
            )
        return f"{CONSOLE}/compute/instances{q}"
    if service in {"cloud_sql", "cloudsql", "sql"}:
        instance = str(params.get("instance") or name)
        if instance:
            return f"{CONSOLE}/sql/instances/{_seg(instance)}/overview{q}"
        return f"{CONSOLE}/sql/instances{q}"
    if service in {"cloud_run", "cloudrun", "run"}:
        service_name = str(params.get("service") or name)
        run_region = location or "us-central1"
        if service_name:
            return f"{CONSOLE}/run/detail/{_seg(run_region)}/{_seg(service_name)}/metrics{q}"
        return f"{CONSOLE}/run/services{q}"
    if service in {"artifacts", "artifactregistry", "cloudbuild"}:
        repo = str(params.get("repository") or name)
        if repo and location:
            return (
                f"{CONSOLE}/artifacts/docker/{quote(project, safe='')}/{_seg(location)}"
                f"/{_seg(repo)}{q}"
            )
        return f"{CONSOLE}/artifacts{q}"
    if service == "logging":
        return f"{CONSOLE}/logs/router{q}"
    if service == "vpc":
        network = str(params.get("network") or name)
        if network:
            return f"{CONSOLE}/networking/networks/details/{_seg(network)}{q}"
        return f"{CONSOLE}/networking/networks/list{q}"
    if service == "gke":
        cluster = str(params.get("cluster_name") or name)
        if cluster and location:
            return (
                f"{CONSOLE}/kubernetes/clusters/details/{_seg(location)}/{_seg(cluster)}"
                f"/details{q}"
            )
        return f"{CONSOLE}/kubernetes/list{q}"
    if service in {"vertex", "vertex_ai"}:
        return f"{CONSOLE}/vertex-ai{q}"
    if service == "dataflow":
        return f"{CONSOLE}/dataflow/jobs{q}"
    if service == "dataproc":
        return f"{CONSOLE}/dataproc/clusters{q}"
    if service in {"clouddeploy", "deploy"}:
        return f"{CONSOLE}/deploy/delivery-pipelines{q}"
    return f"{CONSOLE}/home/dashboard{q}"


def status_label(status: str) -> str:
    return {
        "created": "created",
        "exists_owned": "already yours",
        "updated": "updated",
        "deleted": "deleted",
        "ok": "ok",
        "failed": "failed",
        "not_supported": "not supported",
        "needs_approval": "needs approval",
        "planned": "planned",
    }.get(str(status or "").lower(), str(status or "unknown"))


def conversation_blob(state: Any) -> str:
    if state is None:
        return ""
    getter = getattr(state, "get", None)
    if not callable(getter):
        return ""
    parts = [str(getter("original_user_request") or "")]
    for item in list(getter("conversation") or []):
        parts.append(str(item))
    for item in list(getter("user_answers") or []):
        parts.append(str(item))
    return "\n".join(p for p in parts if p)


def _topic_of(question: str) -> str:
    # A resource name such as `demo-project-files` does not make it a question about the project.
    lowered = re.sub(r"`[^`]*`", " ", question or "").lower()
    for topic, needles in _QUESTION_TOPICS:
        if any(n in lowered for n in needles):
            return topic
    return ""


def _already_answered(topic: str, conversation: str) -> bool:
    text = conversation or ""
    lowered = text.lower()
    if topic == "region":
        return bool(re.search(r"\b[a-z]+-[a-z0-9]+[0-9]\b", lowered))
    if topic == "prefix":
        return bool(re.search(r"\bprefix\b", lowered))
    if topic == "password":
        return redact(text) != text
    if topic == "project":
        return bool(re.search(r"\bproject\s+[a-z][a-z0-9-]{4,28}[a-z0-9]\b", lowered))
    return False


def select_questions(
    questions: Sequence[str],
    conversation: str = "",
    limit: int = MAX_QUESTIONS,
) -> list[str]:
    """Keep at most `limit` questions and drop ones the user already answered."""
    kept: list[str] = []
    seen: set[str] = set()
    for raw in questions or []:
        question = str(raw or "").strip()
        if not question or question in seen:
            continue
        topic = _topic_of(question)
        corrects = re.search(r"\bnot valid\b|\bno longer have\b", question)
        if topic and topic != "approval" and not corrects and _already_answered(topic, conversation):
            continue
        seen.add(question)
        kept.append(question)
        if len(kept) >= limit:
            break
    return kept


def question_card(
    questions: Sequence[str],
    conversation: str = "",
) -> str:
    chosen = select_questions(questions, conversation)
    if not chosen:
        chosen = ["What else should I know before I plan this?"]
    if len(chosen) == 1:
        return chosen[0]
    lines = [
        "### A few questions",
        "",
        "Please answer these in one reply:",
        "",
    ]
    for index, question in enumerate(chosen, start=1):
        lines.append(f"{index}. {question}")
    return "\n".join(lines)


def _step_rows(plan: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(plan, Mapping):
        return []
    rows = []
    for step in plan.get("steps") or []:
        if isinstance(step, Mapping):
            rows.append(dict(step))
    return rows


def resource_from_step(step: Mapping[str, Any]) -> str:
    params = step.get("params") or {}
    if not isinstance(params, Mapping):
        params = {}
    # The most specific name first: a subscription step also carries its topic.
    for key in (
        "subscription",
        "secret_id",
        "account_id",
        "display_name",
        "topic",
        "table",
        "dataset",
        "database",
        "bucket",
        "bucket_name",
        "instance",
        "service",
        "repository",
        "subnet",
        "connector",
        "network",
        "sink",
        "release",
        "cluster",
        "cluster_name",
        "role",
        "job_name",
        "endpoint",
        "pipeline",
        "name",
    ):
        value = params.get(key)
        if value:
            return str(value)
    return str(step.get("action") or "")


def location_line(region: str) -> str:
    return f"Location: {region} (you can change it)"


def plan_card(
    plan: Mapping[str, Any] | None,
    *,
    agree: str = "",
    offers: Sequence[str] | None = None,
    notes: Sequence[str] | None = None,
    warnings: Sequence[str] | None = None,
) -> str:
    plan = plan or {}
    project = str(plan.get("project") or "")
    region = str(plan.get("region") or "")
    steps = _step_rows(plan)
    lines = [
        "### Plan",
        "",
        f"Project: `{project}`",
    ]
    if region:
        lines += ["", location_line(region)]
    lines += [
        "",
        "| Piece | Name | What it is for | Cost |",
        "| --- | --- | --- | --- |",
    ]
    details = []
    for step in steps:
        action = str(step.get("action") or "")
        resource = resource_from_step(step)
        said = facts(action, step.get("params"), resource)
        if said:
            details.append(f"- {type_name(action)}{f' `{resource}`' if resource != action else ''}: {' '.join(said)}")
        label = resource or type_name(action)
        lines.append(f"| {type_name(action)} | `{label}` | {purpose(action)} | {_cost_cell(action)} |")
    lines.append("")
    if details:
        lines += ["**Check these details**", "", *details, ""]
    for warning in warnings or []:
        lines += ["**Warning:** " + str(warning), ""]
    for note in [cost_line(steps), message_note([s.get("action") for s in steps]), *(notes or [])]:
        if not note:
            continue
        lines += [str(note), ""]
    for offer in offers or []:
        lines.append(str(offer))
    if offers:
        lines.append("")
    status = "This is a plan only. Nothing has been created yet."
    lines.append(f"{status} {agree}".strip())
    return "\n".join(lines)


def _cost_cell(action: str) -> str:
    return "–" if removes(action) else tier_label(tier(action))


def progress_line(building: str, built: int = 0, total: int = 0) -> str:
    """How a build went. `building` is running, not_saved or done. A plan that waits for a yes has no such line."""
    last = {
        "running": f"Building ({built}/{total}) …" if total else "Building …",
        "not_saved": password_not_saved(),
    }.get(building, "Done ✓")
    return f"Progress: Planning ✓ → Checking ✓ → {last}"


_ON_A_BUCKET = {"storage.create_bucket", "storage.set_lifecycle_rule", "storage.set_public_read"}


def next_steps(
    results: Sequence[Mapping[str, Any]],
) -> list[str]:
    steps: list[str] = []
    # Only what is there now, and finished, can be tried out.
    results = [r for r in built.there(built.after([], results or [])) if not built.left_behind(r)]
    bucket = ""
    topic = ""
    dashboard = ""
    for item in results:
        action = str(item.get("action") or "")
        resource = str(item.get("resource") or "")
        if action in _ON_A_BUCKET and resource:
            bucket = resource
        if action == "pubsub.create_topic" and resource:
            topic = resource
        if action == "monitoring.create_dashboard" and resource:
            dashboard = resource
    if bucket:
        steps.append(f"Upload a test photo with: `gcloud storage cp ./photo.jpg gs://{bucket}/`")
    if topic:
        steps.append(f"Send a test message with: `gcloud pubsub topics publish {topic} --message=hello`")
    if dashboard:
        steps.append(f"Open the `{dashboard}` status page from the console link above.")
    if not steps:
        if results:
            steps.append("Open each console link and confirm the resource is there.")
        steps.append("Tell me if you want to add or remove anything.")
    return steps[:3]


def _step_of(item: Mapping[str, Any], plan: Mapping[str, Any] | None) -> dict[str, Any]:
    """The plan step behind a result. Two buckets must not share one link."""
    action = str(item.get("action") or "")
    resource = str(item.get("resource") or "")
    same = [step for step in _step_rows(plan) if str(step.get("action") or "") == action]
    for step in same:
        if resource and resource_from_step(step) == resource:
            return step
    return same[0] if len(same) == 1 else {}


def check_it_card(
    results: Sequence[Mapping[str, Any]],
    plan: Mapping[str, Any] | None = None,
) -> str:
    """Console links for pieces that really exist now, or "" when there are none."""
    plan = plan or {}
    lines = []
    for item in results or []:
        details = item.get("details")
        if isinstance(details, Mapping) and details.get("dry_run"):
            continue
        if str(item.get("status") or "") not in {"created", "exists_owned", "updated", "ok"} or already_gone(item):
            continue
        action = str(item.get("action") or "")
        step = _step_of(item, plan)
        resource = str(item.get("resource") or "") or (resource_from_step(step) if step else "")
        params = step.get("params")
        url = console_url(
            action,
            resource,
            str(plan.get("project") or ""),
            params if isinstance(params, Mapping) else {},
            str(plan.get("region") or ""),
        )
        lines.append(f"- {type_name(action)} `{resource or action}`: [open]({url})")
    if not lines:
        return ""
    return "\n".join(["Check it in your Google Cloud:", "", *lines])


def password_not_saved() -> str:
    return "Your new password was not saved"


def results_card(
    results: Sequence[Mapping[str, Any]],
    *,
    plan: Mapping[str, Any] | None = None,
    success: bool = True,
) -> str:
    plan = plan or {}
    project = str(plan.get("project") or "")
    region = str(plan.get("region") or "")
    title = "### Results"
    if not success:
        title = "### Results (not finished)"
    unsaved = any(built.outcome(item) == "not_saved" for item in results or [])
    lines = [
        title,
        "",
        *([f"**{password_not_saved()}.**", ""] if unsaved else []),
        *([f"Location: {region}", ""] if region else []),
        "| Resource | What it is for | Console | Cost | Status |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in results or []:
        action = str(item.get("action") or "")
        resource = str(item.get("resource") or "")
        step = _step_of(item, plan)
        params = step.get("params")
        url = console_url(action, resource, project, params if isinstance(params, Mapping) else {}, region)
        label = resource or type_name(action)
        link = f"[open]({url})"
        became = built.outcome(item)
        gone = became in {"removed", "gone"}
        status = {
            "gone": "already gone",
            "asked": "asked for, not finished",
            "not_saved": "already there",
            "partly": "partly set up, and it can cost money",
            "unsure": "not sure it was made, check Google Cloud",
        }.get(became) or status_label(str(item.get("status") or ""))
        if said := result_notes.note(item, project):
            status += ". " + said.replace("|", "/")  # A bar would start a new cell.
        lines.append(f"| `{label}` | {purpose(action)} | {'–' if gone else link} | {_cost_cell(action)} | {status} |")
    lines.append("")
    lines.append("**Next steps**")
    lines.append("")
    for index, step in enumerate(next_steps(results), start=1):
        lines.append(f"{index}. {step}")
    return "\n".join(lines)


def error_card(
    problem: str,
    suggestion: str = "",
) -> str:
    problem = str(redact(problem or "")).strip() or "Something went wrong."
    if not suggestion:
        suggestion = "Rephrase the request or answer the missing detail, then send it again."
    return "\n".join(
        [
            "### Could not finish",
            "",
            problem,
            "",
            f"**Try this:** {suggestion}",
        ]
    )


def sanitize_user_text(text: str, secrets: Iterable[str] = ()) -> str:
    """Redact secrets. Leave Markdown intact."""
    return str(for_people(text or "", secrets))


def looks_internal(text: str) -> bool:
    sample = text or ""
    if _JSONISH_RE.search(sample):
        return True
    if _AGENT_NAME_RE.search(sample):
        return True
    return False
