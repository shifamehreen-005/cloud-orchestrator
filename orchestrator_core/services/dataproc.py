"""Dataproc Serverless PySpark batches and cluster delete.

submit_pyspark_batch uses Dataproc Serverless (`gcloud dataproc batches submit
pyspark`). The main Python file must already be on Cloud Storage. Local files
return NOT_SUPPORTED with upload steps. delete_dataproc_cluster deletes an
existing cluster; this plugin does not create clusters.

The worker enables APIs. No shell, no prints, no secrets.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from pydantic import BaseModel, Field

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import compare, different
from orchestrator_core.validate import ValidationError

API = ("dataproc.googleapis.com",)
# Dataproc cluster IDs: start with a letter, then letters/digits/hyphens, max 51.
_CLUSTER_MAX = 51
_BATCH_MIN = 4
_BATCH_MAX = 63
_GCS_OBJECT = re.compile(r"^[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+$")

DOCS_SUBMIT = (
    "https://cloud.google.com/sdk/gcloud/reference/dataproc/batches/submit/pyspark",
    "https://cloud.google.com/dataproc-serverless/docs/guides/spark",
)
DOCS_BATCH_DESCRIBE = (
    "https://cloud.google.com/sdk/gcloud/reference/dataproc/batches/describe",
)
DOCS_CLUSTER_DELETE = (
    "https://cloud.google.com/sdk/gcloud/reference/dataproc/clusters/delete",
)
DOCS_CLUSTER_DESCRIBE = (
    "https://cloud.google.com/sdk/gcloud/reference/dataproc/clusters/describe",
)


class SubmitPysparkBatch(BaseModel):
    batch: str = Field(..., description="Dataproc Serverless batch ID for a Spark batch job")
    main_python_file: str = Field(
        ...,
        description="gs:// URI of the PySpark driver .py file already uploaded to Cloud Storage",
    )
    region: str = ""
    deps_bucket: str = Field(
        default="",
        description="Optional Cloud Storage bucket name used for workload dependencies",
    )


class DeleteDataprocCluster(BaseModel):
    cluster: str = Field(..., description="Existing Dataproc cluster name to delete")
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
    lowered = text.lower()
    return "not found" in lowered or "not_found" in lowered or "was not found" in lowered


def _region(raw: str, ctx: RunContext) -> str:
    return validate.check("location", raw or ctx.region)


def _parse_object(stdout: str) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(stdout or "")
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _check_batch(name: str) -> str:
    validate.check("resource", name)
    if len(name) < _BATCH_MIN or len(name) > _BATCH_MAX:
        raise ValidationError(
            f"invalid batch name: {name!r} (Dataproc batch IDs are {_BATCH_MIN}-{_BATCH_MAX} characters)"
        )
    return name


def _check_cluster(name: str) -> str:
    validate.check("resource", name)
    if len(name) > _CLUSTER_MAX:
        raise ValidationError(
            f"invalid cluster name: {name!r} (Dataproc cluster names are at most {_CLUSTER_MAX} characters)"
        )
    return name


def _gcs_py_file(uri: str) -> str:
    if not isinstance(uri, str) or not uri.startswith("gs://"):
        raise _LocalPyFile(uri)
    rest = uri[5:]
    if "/" not in rest:
        raise ValidationError(f"invalid main_python_file: {uri!r} (need gs://bucket/object.py)")
    bucket, obj = rest.split("/", 1)
    validate.check("bucket", bucket)
    if (
        not obj.endswith(".py")
        or ".." in obj
        or obj.startswith("-")
        or not _GCS_OBJECT.fullmatch(obj)
        or any(ch in obj for ch in ("\n", "\x00", "\r", " "))
    ):
        raise ValidationError(f"invalid main_python_file: {uri!r} (must be a gs:// .py object)")
    return uri


class _LocalPyFile(Exception):
    def __init__(self, value: str):
        super().__init__(value)
        self.value = value


def _local_py_message(value: str) -> str:
    return (
        f"PySpark file {value!r} is not on Cloud Storage. "
        "Dataproc Serverless needs a gs:// URI to a .py driver. "
        "Upload it first, for example: "
        "gcloud storage cp JOB.py gs://YOUR_BUCKET/JOB.py "
        "then pass main_python_file=gs://YOUR_BUCKET/JOB.py. "
        "See https://cloud.google.com/dataproc-serverless/docs/guides/spark."
    )


def _deps_bucket(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    if raw.startswith("gs://"):
        raw = raw[5:].split("/", 1)[0]
    return validate.check("bucket", raw)


def _describe_batch(project: str, region: str, batch: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "dataproc",
            "batches",
            "describe",
            batch,
            f"--region={region}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )


def _describe_cluster(project: str, region: str, cluster: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "dataproc",
            "clusters",
            "describe",
            cluster,
            f"--region={region}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )


def _existing_batch(
    action_name: str, batch: str, main_file: str, deps: str, region: str, info: dict[str, Any]
) -> ActionResult:
    state = str(info.get("state") or "")
    details = {"state": state, "region": region}
    if state in {"FAILED", "CANCELLED", "CANCELLING"}:
        return different(action_name, batch, f"a batch with this name ended as {state}", "Use a new name to run it again.", details)
    script = (info.get("pysparkBatch") or {}).get("mainPythonFileUri")
    checks = [("its script", script, main_file)]
    if deps:
        checks.append(("its dependency bucket", None, deps))
    message = f"Dataproc batch '{batch}' already exists{f' ({state})' if state else ''}. It was not run again."
    return compare(action_name, batch, checks, message, "Use a new name for this run.", details)


@action(
    "dataproc.submit_pyspark_batch",
    params=SubmitPysparkBatch,
    summary=(
        "Submit a Dataproc Serverless PySpark batch (Spark batch job) from a "
        "gs:// .py file. No cluster to manage. PAID while the batch runs. "
        "Experimental; name Dataproc or Spark batch to use it."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=True,
    docs=DOCS_SUBMIT + DOCS_BATCH_DESCRIBE,
)
def submit_pyspark_batch(p: SubmitPysparkBatch, ctx: RunContext) -> ActionResult:
    action_name = "dataproc.submit_pyspark_batch"
    try:
        project = validate.check("project", ctx.project)
        batch = _check_batch(p.batch)
        region = _region(p.region, ctx)
        deps = _deps_bucket(p.deps_bucket)
        try:
            main_file = _gcs_py_file(p.main_python_file)
        except _LocalPyFile as exc:
            return _unsupported(action_name, batch, _local_py_message(exc.value))
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "batch", ""), str(exc))

    described = _describe_batch(project, region, batch)
    if described.ok:
        info = _parse_object(described.stdout)
        if info is None:
            return _fail(action_name, batch, "batch describe returned invalid JSON")
        return _existing_batch(action_name, batch, main_file, deps, region, info)
    if not _not_found(_err(described)):
        return _fail(action_name, batch, _err(described))

    cmd = [
        "dataproc",
        "batches",
        "submit",
        "pyspark",
        main_file,
        f"--batch={batch}",
        f"--region={region}",
        f"--project={project}",
        "--async",
        "--format=json",
        "--quiet",
    ]
    if deps:
        cmd.append(f"--deps-bucket={deps}")

    submitted = runner.run_gcloud(cmd)
    if submitted.ok:
        info = _parse_object(submitted.stdout) or {}
        return ActionResult(
            action_name,
            Status.CREATED,
            batch,
            f"Dataproc Serverless PySpark batch '{batch}' submitted",
            {
                "state": str(info.get("state") or ""),
                "region": region,
                "main_python_file": main_file,
            },
        )
    err = _err(submitted)
    if _already_exists(err):
        again = _describe_batch(project, region, batch)
        info = _parse_object(again.stdout) if again.ok else None
        if info is not None:
            return _existing_batch(action_name, batch, main_file, deps, region, info)
        return _fail(action_name, batch, err or _err(again))
    return _fail(action_name, batch, err)


@action(
    "dataproc.delete_dataproc_cluster",
    params=DeleteDataprocCluster,
    summary=(
        "Delete an existing Dataproc cluster. Does not create clusters. "
        "PAID/destructive; use this to stop cluster billing."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=False,
    destructive=True,
    docs=DOCS_CLUSTER_DELETE + DOCS_CLUSTER_DESCRIBE,
)
def delete_dataproc_cluster(p: DeleteDataprocCluster, ctx: RunContext) -> ActionResult:
    action_name = "dataproc.delete_dataproc_cluster"
    try:
        project = validate.check("project", ctx.project)
        cluster = _check_cluster(p.cluster)
        region = _region(p.region, ctx)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "cluster", ""), str(exc))

    described = _describe_cluster(project, region, cluster)
    if not described.ok:
        if _not_found(_err(described)):
            return ActionResult(
                action_name,
                Status.DELETED,
                cluster,
                f"Dataproc cluster '{cluster}' was already absent",
            )
        return _fail(action_name, cluster, _err(described))
    if _parse_object(described.stdout) is None:
        return _fail(action_name, cluster, "cluster describe returned invalid JSON")

    deleted = runner.run_gcloud(
        [
            "dataproc",
            "clusters",
            "delete",
            cluster,
            f"--region={region}",
            f"--project={project}",
            "--async",
            "--quiet",
        ]
    )
    if deleted.ok:
        return ActionResult(
            action_name,
            Status.UPDATED,  # --async does not wait, so it is not deleted yet.
            cluster,
            f"Asked Google to delete Dataproc cluster '{cluster}'. This is not finished yet and can take a few minutes.",
        )
    err = _err(deleted)
    if _not_found(err):
        return ActionResult(
            action_name,
            Status.DELETED,
            cluster,
            f"Dataproc cluster '{cluster}' was already absent",
        )
    return _fail(action_name, cluster, err)
