"""Dataflow Flex Template jobs.

Only Google-provided Flex templates are launched. Custom template paths return
NOT_SUPPORTED with the Google bucket pattern and how to pick a provided name.
The worker enables APIs. This plugin never uses a shell, never prints, and
never returns secrets.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from pydantic import BaseModel, Field

from orchestrator_core import google_errors, runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.validate import ValidationError

API = ("dataflow.googleapis.com",)
DEFAULT_TEMPLATE = "PubSub_to_BigQuery_Flex"
DEFAULT_MAX_WORKERS = 2
MAX_MAX_WORKERS = 4

# Google-provided Flex templates live in these buckets.
# https://cloud.google.com/dataflow/docs/guides/templates/provided-templates
_GOOGLE_TEMPLATE_BUCKETS = re.compile(r"^dataflow-templates(?:-[a-z0-9-]+)?$")
_TEMPLATE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*_Flex$")
_TEMPLATE_VERSION = re.compile(r"^(latest|[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{2}_RC[0-9]{2})$")
_PARAM_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_GCS_OBJECT = re.compile(r"^[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+$")

_ACTIVE_STATES = {
    "running",
    "pending",
    "queued",
    "job_state_running",
    "job_state_pending",
    "job_state_queued",
    "job_state_cancelling",
    "cancelling",
}
_TERMINAL_STATES = {
    "done",
    "failed",
    "cancelled",
    "canceled",
    "drained",
    "updated",
    "job_state_done",
    "job_state_failed",
    "job_state_cancelled",
    "job_state_drained",
    "job_state_updated",
}

# The job list does not say which template or settings a job was started with.
_UNSEEN = "No new job was started. I could not check if it uses the same template and settings."

DOCS_FLEX = (
    "https://cloud.google.com/sdk/gcloud/reference/dataflow/flex-template/run",
    "https://cloud.google.com/dataflow/docs/guides/templates/provided-templates",
)
DOCS_LIST = ("https://cloud.google.com/sdk/gcloud/reference/dataflow/jobs/list",)
DOCS_CANCEL = ("https://cloud.google.com/sdk/gcloud/reference/dataflow/jobs/cancel",)
DOCS_DESCRIBE = ("https://cloud.google.com/sdk/gcloud/reference/dataflow/jobs/describe",)


class LaunchFlexTemplate(BaseModel):
    job_name: str = Field(
        ...,
        description="Dataflow job name for a data pipeline or streaming/batch template run",
    )
    template: str = Field(
        default=DEFAULT_TEMPLATE,
        description=(
            "Google-provided Flex template name (for example PubSub_to_BigQuery_Flex) "
            "or its gs://dataflow-templates[-REGION]/VERSION/flex/NAME path"
        ),
    )
    parameters: dict[str, str] = Field(
        default_factory=dict,
        description="Template parameters such as inputTopic and outputTableSpec",
    )
    temp_location: str = Field(
        default="",
        description="Optional gs:// bucket path for Dataflow temp files",
    )
    region: str = ""
    max_workers: int = DEFAULT_MAX_WORKERS


class ListJobs(BaseModel):
    region: str = ""
    status: str = Field(
        default="all",
        description="Dataflow list filter: active, terminated, or all",
    )


class CancelJob(BaseModel):
    job_id: str = Field(default="", description="Dataflow job ID to cancel")
    job_name: str = Field(default="", description="Dataflow job name to cancel")
    region: str = ""


def _clip(text: str) -> str:
    return (text or "").strip()[:500]


def _err(result: runner.RunResult) -> str:
    return _clip(result.stderr or result.stdout)


def _fail(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, _clip(message))


def _unsupported(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.NOT_SUPPORTED, resource, _clip(message))


def _already_exists(text: str) -> bool:
    lowered = text.lower()
    return "already exists" in lowered or "alreadyexists" in lowered.replace("_", "")


def _not_found(text: str) -> bool:
    return google_errors.not_found(text)


def _region(raw: str, ctx: RunContext) -> str:
    return validate.check("location", raw or ctx.region)


def _check_project(ctx: RunContext) -> str:
    return validate.check("project", ctx.project)


def _parse_json(stdout: str) -> Any:
    try:
        return json.loads(stdout or "")
    except json.JSONDecodeError:
        return None


def _as_list(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        return [data]
    return []


def _job_state(row: dict[str, Any]) -> str:
    return str(row.get("state") or row.get("currentState") or "").strip()


def _is_active(state: str) -> bool:
    return state.lower() in _ACTIVE_STATES


def _is_terminal(state: str) -> bool:
    return state.lower() in _TERMINAL_STATES


def _gcs_uri(uri: str, *, what: str) -> str:
    if not isinstance(uri, str) or not uri.startswith("gs://"):
        raise ValidationError(f"invalid {what}: {uri!r} (must start with gs://)")
    rest = uri[5:]
    if "/" not in rest:
        bucket, obj = rest, ""
    else:
        bucket, obj = rest.split("/", 1)
    validate.check("bucket", bucket)
    if obj:
        if ".." in obj or obj.startswith("-") or not _GCS_OBJECT.fullmatch(obj):
            raise ValidationError(f"invalid {what} object path: {uri!r}")
        if any(ch in obj for ch in ("\n", "\x00", "\r", " ")):
            raise ValidationError(f"invalid {what} object path: {uri!r}")
    return uri


def _template_uri(template: str, region: str) -> str:
    value = (template or DEFAULT_TEMPLATE).strip()
    if value.startswith("gs://"):
        uri = _gcs_uri(value, what="template")
        rest = uri[5:]
        bucket, _, path = rest.partition("/")
        if not _GOOGLE_TEMPLATE_BUCKETS.fullmatch(bucket):
            raise _CustomTemplate(uri)
        parts = [p for p in path.split("/") if p]
        if len(parts) != 3 or parts[1] != "flex" or not _TEMPLATE_VERSION.fullmatch(parts[0]):
            raise _CustomTemplate(uri)
        if not _TEMPLATE_NAME.fullmatch(parts[2]):
            raise _CustomTemplate(uri)
        return uri
    if not _TEMPLATE_NAME.fullmatch(value):
        raise _CustomTemplate(value)
    return f"gs://dataflow-templates-{region}/latest/flex/{value}"


class _CustomTemplate(Exception):
    def __init__(self, value: str):
        super().__init__(value)
        self.value = value


def _custom_template_message(value: str) -> str:
    return (
        f"Custom Dataflow template {value!r} is not supported. "
        "This action launches only Google-provided Flex templates. "
        "Pass a template name that ends with _Flex (for example PubSub_to_BigQuery_Flex) "
        "or a path like gs://dataflow-templates-REGION/latest/flex/PubSub_to_BigQuery_Flex. "
        "See https://cloud.google.com/dataflow/docs/guides/templates/provided-templates. "
        "To run your own pipeline code, build a Flex template and ask for a later action "
        "that accepts custom templates."
    )


def _parameters_flag(parameters: dict[str, str]) -> Optional[str]:
    if not parameters:
        return None
    parts: list[str] = []
    for key, value in parameters.items():
        if not isinstance(key, str) or not _PARAM_KEY.fullmatch(key):
            raise ValidationError(f"invalid template parameter name: {key!r}")
        if not isinstance(value, str):
            raise ValidationError(f"invalid template parameter value for {key!r}")
        if any(ch in value for ch in (",", "\n", "\x00", "\r")):
            raise ValidationError(
                f"template parameter {key!r} cannot contain commas or control characters"
            )
        parts.append(f"{key}={value}")
    return "--parameters=" + ",".join(parts)


def _list_jobs_cmd(project: str, region: str, status: str) -> list[str]:
    return [
        "dataflow",
        "jobs",
        "list",
        f"--region={region}",
        f"--status={status}",
        f"--project={project}",
        "--format=json",
        "--quiet",
    ]


def _describe_job_cmd(project: str, region: str, job_id: str) -> list[str]:
    return [
        "dataflow",
        "jobs",
        "describe",
        job_id,
        f"--region={region}",
        f"--project={project}",
        "--format=json",
        "--quiet",
    ]


def _find_job_by_name(rows: list[dict[str, Any]], job_name: str) -> Optional[dict[str, Any]]:
    matches = [row for row in rows if str(row.get("name") or "") == job_name]
    active = [row for row in matches if _is_active(_job_state(row))]
    if active:
        return active[0]
    return matches[0] if matches else None


@action(
    "dataflow.launch_flex_template",
    params=LaunchFlexTemplate,
    summary=(
        "Launch a Google-provided Dataflow Flex template for a data pipeline "
        "(Pub/Sub to BigQuery, GCS to BigQuery, and other provided templates). "
        "PAID: workers bill while the job runs. Experimental; name Dataflow to use it."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=True,
    docs=DOCS_FLEX,
)
def launch_flex_template(p: LaunchFlexTemplate, ctx: RunContext) -> ActionResult:
    action_name = "dataflow.launch_flex_template"
    try:
        project = _check_project(ctx)
        job_name = validate.check("resource", p.job_name)
        region = _region(p.region, ctx)
        if not isinstance(p.max_workers, int) or p.max_workers < 1 or p.max_workers > MAX_MAX_WORKERS:
            raise ValidationError(
                f"max_workers must be between 1 and {MAX_MAX_WORKERS} to limit cost"
            )
        temp_location = ""
        if p.temp_location:
            temp_location = _gcs_uri(p.temp_location, what="temp_location")
        params_flag = _parameters_flag(p.parameters or {})
        try:
            template_uri = _template_uri(p.template, region)
        except _CustomTemplate as exc:
            return _unsupported(action_name, job_name, _custom_template_message(exc.value))
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "job_name", ""), str(exc))

    listed = runner.run_gcloud(_list_jobs_cmd(project, region, "all"))
    if not listed.ok:
        return _fail(action_name, job_name, _err(listed))
    rows = _as_list(_parse_json(listed.stdout) if listed.stdout.strip() else [])
    if listed.stdout.strip() and _parse_json(listed.stdout) is None:
        return _fail(action_name, job_name, "jobs list returned invalid JSON")
    existing = _find_job_by_name(rows, job_name)
    if existing and _is_active(_job_state(existing)):
        job_id = str(existing.get("id") or existing.get("jobId") or "")
        return ActionResult(
            action_name,
            Status.EXISTS_OWNED,
            job_name,
            f"Dataflow job '{job_name}' is already running. {_UNSEEN}",
            {"job_id": job_id, "state": _job_state(existing)},
        )

    cmd = [
        "dataflow",
        "flex-template",
        "run",
        job_name,
        f"--template-file-gcs-location={template_uri}",
        f"--region={region}",
        f"--max-workers={p.max_workers}",
        f"--project={project}",
        "--format=json",
        "--quiet",
    ]
    if params_flag:
        cmd.append(params_flag)
    if temp_location:
        cmd.append(f"--temp-location={temp_location}")

    launched = runner.run_gcloud(cmd)
    if launched.ok:
        payload = _parse_json(launched.stdout) if launched.stdout.strip() else {}
        job_id = ""
        if isinstance(payload, dict):
            job = payload.get("job") if isinstance(payload.get("job"), dict) else payload
            if isinstance(job, dict):
                job_id = str(job.get("id") or job.get("jobId") or "")
        return ActionResult(
            action_name,
            Status.CREATED,
            job_name,
            f"Dataflow Flex template job '{job_name}' launched",
            {"job_id": job_id, "template": template_uri, "region": region},
        )
    err = _err(launched)
    if _already_exists(err):
        return ActionResult(
            action_name,
            Status.EXISTS_OWNED,
            job_name,
            f"Dataflow job '{job_name}' already exists. {_UNSEEN}",
        )
    return _fail(action_name, job_name, err)


@action(
    "dataflow.list_jobs",
    params=ListJobs,
    summary=(
        "List Dataflow jobs for a data pipeline in this project and region. "
        "Read-only, still marked PAID because Dataflow is a paid service."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=False,
    docs=DOCS_LIST,
)
def list_jobs(p: ListJobs, ctx: RunContext) -> ActionResult:
    action_name = "dataflow.list_jobs"
    try:
        project = _check_project(ctx)
        region = _region(p.region, ctx)
        status = (p.status or "all").strip().lower()
        if status not in {"active", "terminated", "all"}:
            raise ValidationError("status must be active, terminated, or all")
    except ValidationError as exc:
        return _fail(action_name, "", str(exc))

    listed = runner.run_gcloud(_list_jobs_cmd(project, region, status))
    if not listed.ok:
        return _fail(action_name, "", _err(listed))
    data = _parse_json(listed.stdout) if listed.stdout.strip() else []
    if listed.stdout.strip() and data is None:
        return _fail(action_name, "", "jobs list returned invalid JSON")
    jobs = []
    for row in _as_list(data):
        jobs.append(
            {
                "id": str(row.get("id") or row.get("jobId") or ""),
                "name": str(row.get("name") or ""),
                "state": _job_state(row),
                "type": str(row.get("type") or ""),
            }
        )
    return ActionResult(
        action_name,
        Status.OK,
        region,
        f"{len(jobs)} Dataflow job(s) in {region}",
        {"jobs": jobs, "region": region, "status": status},
    )


@action(
    "dataflow.cancel_job",
    params=CancelJob,
    summary=(
        "Cancel a running Dataflow job by job ID or job name. "
        "Stops a paid data pipeline. Destructive."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=False,
    destructive=True,
    docs=DOCS_CANCEL + DOCS_DESCRIBE + DOCS_LIST,
)
def cancel_job(p: CancelJob, ctx: RunContext) -> ActionResult:
    action_name = "dataflow.cancel_job"
    resource = p.job_id or p.job_name
    try:
        project = _check_project(ctx)
        region = _region(p.region, ctx)
        job_id = (p.job_id or "").strip()
        job_name = (p.job_name or "").strip()
        if not job_id and not job_name:
            raise ValidationError("cancel_job needs job_id or job_name")
        if job_id:
            if job_id.startswith("-") or not _JOB_ID.fullmatch(job_id):
                raise ValidationError(f"invalid Dataflow job id: {job_id!r}")
        if job_name:
            validate.check("resource", job_name)
    except ValidationError as exc:
        return _fail(action_name, resource, str(exc))

    if not job_id:
        listed = runner.run_gcloud(_list_jobs_cmd(project, region, "all"))
        if not listed.ok:
            return _fail(action_name, job_name, _err(listed))
        data = _parse_json(listed.stdout) if listed.stdout.strip() else []
        if listed.stdout.strip() and data is None:
            return _fail(action_name, job_name, "jobs list returned invalid JSON")
        found = _find_job_by_name(_as_list(data), job_name)
        if not found:
            return ActionResult(
                action_name,
                Status.OK,
                job_name,
                f"Dataflow job '{job_name}' was already absent",
            )
        job_id = str(found.get("id") or found.get("jobId") or "")
        if not job_id or not _JOB_ID.fullmatch(job_id):
            return _fail(action_name, job_name, "could not read Dataflow job id")
        resource = job_name

    described = runner.run_gcloud(_describe_job_cmd(project, region, job_id))
    if not described.ok:
        if _not_found(_err(described)):
            return ActionResult(
                action_name,
                Status.OK,
                resource or job_id,
                f"Dataflow job '{job_id}' was already absent",
            )
        return _fail(action_name, resource or job_id, _err(described))
    info = _parse_json(described.stdout)
    if not isinstance(info, dict):
        return _fail(action_name, resource or job_id, "job describe returned invalid JSON")
    state = _job_state(info)
    name = str(info.get("name") or job_name or job_id)
    if _is_terminal(state):
        return ActionResult(
            action_name,
            Status.OK,
            name,
            f"Dataflow job '{name}' is already {state or 'finished'}",
            {"job_id": job_id, "state": state},
        )

    cancelled = runner.run_gcloud(
        [
            "dataflow",
            "jobs",
            "cancel",
            job_id,
            f"--region={region}",
            f"--project={project}",
            "--quiet",
        ]
    )
    if cancelled.ok:
        return ActionResult(
            action_name,
            Status.UPDATED,
            name,
            f"Dataflow job '{name}' cancel requested",
            {"job_id": job_id},
        )
    err = _err(cancelled)
    now = _parse_json(runner.run_gcloud(_describe_job_cmd(project, region, job_id)).stdout)
    if _not_found(err) or (isinstance(now, dict) and _is_terminal(_job_state(now))):
        return ActionResult(
            action_name,
            Status.OK,
            name,
            f"Dataflow job '{name}' was already cancelled or finished",
            {"job_id": job_id},
        )
    return _fail(action_name, name, err)
