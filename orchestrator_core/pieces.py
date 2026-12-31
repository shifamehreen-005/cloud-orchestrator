"""How to mark, find, check and remove each kind of piece we can make. Clean-up knows nothing else.

A name and a time prove nothing: somebody can delete our piece and make their own under the same name.
So each piece gets a proof that belongs to that one piece alone, and clean-up compares it with the
live piece right before the delete. There are three kinds:

- a mark: a random value we put on the piece (a label, a file's metadata, a log export's description),
- Google's own id, which Google never uses twice, read from the answer to our create,
- the name itself, where Google makes the name up.

Commands and flags are checked by scripts/check_commands.py. `gcloud monitoring policies` came in gcloud 549, so with
an older one an alert can't be made or looked at, and clean-up leaves it to you. Fields checked in Google's references:
labels https://cloud.google.com/resource-manager/docs/labels-overview,
service account uniqueId https://cloud.google.com/iam/docs/reference/rest/v1/projects.serviceAccounts,
Compute ids https://cloud.google.com/compute/docs/reference/rest/v1/networks and .../v1/instances,
Cloud Run metadata.uid https://cloud.google.com/run/docs/reference/rest/v1/ObjectMeta,
Firestore uid and etag https://cloud.google.com/firestore/docs/reference/rest/v1/projects.databases,
file generations https://cloud.google.com/storage/docs/request-preconditions,
Cloud SQL userLabels https://cloud.google.com/sql/docs/mysql/admin-api/rest/v1/instances,
bq labels https://cloud.google.com/bigquery/docs/reference/bq-cli-reference#bq_mk,
deployed model ids https://cloud.google.com/vertex-ai/docs/reference/rest/v1/projects.locations.endpoints/deployModel.
"""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional

from orchestrator_core.registry import RunContext
from orchestrator_core.results import ActionResult

Where = dict[str, str]
MARK = "cloud-orchestrator-id"
_PLACES = ("region", "location")
_FULL_NAME = re.compile(r"projects/[^/]+/(?:dashboards|alertPolicies)/[^/]+")
_WRITTEN = re.compile(rf"{MARK}=([0-9a-f]+)")


@dataclass(frozen=True)
class Kind:
    keys: tuple[str, ...] = ()  # The parameters that name it.
    delete: str = ""  # Our action that removes it. "" means by hand, or together with `parent`.
    look: Optional[Callable[[Where], list[str]]] = None  # A read-only command that shows it.
    # How it is proved ours. With none of these, clean-up never deletes it.
    flags: tuple[str, ...] = ()  # Added to the create command. {mark} becomes the mark.
    mark: str = ""  # Where Google shows the mark.
    tag: Optional[Callable[[Where], list[str]]] = None  # Puts the mark on right after, where create can't.
    uid: str = ""  # Where Google shows its own id.
    itself: Optional[Callable[[Mapping[str, Any], Where], bool]] = None  # The name is Google's id.
    guard: tuple[str, str] = ("", "")  # A flag for the delete, and the field it takes: "only this one".
    # Names only Google knows: from the create command's answer, and from our action's result.
    answer: Optional[Callable[[Mapping[str, Any]], Where]] = None
    named: Optional[Callable[[Any, ActionResult], Where]] = None
    called: str = ""  # The parameter people know it by, when the step is named after something else.
    parent: str = ""  # What holds it.
    goes_along: bool = False  # Removing its parent removes it, though it has a delete of its own.
    over: Optional[Callable[[Mapping[str, Any]], bool]] = None  # There, but finished.
    absent: Optional[Callable[[Mapping[str, Any], Where], bool]] = None  # What holds it is there, and it is not.
    strangers: Optional[Callable[[Mapping[str, Any]], set[str]]] = None  # What it holds, by id.
    later: bool = False  # Google finishes it in the background, so for a while nobody can see it.
    untouched: Optional[Callable[[Mapping[str, Any]], bool]] = None  # Asked only when its create had no clear end.


def _gcloud(*words: str) -> Callable[[Where], list[str]]:
    """The command, with {names} filled in. Each word stays one argument."""
    return lambda where: ["gcloud", *(re.sub(r"\{(\w+)\}", lambda m: where[m.group(1)], word) for word in words)]


def _bq(what: str, name: str) -> Callable[[Where], list[str]]:
    return lambda where: ["bq", "show", *([what] if what else []), name.format(**where)]


def _last(value: Any) -> str:
    return str(value or "").rstrip("/").rsplit("/", 1)[-1]


def _full_name(key: str) -> Callable[[Any, ActionResult], Where]:
    """The id at the end. Google writes the project as a number there, so the full name can't be used."""
    return lambda _params, result: {key: _last(result.resource)} if _FULL_NAME.fullmatch(result.resource) else {}


def _answered(key: str, *fields: str) -> Callable[[Mapping[str, Any]], Where]:
    """The id at the end of the name in the answer to our create."""
    def read(answer: Mapping[str, Any]) -> Where:
        name = next((_last(answer[f]) for f in fields if isinstance(answer.get(f), str) and answer[f]), "")
        return {key: name} if name else {}
    return read


def _file(params: Any, result: ActionResult) -> Where:
    start = f"gs://{params.bucket}/"
    return {"bucket": params.bucket, "file": result.resource.removeprefix(start)} if result.resource.startswith(start) else {}


def _job(_params: Any, result: ActionResult) -> Where:
    job = str(result.details.get("job_id") or "")
    return {"job_id": job, "region": str(result.details.get("region") or "")} if job else {}


def _endpoint(_params: Any, result: ActionResult) -> Where:
    """Only an endpoint we made. The model may have gone onto one that was there before."""
    made = result.details.get("made_endpoint") and result.details.get("endpoint_id")
    return {"endpoint": str(made)} if made else {}


def _model(_params: Any, result: ActionResult) -> Where:
    return {"model": str(result.details["model_id"])} if result.details.get("model_id") else {}


def _deployed(now: Mapping[str, Any]) -> set[str]:
    rows = now.get("deployedModels")
    return {str(row.get("id") or "") for row in rows if isinstance(row, Mapping)} if isinstance(rows, list) else set()


_DONE = {"DONE", "FAILED", "CANCELLED", "UPDATED", "DRAINED"}
_LABEL = (f"--labels={MARK}={{mark}}",)
_BQ_LABEL = (f"--label={MARK}:{{mark}}",)
_ENDPOINT = _gcloud("ai", "endpoints", "describe", "{endpoint}", "--region={region}")

KINDS: dict[str, Kind] = {
    "artifacts.create_repo": Kind(
        ("repository", "location"), "artifacts.delete_repo", later=True, flags=_LABEL, mark="labels",
        look=_gcloud("artifacts", "repositories", "describe", "{repository}", "--location={location}")),
    "artifacts.build_image": Kind(("repository", "location", "image"), parent="artifacts.create_repo"),
    "bigquery.create_dataset": Kind(
        ("dataset",), "bigquery.delete_dataset", look=_bq("--dataset", "{project}:{dataset}"), flags=_BQ_LABEL, mark="labels"),
    "bigquery.create_table": Kind(
        ("dataset", "table"), "bigquery.delete_table", parent="bigquery.create_dataset",
        look=_bq("", "{project}:{dataset}.{table}"), flags=_BQ_LABEL, mark="labels"),
    "cloud_deploy.promote_release": Kind(),
    # `run deploy` also changes a service that is there. A fresh one is at its first generation.
    "cloud_run.deploy_service": Kind(
        ("service", "region"), "cloud_run.delete_service", later=True, flags=_LABEL, mark="metadata.labels", uid="metadata.uid",
        look=_gcloud("run", "services", "describe", "{service}", "--region={region}"),
        untouched=lambda now: str(_field(now, "metadata.generation")) == "1"),
    # gcloud can't label a server, so the handler does it with the Admin API, right after the create.
    "cloud_sql.create_instance": Kind(
        ("instance",), "cloud_sql.delete_instance", later=True, look=_gcloud("sql", "instances", "describe", "{instance}"), mark="settings.userLabels"),
    "cloud_sql.create_database": Kind(("instance", "database"), parent="cloud_sql.create_instance"),
    "cloud_sql.create_user": Kind(("instance", "username", "host"), parent="cloud_sql.create_instance"),
    "compute.create_vm": Kind(
        ("instance", "zone"), "compute.delete_vm", later=True, flags=_LABEL, mark="labels", uid="id",
        look=_gcloud("compute", "instances", "describe", "{instance}", "--zone={zone}")),
    "compute.snapshot_disk": Kind(("snapshot",), later=True, look=_gcloud("compute", "snapshots", "describe", "{snapshot}")),
    "dataflow.launch_flex_template": Kind(
        (), "dataflow.cancel_job", later=True, named=_job, look=_gcloud("dataflow", "jobs", "describe", "{job_id}", "--region={region}"),
        itself=lambda now, where: now.get("id") == where["job_id"],
        over=lambda now: str(now.get("currentState") or now.get("state")).upper().replace("JOB_STATE_", "") in _DONE),
    "dataproc.submit_pyspark_batch": Kind(("batch", "region")),
    "firestore.create_db": Kind(
        ("database",), "firestore.delete_db", later=True, look=_gcloud("firestore", "databases", "describe", "--database={database}"),
        uid="uid", guard=("--etag", "etag")),
    "firestore.seed_docs": Kind(("database", "collection"), parent="firestore.create_db"),
    "firestore.export_gcs": Kind(),
    "gke.create_autopilot_cluster": Kind(
        ("cluster", "region"), "gke.delete_cluster", later=True, flags=_LABEL, mark="resourceLabels",
        look=_gcloud("container", "clusters", "describe", "{cluster}", "--region={region}")),
    "gke.helm_install": Kind(("cluster", "region", "release", "namespace"), parent="gke.create_autopilot_cluster"),
    "iam.create_sa": Kind(
        ("account_id",), "iam.delete_sa", uid="uniqueId",
        look=_gcloud("iam", "service-accounts", "describe", "{account_id}@{project}.iam.gserviceaccount.com")),
    "logging.create_sink": Kind(
        ("sink",), "logging.delete_sink", look=_gcloud("logging", "sinks", "describe", "{sink}"),
        flags=(f"--description={MARK}={{mark}}",), mark="description"),
    "monitoring.create_dashboard": Kind(
        (), "monitoring.delete_dashboard", named=_full_name("dashboard_id"), answer=_answered("dashboard_id", "name"),
        look=_gcloud("monitoring", "dashboards", "describe", "{dashboard_id}"),
        itself=lambda now, where: _last(now.get("name")) == where["dashboard_id"]),
    "monitoring.create_alert": Kind(
        (), "monitoring.delete_alert", named=_full_name("policy"), answer=_answered("policy", "name"),
        look=_gcloud("monitoring", "policies", "describe", "{policy}"),
        itself=lambda now, where: _last(now.get("name")) == where["policy"]),
    "pubsub.create_topic": Kind(
        ("topic",), "pubsub.delete_topic", look=_gcloud("pubsub", "topics", "describe", "{topic}"), flags=_LABEL, mark="labels"),
    "pubsub.create_subscription": Kind(
        ("subscription", "topic"), "pubsub.delete_subscription", flags=_LABEL, mark="labels",
        look=_gcloud("pubsub", "subscriptions", "describe", "{subscription}")),
    "secret_manager.create_secret": Kind(
        ("secret_id",), "secret_manager.delete_secret", look=_gcloud("secrets", "describe", "{secret_id}"),
        flags=_LABEL, mark="labels", guard=("--etag", "etag")),
    "secret_manager.add_version": Kind(("secret_id",), parent="secret_manager.create_secret", answer=_answered("version", "name")),
    "storage.create_bucket": Kind(
        ("bucket",), "storage.delete_bucket", look=_gcloud("storage", "buckets", "describe", "gs://{bucket}"), mark="labels",
        tag=_gcloud("storage", "buckets", "update", "gs://{bucket}", f"--update-labels={MARK}={{mark}}")),
    "storage.upload_blob": Kind(
        (), "storage.delete_file", named=_file, parent="storage.create_bucket", mark="custom_fields", uid="generation",
        flags=(f"--custom-metadata={MARK}={{mark}}", "--if-generation-match=0"), guard=("--if-generation-match", "generation"),
        look=_gcloud("storage", "objects", "describe", "gs://{bucket}/{file}")),
    "vertex.batch_predict": Kind(),
    "vertex.train_custom": Kind(),
    # One step of vertex.deploy_endpoint can make three things. Each is listed on its own.
    "vertex.upload_model": Kind(
        ("region",), "vertex.delete_model", later=True, named=_model, answer=_answered("model", "model", "name"), called="model_display_name",
        flags=_LABEL, mark="labels", look=_gcloud("ai", "models", "describe", "{model}", "--region={region}")),
    "vertex.deploy_endpoint": Kind(
        ("region",), "vertex.delete_endpoint", later=True, named=_endpoint, answer=_answered("endpoint", "name"), look=_ENDPOINT,
        itself=lambda now, where: _last(now.get("name")) == where["endpoint"], strangers=_deployed),
    "vertex.deploy_model": Kind(
        ("region",), "vertex.undeploy_model", later=True, parent="vertex.deploy_endpoint", goes_along=True, called="model_display_name",
        flags=("--deployed-model-id={mark}",), look=_ENDPOINT,
        itself=lambda now, where: where["deployed_model"] in _deployed(now),
        absent=lambda now, where: where["deployed_model"] not in _deployed(now)),
    "vpc.create_network": Kind(
        ("network",), "vpc.delete_network", later=True, look=_gcloud("compute", "networks", "describe", "{network}"), uid="id"),
    "vpc.create_subnet": Kind(
        ("subnet", "region"), "vpc.delete_subnet", later=True, uid="id",
        look=_gcloud("compute", "networks", "subnets", "describe", "{subnet}", "--region={region}")),
    "vpc.create_firewall_rule": Kind(
        ("name",), "vpc.delete_firewall_rule", later=True, uid="id", look=_gcloud("compute", "firewall-rules", "describe", "{name}")),
    # Google shows no id for a connector and it takes no label, so nothing can prove that it is ours.
    "vpc.create_serverless_connector": Kind(
        ("connector", "region"), "vpc.delete_serverless_connector", later=True,
        look=_gcloud("compute", "networks", "vpc-access", "connectors", "describe", "{connector}", "--region={region}")),
}

# What an action's step can make, when that is not one piece named after the action.
PARTS: dict[str, tuple[str, ...]] = {
    "vertex.deploy_endpoint": ("vertex.upload_model", "vertex.deploy_endpoint", "vertex.deploy_model"),
}
# The command that makes each piece.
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
    "secret_manager.add_version": ("gcloud", "secrets", "versions", "add"),
    "storage.create_bucket": ("gcloud", "storage", "buckets", "create"),
    "storage.upload_blob": ("gcloud", "storage", "cp"),
    "vertex.train_custom": ("gcloud", "ai", "custom-jobs", "create"),
    "vertex.upload_model": ("gcloud", "ai", "models", "upload"),
    "vertex.deploy_endpoint": ("gcloud", "ai", "endpoints", "create"),
    "vertex.deploy_model": ("gcloud", "ai", "endpoints", "deploy-model"),
    "vpc.create_network": ("gcloud", "compute", "networks", "create"),
    "vpc.create_subnet": ("gcloud", "compute", "networks", "subnets", "create"),
    "vpc.create_firewall_rule": ("gcloud", "compute", "firewall-rules", "create"),
    "vpc.create_serverless_connector": ("gcloud", "compute", "networks", "vpc-access", "connectors", "create"),
}
# These use Google's Python client, and call runner.starting() right before it.
BY_CLIENT = {"cloud_sql.create_user", "firestore.seed_docs", "vertex.batch_predict"}
# These commands also change a piece that is already there. Then nothing new is made, and nothing is marked.
CHANGES_TOO = {"cloud_run.deploy_service"}


def _field(now: Any, path: str) -> Any:
    for key in path.split("."):
        now = now.get(key) if isinstance(now, Mapping) else None
    return now


def _words(args: Iterable[str]) -> tuple[str, ...]:
    return tuple(word for word in args if not word.startswith("-"))


def makes(action: str, args: list[str]) -> str:
    """The kind of piece this command of the step makes, or ""."""
    words = _words(args)
    return next((kind for kind in PARTS.get(action, (action,)) if kind in MAKING and words[: len(MAKING[kind])] == MAKING[kind]), "")


def new_mark(kind: str) -> str:
    # Vertex wants at most ten digits: https://cloud.google.com/vertex-ai/docs/reference/rest/v1/DeployedModel
    return str(10**9 + secrets.randbelow(9 * 10**9)) if kind == "vertex.deploy_model" else secrets.token_hex(16)


def marked(kind: str, args: list[str], mark: str) -> list[str]:
    """The create command with the mark on it, and an answer we can read where we need Google's id."""
    known = KINDS[kind]
    flags = [flag.replace("{mark}", mark) for flag in known.flags]
    args = list(args)
    if kind == "logging.create_sink":  # The text people wrote stays in front.
        for i, word in enumerate(args):
            if word.startswith("--description="):
                args[i], flags = f"{word} ({flags[0].partition('=')[2]})", []
    if (known.uid or known.answer) and args[0] == "gcloud" and not any(word.startswith("--format") for word in args):
        flags.append("--format=json")
    at = 1 + args.index("mk") if args[0] == "bq" else len(args)  # bq wants its flags before the name.
    return [*args[:at], *flags, *args[at:]]


def says_mark(kind: str, now: Mapping[str, Any]) -> str:
    """The mark on the live piece, or ""."""
    value = _field(now, KINDS[kind].mark) if KINDS[kind].mark else None
    if isinstance(value, Mapping):
        return str(value.get(MARK) or "")
    found = _WRITTEN.search(value) if isinstance(value, str) else None
    return found[1] if found else ""


def says_uid(kind: str, now: Any) -> str:
    """Google's own id in this answer, or "". Some commands answer with a list of one."""
    if isinstance(now, list) and len(now) == 1:
        now = now[0]
    value = _field(now, KINDS[kind].uid) if KINDS[kind].uid else None
    return str(value) if isinstance(value, (str, int)) and str(value) else ""


def can_prove(kind: str, spot: Where, proof: Mapping[str, str]) -> bool:
    """True when clean-up has something to compare with the live piece."""
    known = KINDS.get(kind, Kind())
    return bool(known.delete and (proof or known.itself) and look_command(kind, spot, "x"))


def proved(kind: str, spot: Where, proof: Mapping[str, str], now: Mapping[str, Any]) -> bool:
    """True when the live piece is the very one we made. Google's id decides when we have it."""
    known = KINDS[kind]
    if known.itself:
        return known.itself(now, spot)
    if proof.get("id"):
        return says_uid(kind, now) == proof["id"]
    return bool(proof.get("mark")) and says_mark(kind, now) == proof["mark"]


def where(kind: str, params: Any, ctx: RunContext, result: Optional[ActionResult] = None, args: Iterable[str] = ()) -> Where:
    """The names that find this piece again, as far as they are known by now."""
    known = KINDS.get(kind, Kind())
    found = {key: str(getattr(params, key, "") or "") for key in known.keys}
    if kind == "vertex.deploy_model":
        words = _words(args)
        found["endpoint"] = words[4] if len(words) > 4 else ""
        found["deployed_model"] = next((a.partition("=")[2] for a in args if a.startswith("--deployed-model-id=")), "")
    if kind == "storage.upload_blob" and args:
        start = f"gs://{params.bucket}/"
        found = {"bucket": params.bucket, "file": next((a.removeprefix(start) for a in args if a.startswith(start)), "")}
    if result is not None and known.named:
        found.update(known.named(params, result))
    return {key: value or (ctx.region or "us-central1" if key in _PLACES else "") for key, value in found.items()}


def delete_params(kind: str, spot: Where) -> dict[str, str]:
    """What to give the delete action so that it takes this piece and nothing else."""
    from orchestrator_core.registry import get

    found = get(KINDS.get(kind, Kind()).delete)
    return {key: value for key, value in spot.items() if found and key in found.params.model_fields}


def look_command(kind: str, spot: Where, project: str) -> Optional[list[str]]:
    known = KINDS.get(kind, Kind())
    if known.look is None:
        return None
    try:
        tool, *rest = known.look({**spot, "project": project})
    except KeyError:
        return None  # Google never told us its name.
    if tool == "bq":
        return [tool, f"--project_id={project}", "--quiet", "--headless", "--format=json", *rest]
    return [tool, *rest, f"--project={project}", "--quiet", "--format=json"]


def parsed(text: str) -> Any:
    try:
        return json.loads(text or "")
    except ValueError:
        return None
