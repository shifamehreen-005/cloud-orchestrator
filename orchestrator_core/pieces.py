"""How to find, check and remove each kind of piece we can make. Clean-up knows nothing else.

`look` commands only read. Flags checked with `gcloud ... --help` and the bq reference
(https://cloud.google.com/bigquery/docs/reference/bq-cli-reference#bq_show).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from orchestrator_core.registry import RunContext
from orchestrator_core.results import ActionResult
from orchestrator_core.runner import Ran, RunResult

Where = dict[str, str]
_PLACES = ("region", "location")
_FULL_NAME = re.compile(r"projects/[^/]+/(?:dashboards|alertPolicies)/[^/]+")


@dataclass(frozen=True)
class Kind:
    keys: tuple[str, ...] = ()  # The parameters that name it.
    delete: str = ""  # Our action that removes it. "" means by hand, or together with `parent`.
    delete_as: Mapping[str, str] = field(default_factory=dict)  # Where the delete action uses another word.
    look: Optional[Callable[[Where], list[str]]] = None  # A read-only command that shows it.
    made: str = ""  # Where Google's answer keeps the time it was made. "" when Google does not say.
    same: Optional[Callable[[Mapping[str, Any], Where], bool]] = None
    parent: str = ""  # The action that makes what holds it.
    named: Optional[Callable[[Any, ActionResult], Where]] = None  # For names only Google knows.
    over: Optional[Callable[[Mapping[str, Any]], bool]] = None  # There, but finished.


def _gcloud(*words: str) -> Callable[[Where], list[str]]:
    """The command, with {names} filled in. Each word stays one argument."""
    return lambda where: ["gcloud", *(re.sub(r"\{(\w+)\}", lambda m: where[m.group(1)], word) for word in words)]


def _bq(what: str, name: str) -> Callable[[Where], list[str]]:
    return lambda where: ["bq", "show", what, name.format(**where)]


def _last(value: Any) -> str:
    return str(value or "").rstrip("/").rsplit("/", 1)[-1]


def _full_name(key: str) -> Callable[[Any, ActionResult], Where]:
    """The id at the end. Google writes the project as a number there, so the full name can't be used."""
    return lambda _params, result: {key: _last(result.resource)} if _FULL_NAME.fullmatch(result.resource) else {}


def _file(params: Any, result: ActionResult) -> Where:
    start = f"gs://{params.bucket}/"
    return {"bucket": params.bucket, "file": result.resource.removeprefix(start)} if result.resource.startswith(start) else {}


def _job(_params: Any, result: ActionResult) -> Where:
    job = str(result.details.get("job_id") or "")
    return {"job_id": job, "region": str(result.details.get("region") or "")} if job else {}


def _endpoint(params: Any, result: ActionResult) -> Where:
    """Only an endpoint we made. The model may have gone onto one that was there before."""
    made = result.details.get("made_endpoint") and result.details.get("endpoint_id")
    return {"endpoint": str(made), "region": params.region} if made else {}


def _on_network(now: Mapping[str, Any], where: Where) -> bool:
    return _last(now.get("network")) == where["network"]


_DONE = {"DONE", "FAILED", "CANCELLED", "UPDATED", "DRAINED"}

KINDS: dict[str, Kind] = {
    "artifacts.create_repo": Kind(
        ("repository", "location"), "artifacts.delete_repo", made="createTime",
        look=_gcloud("artifacts", "repositories", "describe", "{repository}", "--location={location}")),
    "artifacts.build_image": Kind(("repository", "location", "image"), parent="artifacts.create_repo"),
    "bigquery.create_dataset": Kind(
        ("dataset",), "bigquery.delete_dataset", look=_bq("--dataset", "{project}:{dataset}"), made="creationTime"),
    "bigquery.create_table": Kind(
        ("dataset", "table"), "bigquery.delete_table", parent="bigquery.create_dataset",
        look=_bq("--table", "{project}:{dataset}.{table}"), made="creationTime"),
    "cloud_deploy.promote_release": Kind(),
    "cloud_run.deploy_service": Kind(
        ("service", "region"), "cloud_run.delete_service", made="metadata.creationTimestamp",
        look=_gcloud("run", "services", "describe", "{service}", "--region={region}")),
    "cloud_sql.create_instance": Kind(
        ("instance",), "cloud_sql.delete_instance", look=_gcloud("sql", "instances", "describe", "{instance}"), made="createTime"),
    "cloud_sql.create_database": Kind(("instance", "database"), parent="cloud_sql.create_instance"),
    "cloud_sql.create_user": Kind(("instance", "username", "host"), parent="cloud_sql.create_instance"),
    "compute.create_vm": Kind(
        ("instance", "zone"), "compute.delete_vm", made="creationTimestamp",
        look=_gcloud("compute", "instances", "describe", "{instance}", "--zone={zone}")),
    "compute.snapshot_disk": Kind(("snapshot",)),
    "dataflow.launch_flex_template": Kind(
        (), "dataflow.cancel_job", named=_job, look=_gcloud("dataflow", "jobs", "describe", "{job_id}", "--region={region}"),
        same=lambda now, where: now.get("id") == where["job_id"],
        over=lambda now: str(now.get("currentState") or now.get("state")).upper().replace("JOB_STATE_", "") in _DONE),
    "dataproc.submit_pyspark_batch": Kind(("batch", "region")),
    "firestore.create_db": Kind(
        ("database",), "firestore.delete_db", look=_gcloud("firestore", "databases", "describe", "--database={database}"), made="createTime"),
    "firestore.seed_docs": Kind(("database", "collection"), parent="firestore.create_db"),
    "firestore.export_gcs": Kind(),
    "gke.create_autopilot_cluster": Kind(
        ("cluster", "region"), "gke.delete_cluster", made="createTime",
        look=_gcloud("container", "clusters", "describe", "{cluster}", "--region={region}")),
    "gke.helm_install": Kind(("cluster", "region", "release", "namespace"), parent="gke.create_autopilot_cluster"),
    "iam.create_sa": Kind(
        ("account_id",), "iam.delete_sa",
        look=_gcloud("iam", "service-accounts", "describe", "{account_id}@{project}.iam.gserviceaccount.com"),
        same=lambda now, where: now.get("email") == f"{where['account_id']}@{where['project']}.iam.gserviceaccount.com"),
    "logging.create_sink": Kind(
        ("sink",), "logging.delete_sink", look=_gcloud("logging", "sinks", "describe", "{sink}"), made="createTime"),
    "monitoring.create_dashboard": Kind(
        (), "monitoring.delete_dashboard", named=_full_name("dashboard_id"),
        look=_gcloud("monitoring", "dashboards", "describe", "{dashboard_id}"),
        same=lambda now, where: _last(now.get("name")) == where["dashboard_id"]),
    "monitoring.create_alert": Kind(
        (), "monitoring.delete_alert", named=_full_name("policy"),
        look=_gcloud("monitoring", "policies", "describe", "{policy}"),
        same=lambda now, where: _last(now.get("name")) == where["policy"]),
    "pubsub.create_topic": Kind(
        ("topic",), "pubsub.delete_topic", look=_gcloud("pubsub", "topics", "describe", "{topic}"),
        same=lambda now, where: now.get("name") == f"projects/{where['project']}/topics/{where['topic']}"),
    "pubsub.create_subscription": Kind(
        ("subscription", "topic"), "pubsub.delete_subscription", look=_gcloud("pubsub", "subscriptions", "describe", "{subscription}"),
        same=lambda now, where: now.get("name") == f"projects/{where['project']}/subscriptions/{where['subscription']}"
        and _last(now.get("topic")) in (where["topic"], "_deleted-topic_")),
    "secret_manager.create_secret": Kind(
        ("secret_id",), "secret_manager.delete_secret", look=_gcloud("secrets", "describe", "{secret_id}"), made="createTime"),
    "storage.create_bucket": Kind(
        ("bucket",), "storage.delete_bucket", look=_gcloud("storage", "buckets", "describe", "gs://{bucket}"), made="creation_time"),
    "storage.upload_blob": Kind(
        (), "storage.delete_file", named=_file, parent="storage.create_bucket",
        look=_gcloud("storage", "objects", "describe", "gs://{bucket}/{file}"), made="creation_time"),
    "vertex.batch_predict": Kind(),
    "vertex.train_custom": Kind(),
    "vertex.deploy_endpoint": Kind(
        (), "vertex.delete_endpoint", named=_endpoint, made="createTime",
        look=_gcloud("ai", "endpoints", "describe", "{endpoint}", "--region={region}")),
    "vpc.create_network": Kind(
        ("network",), "vpc.delete_network", look=_gcloud("compute", "networks", "describe", "{network}"), made="creationTimestamp"),
    "vpc.create_subnet": Kind(
        ("subnet", "region"), "vpc.delete_subnet", made="creationTimestamp",
        look=_gcloud("compute", "networks", "subnets", "describe", "{subnet}", "--region={region}")),
    "vpc.create_firewall_rule": Kind(
        ("name",), "vpc.delete_firewall_rule", made="creationTimestamp",
        look=_gcloud("compute", "firewall-rules", "describe", "{name}")),
    "vpc.create_serverless_connector": Kind(
        ("connector", "region", "network"), "vpc.delete_serverless_connector", same=_on_network,
        look=_gcloud("compute", "networks", "vpc-access", "connectors", "describe", "{connector}", "--region={region}")),
}


# The command of each action that makes the piece. An action that uses Google's Python client has none,
# and says in its result when it can't tell what happened.
MAKING: dict[str, tuple[str, ...]] = {
    "artifacts.create_repo": ("gcloud", "artifacts", "repositories", "create"),
    "artifacts.build_image": ("gcloud", "builds", "submit"),
    "bigquery.create_dataset": ("bq", "mk"),
    "bigquery.create_table": ("bq", "mk"),
    "cloud_deploy.promote_release": ("gcloud", "deploy", "releases", "promote"),
    "cloud_run.deploy_service": ("gcloud", "run", "deploy"),
    "cloud_sql.create_instance": ("gcloud", "sql", "instances", "create"),
    "cloud_sql.create_database": ("gcloud", "sql", "databases", "create"),
    "compute.create_vm": ("gcloud", "compute", "instances", "create"),
    "compute.snapshot_disk": ("gcloud", "compute", "disks", "snapshot"),
    "dataflow.launch_flex_template": ("gcloud", "dataflow", "flex-template", "run"),
    "dataproc.submit_pyspark_batch": ("gcloud", "dataproc", "batches", "submit"),
    "firestore.create_db": ("gcloud", "firestore", "databases", "create"),
    "firestore.export_gcs": ("gcloud", "firestore", "export"),
    "gke.create_autopilot_cluster": ("gcloud", "container", "clusters", "create-auto"),
    "gke.helm_install": ("helm", "upgrade"),
    "iam.create_sa": ("gcloud", "iam", "service-accounts", "create"),
    "logging.create_sink": ("gcloud", "logging", "sinks", "create"),
    "monitoring.create_dashboard": ("gcloud", "monitoring", "dashboards", "create"),
    "monitoring.create_alert": ("gcloud", "monitoring", "policies", "create"),
    "pubsub.create_topic": ("gcloud", "pubsub", "topics", "create"),
    "pubsub.create_subscription": ("gcloud", "pubsub", "subscriptions", "create"),
    "secret_manager.create_secret": ("gcloud", "secrets", "create"),
    "storage.create_bucket": ("gcloud", "storage", "buckets", "create"),
    "storage.upload_blob": ("gcloud", "storage", "cp"),
    "vertex.train_custom": ("gcloud", "ai", "custom-jobs", "create"),
    "vertex.deploy_endpoint": ("gcloud", "ai", "endpoints", "create"),  # The part that costs money.
    "vpc.create_network": ("gcloud", "compute", "networks", "create"),
    "vpc.create_subnet": ("gcloud", "compute", "networks", "subnets", "create"),
    "vpc.create_firewall_rule": ("gcloud", "compute", "firewall-rules", "create"),
    "vpc.create_serverless_connector": ("gcloud", "compute", "networks", "vpc-access", "connectors", "create"),
}
# These commands also change a piece that is already there, so their "ok" doesn't mean it is new.
CHANGES_TOO = {"cloud_run.deploy_service", "gke.helm_install", "storage.upload_blob"}

NOT_THERE = re.compile(r"not[ _]found|does not exist|cannot find|\b404\b|matched no (?:objects|urls)", re.I)
CANT_TELL = re.compile(
    r"permission|denied|forbidden|\b40[13]\b|authenticat|credential|active account|log ?in\b|has not been used|disabled|command not found", re.I
)
_CUT_OFF = re.compile(
    r"tim(?:ed|e|ing)[ -]?out|deadline|longer than expected|still (?:running|in progress|being)|connection|unavailable|"
    r"\b50[234]\b|broken pipe|network is unreachable|interrupted|cancelled|canceled", re.I
)
_ALREADY = re.compile(r"already (?:exists|own|in use)|\b409\b|ALREADY_EXISTS", re.I)


def says_not_there(result: RunResult) -> bool:
    text = f"{result.stderr}\n{result.stdout}"
    return not result.ok and bool(NOT_THERE.search(text)) and not CANT_TELL.search(text)


def _words(args: list[str]) -> list[str]:
    return [word for word in args if not word.startswith("-")]


def after_failure(action: str, spot: Where, project: str, ran: list[Ran], still_there: Callable[[], bool]) -> tuple[str, bool]:
    """What a failed step left behind: ("partly" | "unsure" | "", was it surely not there before)."""
    making = MAKING.get(action, ())
    ours = [i for i, one in enumerate(ran) if making and tuple(_words(one.args)[: len(making)]) == making]
    if not ours:
        return "", False
    look = _words(look_command(action, spot, project) or ["?"])
    before = [one.result for one in ran[: ours[0]] if one.result and _words(one.args)[: len(look)] == look]
    if any(seen.ok for seen in before):
        return "", False  # It was there already.
    fresh = any(says_not_there(seen) for seen in before)
    ends = [ran[i].result for i in ours]
    if any(end is not None and end.ok for end in ends):
        return ("partly" if fresh or action not in CHANGES_TOO else "unsure"), fresh
    last = ends[-1]
    text = "" if last is None else f"{last.stderr}\n{last.stdout}"
    if _ALREADY.search(text):
        return "", False
    if last is None or _CUT_OFF.search(text):
        return "unsure", fresh
    # Google said no, but some pieces stay behind half made, such as a server that could not start.
    return ("partly", True) if fresh and still_there() else ("", False)


def made_name(action: str, ran: list[Ran]) -> str:
    """The name Google gave in the answer to our create command, or ""."""
    making = MAKING.get(action, ())
    for one in reversed(ran):
        if making and one.result and one.result.ok and tuple(_words(one.args)[: len(making)]) == making:
            try:
                answer = json.loads(one.result.stdout or "")
            except ValueError:
                return ""
            return str(answer.get("name") or "") if isinstance(answer, dict) else ""
    return ""


def where(action: str, params: Any, ctx: RunContext, result: ActionResult) -> Where:
    """The names that find this piece again. {} when we can't, and then it is removed by hand."""
    kind = KINDS.get(action, Kind())
    found = kind.named(params, result) if kind.named else {key: getattr(params, key, "") for key in kind.keys}
    place = {key: ctx.region or "us-central1" for key in _PLACES if key in found and not found[key]}
    return {key: str(value) for key, value in {**found, **place}.items()}


def delete_params(action: str, spot: Where) -> dict[str, str]:
    """What to give the delete action so that it takes this piece and nothing else."""
    from orchestrator_core.registry import get

    found = get(KINDS.get(action, Kind()).delete)
    return {key: value for key, value in spot.items() if found and key in found.params.model_fields}


def look_command(action: str, spot: Where, project: str) -> Optional[list[str]]:
    kind = KINDS.get(action, Kind())
    if kind.look is None or not spot:
        return None
    tool, *rest = kind.look({**spot, "project": project})
    if tool == "bq":
        return [tool, f"--project_id={project}", "--quiet", "--headless", "--format=json", *rest]
    return [tool, *rest, f"--project={project}", "--quiet", "--format=json"]
