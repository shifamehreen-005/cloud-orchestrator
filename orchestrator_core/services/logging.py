"""Cloud Logging sink actions.

Uses gcloud only. Does not enable APIs and does not grant IAM: after a sink
is created, the writer identity still needs destination access.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import compare, different
from orchestrator_core.validate import ValidationError

_SINK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_LOG_BUCKET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_SYSTEM_LOG_BUCKETS = frozenset({"_Default", "_Required"})
_RESERVED_SINKS = frozenset({"_Default", "_Required"})
_MAX_FILTER = 20_000
_MAX_DESCRIPTION = 8_000

_DEST_ROLES: dict[str, tuple[str, ...]] = {
    "storage": ("roles/logging.logWriter", "roles/storage.objectCreator"),
    "bigquery": ("roles/logging.logWriter", "roles/bigquery.dataEditor"),
    "pubsub": ("roles/logging.logWriter", "roles/pubsub.publisher"),
    "logging_bucket": ("roles/logging.logWriter", "roles/logging.bucketWriter"),
    "project": ("roles/logging.logWriter",),
}

_APIS = ("logging.googleapis.com",)
_DOCS_CREATE = (
    "https://cloud.google.com/sdk/gcloud/reference/logging/sinks/create",
    "https://cloud.google.com/logging/docs/export/configure_export_v2",
)
_DOCS_LIST = ("https://cloud.google.com/sdk/gcloud/reference/logging/sinks/list",)
_DOCS_DELETE = (
    "https://cloud.google.com/sdk/gcloud/reference/logging/sinks/delete",
    "https://cloud.google.com/logging/docs/export/configure_export_v2",
)
_DOCS_DESCRIBE = ("https://cloud.google.com/sdk/gcloud/reference/logging/sinks/describe",)


class CreateSink(BaseModel):
    sink: str
    dest_type: Literal["storage", "bigquery", "pubsub", "logging_bucket", "project"]
    dest_id: str = ""
    dest_project: str = ""
    dest_location: str = "global"
    log_filter: str = ""
    description: str = ""
    use_partitioned_tables: bool = False


class ListSinks(BaseModel):
    """List every sink in the current project. No extra parameters."""


class DeleteSink(BaseModel):
    sink: str


def _fail(action_name: str, resource: str, message: str, details: dict[str, Any] | None = None) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, message[:500], details or {})


def _check_text(label: str, value: str, max_len: int) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"invalid {label}: {value!r}")
    if "\x00" in value or "\n" in value or "\r" in value:
        raise ValidationError(f"{label} cannot contain control characters")
    if len(value) > max_len:
        raise ValidationError(f"{label} is longer than {max_len} characters")
    return value


def _check_sink_name(name: str) -> str:
    if not isinstance(name, str) or not _SINK_NAME.fullmatch(name):
        raise ValidationError(f"invalid logging sink name: {name!r}")
    if name in _RESERVED_SINKS:
        raise ValidationError(f"reserved logging sink name: {name!r}")
    return name


def _check_log_bucket(bucket_id: str) -> str:
    if bucket_id in _SYSTEM_LOG_BUCKETS:
        return bucket_id
    if not isinstance(bucket_id, str) or not _LOG_BUCKET.fullmatch(bucket_id):
        raise ValidationError(f"invalid logging bucket name: {bucket_id!r}")
    return bucket_id


def _project_flag(ctx: RunContext) -> str:
    validate.check("project", ctx.project)
    return f"--project={ctx.project}"


def _destination(p: CreateSink, ctx: RunContext) -> tuple[str, str]:
    dest_project = p.dest_project or ctx.project
    validate.check("project", dest_project)
    if p.use_partitioned_tables and p.dest_type != "bigquery":
        raise ValidationError("use_partitioned_tables is only valid for a BigQuery destination")
    if p.dest_type == "storage":
        validate.check("bucket", p.dest_id)
        return f"storage.googleapis.com/{p.dest_id}", dest_project
    if p.dest_type == "bigquery":
        validate.check("bq_id", p.dest_id)
        return f"bigquery.googleapis.com/projects/{dest_project}/datasets/{p.dest_id}", dest_project
    if p.dest_type == "pubsub":
        validate.check("pubsub_id", p.dest_id)
        return f"pubsub.googleapis.com/projects/{dest_project}/topics/{p.dest_id}", dest_project
    if p.dest_type == "logging_bucket":
        _check_log_bucket(p.dest_id)
        validate.check("location", p.dest_location)
        return (
            f"logging.googleapis.com/projects/{dest_project}/locations/{p.dest_location}/buckets/{p.dest_id}",
            dest_project,
        )
    if p.dest_type == "project":
        if p.dest_id:
            raise ValidationError("dest_id must be empty when dest_type is project")
        return f"logging.googleapis.com/projects/{dest_project}", dest_project
    raise ValidationError(f"unsupported dest_type: {p.dest_type!r}")


def _parse_json(text: str) -> Any:
    blob = (text or "").strip()
    if not blob:
        return None
    return json.loads(blob)


def _describe_cmd(sink: str, ctx: RunContext) -> list[str]:
    return ["logging", "sinks", "describe", sink, _project_flag(ctx), "--quiet", "--format=json"]


def _describe(sink: str, ctx: RunContext) -> tuple[dict[str, Any] | None, str]:
    result = runner.run_gcloud(_describe_cmd(sink, ctx))
    if not result.ok:
        return None, (result.stderr or result.stdout).strip()[:500]
    try:
        data = _parse_json(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"describe returned invalid JSON: {exc}"
    if not isinstance(data, dict):
        return None, "describe returned no sink object"
    return data, ""


def _writer_identity(info: dict[str, Any] | None) -> str:
    if not info:
        return ""
    value = info.get("writerIdentity") or info.get("writer_identity") or ""
    return str(value) if value else ""


def _iam_offer(
    dest_type: str,
    dest_project: str,
    destination: str,
    writer_identity: str,
    sink_project: str,
) -> dict[str, Any]:
    same_project_bucket = (
        dest_type == "logging_bucket" and dest_project == sink_project and not writer_identity
    )
    needed = not same_project_bucket
    if dest_type == "logging_bucket" and dest_project != sink_project:
        needed = True
    roles = list(_DEST_ROLES.get(dest_type, ()))
    offer: dict[str, Any] = {
        "needed": needed,
        "writer_identity": writer_identity,
        "destination": destination,
        "dest_project": dest_project,
        "roles": roles if needed else [],
        "suggested_action": "iam.grant_role" if needed else "",
    }
    return offer


def _iam_message(offer: dict[str, Any]) -> str:
    if not offer.get("needed"):
        return (
            "This sink writes to a log bucket in the same project, so no extra "
            "destination IAM grant is required."
        )
    identity = offer.get("writer_identity") or "(writer identity not returned yet)"
    roles = ", ".join(offer.get("roles") or [])
    dest_project = offer.get("dest_project") or ""
    return (
        f"The sink writer identity {identity} needs access to write to "
        f"{offer.get('destination')}. Offer an IAM step such as iam.grant_role "
        f"for member {identity} on project {dest_project} with {roles}. "
        "Logs will not export until that grant exists. This action does not grant IAM."
    )


def _already_exists_text(result: runner.RunResult) -> bool:
    blob = f"{result.stderr}\n{result.stdout}".lower()
    return any(token in blob for token in ("already exists", "alreadyexists", "already_exists", "error 409"))


def _not_found_text(text: str) -> bool:
    blob = (text or "").lower()
    return any(token in blob for token in ("not found", "not_found", "error 404", "was not found"))


def _sink_details(info: dict[str, Any] | None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    details: dict[str, Any] = {}
    if info:
        for key in ("name", "destination", "filter", "description", "disabled", "writerIdentity"):
            if key in info:
                details[key] = info[key]
    if extra:
        details.update(extra)
    return details


@action(
    "logging.create_sink",
    params=CreateSink,
    summary="Create a Cloud Logging sink that routes matching logs to an existing destination",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=True,
    docs=_DOCS_CREATE + _DOCS_DESCRIBE,
)
def create_sink(p: CreateSink, ctx: RunContext) -> ActionResult:
    try:
        sink = _check_sink_name(p.sink)
        _check_text("log_filter", p.log_filter, _MAX_FILTER)
        _check_text("description", p.description, _MAX_DESCRIPTION)
        destination, dest_project = _destination(p, ctx)
        project_flag = _project_flag(ctx)
    except ValidationError as exc:
        return _fail("logging.create_sink", p.sink, str(exc))

    cmd = ["logging", "sinks", "create", sink, destination, project_flag, "--quiet", "--format=json"]
    if p.log_filter:
        cmd.append(f"--log-filter={p.log_filter}")
    if p.description:
        cmd.append(f"--description={p.description}")
    if p.use_partitioned_tables:
        cmd.append("--use-partitioned-tables")

    created = runner.run_gcloud(cmd)
    info, describe_err = _describe(sink, ctx)

    if created.ok:
        writer = _writer_identity(info)
        offer = _iam_offer(p.dest_type, dest_project, destination, writer, ctx.project)
        message = "Created logging sink. " + _iam_message(offer)
        if info is None and describe_err:
            message += f" Could not describe the sink afterwards: {describe_err}"
        return ActionResult(
            "logging.create_sink",
            Status.CREATED,
            sink,
            message[:500],
            _sink_details(info, {"destination": destination, "iam": offer}),
        )

    if info is not None:
        existing_dest = str(info.get("destination") or "")
        if info.get("disabled"):
            return different("logging.create_sink", sink, "this sink is turned off", "Turn it on in the Log Router, or use another name.")
        writer = _writer_identity(info)
        offer = _iam_offer(p.dest_type, dest_project, existing_dest or destination, writer, ctx.project)
        checks = [
            ("its destination", existing_dest or None, destination),
            # Google leaves the filter out when there is none.
            ("its filter", str(info.get("filter") or "") if existing_dest else None, p.log_filter),
        ]
        return compare(
            "logging.create_sink",
            sink,
            checks,
            "Sink already exists in this project. " + _iam_message(offer),
            "",
            _sink_details(info, {"destination": existing_dest or destination, "iam": offer}),
        )

    err = (created.stderr or created.stdout).strip()[:500]
    if _already_exists_text(created):
        err = (
            f"Create reported that sink {sink} already exists, but describe failed: "
            f"{describe_err or err}"
        )
    return _fail("logging.create_sink", sink, err)


@action(
    "logging.list_sinks",
    params=ListSinks,
    summary="List Cloud Logging sinks in the current project",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    docs=_DOCS_LIST,
)
def list_sinks(p: ListSinks, ctx: RunContext) -> ActionResult:
    try:
        project_flag = _project_flag(ctx)
    except ValidationError as exc:
        return _fail("logging.list_sinks", ctx.project, str(exc))

    result = runner.run_gcloud(
        ["logging", "sinks", "list", project_flag, "--quiet", "--format=json"]
    )
    if not result.ok:
        return _fail("logging.list_sinks", ctx.project, (result.stderr or result.stdout).strip()[:500])
    try:
        data = _parse_json(result.stdout)
    except json.JSONDecodeError as exc:
        return _fail("logging.list_sinks", ctx.project, f"list returned invalid JSON: {exc}")
    if data is None:
        data = []
    if not isinstance(data, list):
        return _fail("logging.list_sinks", ctx.project, "list returned JSON that is not an array")

    sinks = []
    iam_notes = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        destination = str(item.get("destination") or "")
        writer = _writer_identity(item)
        sinks.append(
            {
                "name": name,
                "destination": destination,
                "filter": item.get("filter", ""),
                "writerIdentity": writer,
            }
        )
        if writer:
            iam_notes.append(f"{name}: writer identity {writer} needs destination access")

    message = f"Listed {len(sinks)} logging sink(s)."
    if iam_notes:
        message += " Offer an IAM step for: " + "; ".join(iam_notes)
    return ActionResult(
        "logging.list_sinks",
        Status.OK,
        ctx.project,
        message[:500],
        {"sinks": sinks, "count": len(sinks)},
    )


@action(
    "logging.delete_sink",
    params=DeleteSink,
    summary="Delete a Cloud Logging sink",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    destructive=True,
    docs=_DOCS_DELETE + _DOCS_DESCRIBE,
)
def delete_sink(p: DeleteSink, ctx: RunContext) -> ActionResult:
    try:
        sink = _check_sink_name(p.sink)
        project_flag = _project_flag(ctx)
    except ValidationError as exc:
        return _fail("logging.delete_sink", p.sink, str(exc))

    result = runner.run_gcloud(["logging", "sinks", "delete", sink, project_flag, "--quiet"])
    if result.ok:
        return ActionResult("logging.delete_sink", Status.DELETED, sink, "Deleted logging sink.")

    info, describe_err = _describe(sink, ctx)
    if info is None and (_not_found_text(result.stderr) or _not_found_text(describe_err)):
        return ActionResult(
            "logging.delete_sink",
            Status.DELETED,
            sink,
            "Sink was already absent.",
        )
    return _fail("logging.delete_sink", sink, (result.stderr or result.stdout).strip()[:500])
