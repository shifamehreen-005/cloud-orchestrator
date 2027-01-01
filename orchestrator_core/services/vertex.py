"""Vertex AI custom training, endpoints, and batch prediction.

Every action is PAID and experimental. gcloud ai is used where the GA CLI
provides the command. Batch prediction uses the official Python client
because `gcloud ai batch-prediction-jobs` is not in the GA gcloud group
(SDK 596.0.2). The old `python_package_uri` argument is not used; the
verified flag is `--python-package-uris`.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field

from orchestrator_core import google_errors, runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status, refused
from orchestrator_core.services._existing import Check, compare, different
from orchestrator_core.validate import ValidationError

API = ("aiplatform.googleapis.com", "storage.googleapis.com")
DEFAULT_TRAIN_MACHINE = "e2-standard-4"
DEFAULT_SERVE_MACHINE = "n1-standard-2"
DEFAULT_SERVING_IMAGE = "us-docker.pkg.dev/vertex-ai/prediction/sklearn-cpu.1-6:latest"
ALLOWED_TRAIN_MACHINES = frozenset({"e2-standard-4", "n1-standard-4"})
ALLOWED_SERVE_MACHINES = frozenset({"n1-standard-2", "n1-standard-4"})
TRAIN_TIMEOUT_S = 3600.0
DEPLOY_TIMEOUT_S = 1800.0

_DISPLAY_RE = re.compile(r"[A-Za-z][A-Za-z0-9._-]{0,127}")
_MODEL_ID_RE = re.compile(r"[0-9]{1,20}|[A-Za-z][A-Za-z0-9._-]{0,127}")
_ENDPOINT_ID_RE = re.compile(r"[0-9]{1,20}|[A-Za-z][A-Za-z0-9._-]{0,127}")
_GCS_URI_RE = re.compile(r"gs://([^/]+)(/.*)?")
_IMAGE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-/:@]{0,511}")
_PYTHON_MODULE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,255}")
_ACTIVE_JOB_STATES = frozenset(
    {
        "JOB_STATE_QUEUED",
        "JOB_STATE_PENDING",
        "JOB_STATE_RUNNING",
        "JOB_STATE_SUCCEEDED",
        "JOB_STATE_PAUSED",
        "PIPELINE_STATE_QUEUED",
        "PIPELINE_STATE_PENDING",
        "PIPELINE_STATE_RUNNING",
        "PIPELINE_STATE_SUCCEEDED",
    }
)

DOCS_TRAIN = "https://cloud.google.com/sdk/gcloud/reference/ai/custom-jobs/create"
DOCS_TRAIN_LIST = "https://cloud.google.com/sdk/gcloud/reference/ai/custom-jobs/list"
DOCS_UPLOAD = "https://cloud.google.com/sdk/gcloud/reference/ai/models/upload"
DOCS_MODELS_DELETE = "https://cloud.google.com/sdk/gcloud/reference/ai/models/delete"
DOCS_MODELS_LIST = "https://cloud.google.com/sdk/gcloud/reference/ai/models/list"
DOCS_EP_CREATE = "https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/create"
DOCS_EP_DEPLOY = "https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/deploy-model"
DOCS_EP_DESCRIBE = "https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/describe"
DOCS_EP_UNDEPLOY = "https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/undeploy-model"
DOCS_EP_DELETE = "https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/delete"
DOCS_EP_LIST = "https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/list"
DOCS_BATCH = "https://cloud.google.com/vertex-ai/docs/predictions/get-batch-predictions"
DOCS_SERVE_IMAGE = "https://cloud.google.com/vertex-ai/docs/predictions/pre-built-containers"
DOCS_TRAIN_IMAGE = "https://cloud.google.com/vertex-ai/docs/training/pre-built-containers"

AIPLATFORM_MISSING = (
    "google-cloud-aiplatform is not installed, so vertex.batch_predict cannot run. "
    "Install it, then re-run this step: pip install 'google-cloud-aiplatform==2.3.0'. "
    "The GA gcloud CLI in this environment has no `gcloud ai batch-prediction-jobs` group."
)

# Tests replace this. None means call the real Vertex client.
_batch_factory: Optional[Callable[[], Any]] = None


class TrainCustom(BaseModel):
    job_name: str = Field(..., description="Display name for the custom training job. Used to train a model.")
    container_image_uri: str = Field(
        "",
        description="Custom training container. Preferred: prebuilt Python package images have ended availability.",
    )
    python_package_uris: str = Field(
        "",
        description="Comma-separated gs:// URIs of training packages. Requires python_module and executor_image_uri.",
    )
    python_module: str = ""
    executor_image_uri: str = ""
    machine_type: str = DEFAULT_TRAIN_MACHINE
    region: str = ""


class DeployEndpoint(BaseModel):
    endpoint: str = Field(..., description="Endpoint display name. Used to serve predictions.")
    model_display_name: str
    artifact_uri: str = Field(..., description="gs:// directory of model artifacts")
    serving_container_image_uri: str = DEFAULT_SERVING_IMAGE
    machine_type: str = DEFAULT_SERVE_MACHINE
    region: str = ""


class BatchPredict(BaseModel):
    job_name: str
    model: str = Field(..., description="Model id or display name")
    input_uri: str = Field(..., description="gs:// input JSONL (or other supported format)")
    output_uri: str = Field(..., description="gs:// output prefix")
    machine_type: str = DEFAULT_SERVE_MACHINE
    region: str = ""


class DeleteEndpoint(BaseModel):
    endpoint: str
    region: str = ""


class UndeployModel(BaseModel):
    endpoint: str = Field(..., description="Endpoint id, in numbers")
    deployed_model: str = Field(..., description="Id the model has on this endpoint, in numbers")
    region: str = ""


class DeleteModel(BaseModel):
    model: str = Field(..., description="Model id, in numbers")
    region: str = ""


def set_batch_factory(factory: Optional[Callable[[], Any]]) -> None:
    """Tests swap in a fake Vertex batch client."""
    global _batch_factory
    _batch_factory = factory


def _clip(text: str) -> str:
    return (text or "").strip()[:500]


def _err(result: runner.RunResult) -> str:
    return _clip(result.stderr or result.stdout)


def _fail(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, _clip(message))


def _unsupported(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.NOT_SUPPORTED, resource, _clip(message))


def _already_exists(text: str) -> bool:
    lowered = (text or "").lower()
    return "already exists" in lowered or "alreadyexists" in lowered.replace("_", "")


def _not_found(text: str) -> bool:
    return google_errors.not_found(text)


def _check_project(ctx: RunContext) -> str:
    return validate.check("project", ctx.project)


def _region(p_region: str, ctx: RunContext) -> str:
    region = p_region or ctx.region or "us-central1"
    return validate.check("location", region)


def _display(kind: str, value: str) -> str:
    if not isinstance(value, str) or not _DISPLAY_RE.fullmatch(value):
        raise ValidationError(f"invalid {kind} name: {value!r}")
    if value.startswith("-"):
        raise ValidationError(f"invalid {kind} name: {value!r}")
    return value


def _gcs_uri(uri: str) -> str:
    if not isinstance(uri, str) or not uri or uri.startswith("-"):
        raise ValidationError(f"invalid Cloud Storage URI: {uri!r}")
    match = _GCS_URI_RE.fullmatch(uri)
    if not match:
        raise ValidationError(f"URI must look like gs://bucket/path: {uri!r}")
    validate.check("bucket", match.group(1))
    path = match.group(2) or ""
    if ".." in path or "\x00" in uri or "\n" in uri:
        raise ValidationError(f"invalid Cloud Storage URI: {uri!r}")
    return uri


def _image(uri: str) -> str:
    if not isinstance(uri, str) or not _IMAGE_RE.fullmatch(uri) or uri.startswith("-"):
        raise ValidationError(f"invalid container image: {uri!r}")
    return uri


def _machine(value: str, allowed: frozenset[str], kind: str) -> str:
    if value not in allowed:
        raise ValidationError(
            f"{kind} machine_type {value!r} is not allowed. "
            f"To limit cost, use one of: {', '.join(sorted(allowed))}."
        )
    return value


def _parse_json(stdout: str) -> Any:
    try:
        return json.loads(stdout or "")
    except json.JSONDecodeError:
        return None


def _as_list(stdout: str) -> list[dict[str, Any]]:
    data = _parse_json(stdout)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        return [data]
    return []


def _resource_id(name: str) -> str:
    text = str(name or "").rstrip("/")
    return text.split("/")[-1] if text else ""


def _filter_display(display_name: str) -> str:
    # display names are already validated to a safe charset.
    return f"displayName={display_name}"


def _list_custom_jobs(project: str, region: str, job_name: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "ai",
            "custom-jobs",
            "list",
            f"--region={region}",
            f"--project={project}",
            f"--filter={_filter_display(job_name)}",
            "--format=json",
            "--quiet",
        ]
    )


def _list_models(project: str, region: str, display_name: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "ai",
            "models",
            "list",
            f"--region={region}",
            f"--project={project}",
            f"--filter={_filter_display(display_name)}",
            "--format=json",
            "--quiet",
        ]
    )


def _list_endpoints(project: str, region: str, display_name: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "ai",
            "endpoints",
            "list",
            f"--region={region}",
            f"--project={project}",
            f"--filter={_filter_display(display_name)}",
            "--format=json",
            "--quiet",
        ]
    )


def _describe_endpoint(project: str, region: str, endpoint_id: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "ai",
            "endpoints",
            "describe",
            endpoint_id,
            f"--region={region}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )


def _describe_model(project: str, region: str, model_id: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "ai",
            "models",
            "describe",
            model_id,
            f"--region={region}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )


def _job_is_active(row: dict[str, Any]) -> bool:
    state = str(row.get("state") or "")
    if not state:
        return True
    return state in _ACTIVE_JOB_STATES


def _first_named(rows: list[dict[str, Any]], display_name: str) -> Optional[dict[str, Any]]:
    for row in rows:
        if str(row.get("displayName") or "") == display_name:
            return row
    # A row that shows another name is another thing.
    return next((row for row in rows if not row.get("displayName")), None)


def _deployed_models(info: dict[str, Any]) -> list[dict[str, Any]]:
    deployed = info.get("deployedModels") or info.get("deployed_models") or []
    if not isinstance(deployed, list):
        return []
    return [row for row in deployed if isinstance(row, dict)]


def _python_package_uris(raw: str) -> list[str]:
    if not raw:
        return []
    uris = [part.strip() for part in raw.split(",") if part.strip()]
    if not uris:
        raise ValidationError("python_package_uris is empty")
    return [_gcs_uri(uri) for uri in uris]


def _batch_client() -> Any:
    if _batch_factory is not None:
        return _batch_factory()
    try:
        from google.cloud import aiplatform
    except ImportError as exc:
        raise RuntimeError(AIPLATFORM_MISSING) from exc
    return aiplatform


def _existing_training(
    action_name: str, job_name: str, job: dict[str, Any], machine: str, image: str, module: str, packages: list[str]
) -> ActionResult:
    pools = (job.get("jobSpec") or {}).get("workerPoolSpecs") or [{}]
    package = pools[0].get("pythonPackageSpec") or {}
    now = (pools[0].get("containerSpec") or {}).get("imageUri") or package.get("executorImageUri")
    checks: list[Check] = [
        ("its machine size", (pools[0].get("machineSpec") or {}).get("machineType"), machine),
        ("its container", now, image),
    ]
    if module:
        checks.append(("its module", package.get("pythonModule"), module))
        uris = package.get("packageUris")
        checks.append(("its package list", sorted(uris) if uris else None, sorted(packages)))
    message = "A training job with this name already exists. It was not run again."
    details = {"job": _resource_id(str(job.get("name") or ""))}
    return compare(action_name, job_name, checks, message, "Use a new name for this run.", details)


@action(
    "vertex.train_custom",
    params=TrainCustom,
    summary=(
        "Train a model with a Vertex AI custom job. PAID: training bills while the job runs. "
        "Needs approval. Experimental. Pass a custom container_image_uri, or python_package_uris "
        "with python_module and executor_image_uri. Does not use python_package_uri."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=True,
    docs=(DOCS_TRAIN, DOCS_TRAIN_LIST, DOCS_TRAIN_IMAGE),
)
def train_custom(p: TrainCustom, ctx: RunContext) -> ActionResult:
    action_name = "vertex.train_custom"
    try:
        project = _check_project(ctx)
        job_name = _display("job", p.job_name)
        region = _region(p.region, ctx)
        machine = _machine(p.machine_type or DEFAULT_TRAIN_MACHINE, ALLOWED_TRAIN_MACHINES, "training")
        container = (p.container_image_uri or "").strip()
        packages = _python_package_uris(p.python_package_uris or "")
        module = (p.python_module or "").strip()
        executor = (p.executor_image_uri or "").strip()
        if container:
            container = _image(container)
            if packages or module or executor:
                raise ValidationError(
                    "use either container_image_uri or python_package_uris, not both"
                )
            worker = (
                f"machine-type={machine},replica-count=1,container-image-uri={container}"
            )
        else:
            if not packages or not module or not executor:
                raise ValidationError(
                    "train_custom needs container_image_uri, or python_package_uris plus "
                    "python_module and executor_image_uri. Prebuilt sklearn/XGBoost training "
                    f"images have ended availability; see {DOCS_TRAIN_IMAGE}."
                )
            if not _PYTHON_MODULE_RE.fullmatch(module):
                raise ValidationError(f"invalid python_module: {module!r}")
            executor = _image(executor)
            worker = (
                f"machine-type={machine},replica-count=1,"
                f"executor-image-uri={executor},python-module={module}"
            )
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "job_name", ""), str(exc))

    listed = _list_custom_jobs(project, region, job_name)
    if not listed.ok:
        return _fail(action_name, job_name, _err(listed))
    existing = _first_named(_as_list(listed.stdout), job_name)
    if existing and _job_is_active(existing):
        return _existing_training(action_name, job_name, existing, machine, container or executor, module, packages)

    cmd = [
        "ai",
        "custom-jobs",
        "create",
        f"--display-name={job_name}",
        f"--region={region}",
        f"--project={project}",
        f"--worker-pool-spec={worker}",
        "--format=json",
        "--quiet",
    ]
    if packages:
        cmd.append(f"--python-package-uris={','.join(packages)}")
    created = runner.run_gcloud(cmd, timeout=TRAIN_TIMEOUT_S)
    if created.ok:
        payload = _parse_json(created.stdout)
        job_id = ""
        if isinstance(payload, dict):
            job_id = _resource_id(str(payload.get("name") or ""))
        return ActionResult(
            action_name,
            Status.CREATED,
            job_name,
            details={"job": job_id} if job_id else {},
        )
    if _already_exists(_err(created)):
        message = "A job with this name already exists. I could not check if it matches the plan."
        return ActionResult(action_name, Status.EXISTS_OWNED, job_name, message)
    return _fail(action_name, job_name, _err(created))


@action(
    "vertex.deploy_endpoint",
    params=DeployEndpoint,
    summary=(
        "Serve predictions from a Vertex AI endpoint: upload a model if needed, create the "
        "endpoint, and deploy with one replica. PAID: endpoints bill while deployed. "
        "Needs approval. Experimental."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=True,
    docs=(DOCS_UPLOAD, DOCS_EP_CREATE, DOCS_EP_DEPLOY, DOCS_EP_DESCRIBE, DOCS_SERVE_IMAGE),
)
def deploy_endpoint(p: DeployEndpoint, ctx: RunContext) -> ActionResult:
    action_name = "vertex.deploy_endpoint"
    try:
        project = _check_project(ctx)
        endpoint = _display("endpoint", p.endpoint)
        model_display = _display("model", p.model_display_name)
        artifact = _gcs_uri(p.artifact_uri)
        image = _image(p.serving_container_image_uri or DEFAULT_SERVING_IMAGE)
        machine = _machine(p.machine_type or DEFAULT_SERVE_MACHINE, ALLOWED_SERVE_MACHINES, "serving")
        region = _region(p.region, ctx)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "endpoint", ""), str(exc))

    models = _list_models(project, region, model_display)
    if not models.ok:
        return _fail(action_name, endpoint, _err(models))
    model_row = _first_named(_as_list(models.stdout), model_display)
    model_id = _resource_id(str(model_row.get("name") or "")) if model_row else ""
    if model_row:
        checks: list[Check] = [
            ("its files", model_row.get("artifactUri"), artifact),
            ("its serving image", (model_row.get("containerSpec") or {}).get("imageUri"), image),
        ]
        same = compare(action_name, endpoint, checks, then="Use another model name.")
        if not same.ok:
            return same

    endpoints = _list_endpoints(project, region, endpoint)
    if not endpoints.ok:
        return _fail(action_name, endpoint, _err(endpoints))
    ep_row = _first_named(_as_list(endpoints.stdout), endpoint)
    endpoint_id = _resource_id(str(ep_row.get("name") or "")) if ep_row else ""
    # Look at what is live before anything is uploaded or changed.
    if endpoint_id:
        described = _describe_endpoint(project, region, endpoint_id)
        if not described.ok:
            return _fail(action_name, endpoint, _err(described))
        info = _parse_json(described.stdout)
        deployed = _deployed_models(info if isinstance(info, dict) else {})
        ours = [row for row in deployed if model_id and _resource_id(str(row.get("model") or "")).split("@")[0] == model_id]
        others = [str(row.get("displayName") or _resource_id(str(row.get("model") or ""))) for row in deployed if row not in ours]
        if others:
            # A deploy here would take all the traffic away from it.
            return different(action_name, endpoint, f"it already serves {', '.join(others)}", "Use another endpoint name.")
        if ours:
            size = ((ours[0].get("dedicatedResources") or {}).get("machineSpec") or {}).get("machineType")
            return compare(
                action_name,
                endpoint,
                [*checks, ("its machine size", size, machine)],
                "The model is already served on this endpoint.",
                details={"endpoint_id": endpoint_id, "model_id": model_id},
            )

    uploaded = False
    if not model_id:
        uploaded_run = runner.run_gcloud(
            [
                "ai",
                "models",
                "upload",
                f"--display-name={model_display}",
                f"--artifact-uri={artifact}",
                f"--container-image-uri={image}",
                f"--region={region}",
                f"--project={project}",
                "--format=json",
                "--quiet",
            ],
            timeout=DEPLOY_TIMEOUT_S,
        )
        if not uploaded_run.ok:
            return _fail(action_name, endpoint, _err(uploaded_run))
        payload = _parse_json(uploaded_run.stdout)
        if isinstance(payload, dict):
            model_id = _resource_id(str(payload.get("name") or payload.get("model") or ""))
        if not model_id:
            relist = _list_models(project, region, model_display)
            row = _first_named(_as_list(relist.stdout), model_display) if relist.ok else None
            model_id = _resource_id(str(row.get("name") or "")) if row else ""
        if not model_id:
            return _fail(action_name, endpoint, "model upload succeeded but no model id was returned")
        uploaded = True

    created_endpoint = False
    if not endpoint_id:
        created_run = runner.run_gcloud(
            [
                "ai",
                "endpoints",
                "create",
                f"--display-name={endpoint}",
                f"--region={region}",
                f"--project={project}",
                "--format=json",
                "--quiet",
            ],
            timeout=DEPLOY_TIMEOUT_S,
        )
        if not created_run.ok:
            if _already_exists(_err(created_run)):
                relist = _list_endpoints(project, region, endpoint)
                row = _first_named(_as_list(relist.stdout), endpoint) if relist.ok else None
                endpoint_id = _resource_id(str(row.get("name") or "")) if row else ""
            if not endpoint_id:
                return _fail(action_name, endpoint, _err(created_run))
        else:
            payload = _parse_json(created_run.stdout)
            if isinstance(payload, dict):
                endpoint_id = _resource_id(str(payload.get("name") or ""))
            if not endpoint_id:
                relist = _list_endpoints(project, region, endpoint)
                row = _first_named(_as_list(relist.stdout), endpoint) if relist.ok else None
                endpoint_id = _resource_id(str(row.get("name") or "")) if row else ""
            created_endpoint = True
        if not endpoint_id:
            return _fail(action_name, endpoint, "endpoint create succeeded but no endpoint id was returned")

    deployed_run = runner.run_gcloud(
        [
            "ai",
            "endpoints",
            "deploy-model",
            endpoint_id,
            f"--region={region}",
            f"--project={project}",
            f"--model={model_id}",
            f"--display-name={model_display}",
            f"--machine-type={machine}",
            "--min-replica-count=1",
            "--max-replica-count=1",
            "--traffic-split=0=100",
            "--quiet",
        ],
        timeout=DEPLOY_TIMEOUT_S,
    )
    if deployed_run.ok:
        status = Status.CREATED if created_endpoint or uploaded else Status.UPDATED
        return ActionResult(
            action_name,
            status,
            endpoint,
            details={"endpoint_id": endpoint_id, "model_id": model_id, "made_endpoint": created_endpoint},
        )
    failed = _fail(action_name, endpoint, _err(deployed_run))
    if created_endpoint or uploaded:  # The chat, the page and clean-up must know what is already there.
        failed.details.update(left="partly", endpoint_id=endpoint_id, made_endpoint=created_endpoint)
    return failed


@action(
    "vertex.batch_predict",
    params=BatchPredict,
    summary=(
        "Run Vertex AI batch prediction to score a dataset and write predictions to Cloud Storage. "
        "PAID. Needs approval. Experimental. Uses the Vertex Python client because GA gcloud "
        "has no ai batch-prediction-jobs command."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=True,
    docs=(DOCS_BATCH, DOCS_MODELS_LIST),
)
def batch_predict(p: BatchPredict, ctx: RunContext) -> ActionResult:
    action_name = "vertex.batch_predict"
    try:
        project = _check_project(ctx)
        job_name = _display("job", p.job_name)
        region = _region(p.region, ctx)
        input_uri = _gcs_uri(p.input_uri)
        output_uri = _gcs_uri(p.output_uri)
        machine = _machine(p.machine_type or DEFAULT_SERVE_MACHINE, ALLOWED_SERVE_MACHINES, "batch")
        model_ref = p.model
        if not isinstance(model_ref, str) or not _MODEL_ID_RE.fullmatch(model_ref):
            raise ValidationError(f"invalid model name: {model_ref!r}")
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "job_name", ""), str(exc))

    model_id = model_ref
    if not model_ref.isdigit():
        listed = _list_models(project, region, model_ref)
        if not listed.ok:
            return _fail(action_name, job_name, _err(listed))
        row = _first_named(_as_list(listed.stdout), model_ref)
        if not row:
            described = _describe_model(project, region, model_ref)
            if not described.ok:
                return _fail(action_name, job_name, f"model {model_ref!r} was not found")
            payload = _parse_json(described.stdout)
            model_id = _resource_id(str((payload or {}).get("name") or model_ref))
        else:
            model_id = _resource_id(str(row.get("name") or ""))
    if not model_id:
        return _fail(action_name, job_name, f"model {model_ref!r} was not found")

    try:
        client = _batch_client()
    except RuntimeError as exc:
        return _unsupported(action_name, job_name, str(exc))

    asked = False
    try:
        # Signature checked on google-cloud-aiplatform 2.3.0:
        # aiplatform.init(*, project=None, location=None, ...)
        client.init(project=project, location=region)
        existing = client.BatchPredictionJob.list(
            filter=_filter_display(job_name),
            project=project,
            location=region,
        )
        for job in existing or []:
            display = str(getattr(job, "display_name", "") or "")
            state = str(getattr(job, "state", "") or "")
            if display == job_name and (not state or state in _ACTIVE_JOB_STATES or "SUCCEEDED" in state or "RUNNING" in state or "PENDING" in state):
                return ActionResult(
                    action_name,
                    Status.EXISTS_OWNED,
                    job_name,
                    "A batch prediction job with this name already exists, so nothing new was started. "
                    "I could not check if it uses the same model and files.",
                    details={"job": str(getattr(job, "resource_name", "") or "")},
                )
        # Signature checked on google-cloud-aiplatform 2.3.0:
        # BatchPredictionJob.create(job_display_name, model_name, instances_format='jsonl',
        #   predictions_format='jsonl', gcs_source=None, gcs_destination_prefix=None,
        #   machine_type=None, starting_replica_count=None, max_replica_count=None,
        #   project=None, location=None, sync=True, ...)
        asked = True
        runner.starting()
        job = client.BatchPredictionJob.create(
            job_display_name=job_name,
            model_name=model_id,
            gcs_source=input_uri,
            gcs_destination_prefix=output_uri,
            instances_format="jsonl",
            predictions_format="jsonl",
            machine_type=machine,
            starting_replica_count=1,
            max_replica_count=1,
            project=project,
            location=region,
            sync=False,
        )
    except Exception as exc:  # noqa: BLE001 - never leak a stack with secrets
        message = str(exc)
        if "google-cloud-aiplatform is not installed" in message:
            return _unsupported(action_name, job_name, AIPLATFORM_MISSING)
        failed = _fail(action_name, job_name, message)
        if asked and not refused(exc):
            failed.details["left"] = "unsure"  # The job may have started, and it costs money while it runs.
        return failed

    resource = str(getattr(job, "resource_name", "") or getattr(job, "name", "") or "")
    return ActionResult(
        action_name,
        Status.CREATED,
        job_name,
        details={"job": resource} if resource else {},
    )


@action(
    "vertex.delete_endpoint",
    params=DeleteEndpoint,
    summary=(
        "Undeploy models and delete a Vertex AI endpoint. Destructive and PAID. "
        "Needs approval. Experimental."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=("aiplatform.googleapis.com",),
    creates=False,
    destructive=True,
    docs=(DOCS_EP_DESCRIBE, DOCS_EP_UNDEPLOY, DOCS_EP_DELETE, DOCS_EP_LIST),
)
def delete_endpoint(p: DeleteEndpoint, ctx: RunContext) -> ActionResult:
    action_name = "vertex.delete_endpoint"
    try:
        project = _check_project(ctx)
        region = _region(p.region, ctx)
        endpoint_ref = p.endpoint
        if not isinstance(endpoint_ref, str) or not _ENDPOINT_ID_RE.fullmatch(endpoint_ref):
            raise ValidationError(f"invalid endpoint name: {endpoint_ref!r}")
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "endpoint", ""), str(exc))

    endpoint_id = endpoint_ref
    display = endpoint_ref
    if not endpoint_ref.isdigit():
        listed = _list_endpoints(project, region, endpoint_ref)
        if not listed.ok:
            return _fail(action_name, endpoint_ref, _err(listed))
        row = _first_named(_as_list(listed.stdout), endpoint_ref)
        if not row:
            return ActionResult(
                action_name, Status.DELETED, endpoint_ref, "endpoint already absent"
            )
        endpoint_id = _resource_id(str(row.get("name") or ""))
        display = str(row.get("displayName") or endpoint_ref)

    described = _describe_endpoint(project, region, endpoint_id)
    if not described.ok:
        if _not_found(_err(described) + described.stdout):
            return ActionResult(action_name, Status.DELETED, display, "endpoint already absent")
        return _fail(action_name, display, _err(described))

    info = _parse_json(described.stdout)
    deployed = _deployed_models(info if isinstance(info, dict) else {})
    for row in deployed:
        deployed_id = str(row.get("id") or row.get("deployedModelId") or "")
        if not deployed_id:
            continue
        undeployed = runner.run_gcloud(
            [
                "ai",
                "endpoints",
                "undeploy-model",
                endpoint_id,
                f"--region={region}",
                f"--project={project}",
                f"--deployed-model-id={deployed_id}",
                "--quiet",
            ],
            timeout=DEPLOY_TIMEOUT_S,
        )
        if not undeployed.ok and not _not_found(_err(undeployed)):
            return _fail(action_name, display, _err(undeployed))

    deleted = runner.run_gcloud(
        [
            "ai",
            "endpoints",
            "delete",
            endpoint_id,
            f"--region={region}",
            f"--project={project}",
            "--quiet",
        ],
        timeout=DEPLOY_TIMEOUT_S,
    )
    if deleted.ok:
        return ActionResult(action_name, Status.DELETED, display)
    if _not_found(_err(deleted)):
        return ActionResult(action_name, Status.DELETED, display, "endpoint already absent")
    return _fail(action_name, display, _err(deleted))


@action(
    "vertex.undeploy_model",
    params=UndeployModel,
    summary="Take one model off an endpoint and leave the endpoint and its other models. PAID. Needs approval. Experimental.",
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=("aiplatform.googleapis.com",),
    creates=False,
    destructive=True,
    docs=(DOCS_EP_UNDEPLOY, DOCS_EP_DESCRIBE),
)
def undeploy_model(p: UndeployModel, ctx: RunContext) -> ActionResult:
    args = ["endpoints", "undeploy-model", p.endpoint, f"--deployed-model-id={p.deployed_model}"]
    return _take_away("vertex.undeploy_model", p.deployed_model, [p.endpoint, p.deployed_model], args, p.region, ctx)


@action(
    "vertex.delete_model",
    params=DeleteModel,
    summary="Delete one uploaded model (fails while an endpoint still serves it). Needs approval. Experimental.",
    cost=Cost.LOW,
    maturity=Maturity.EXPERIMENTAL,
    apis=("aiplatform.googleapis.com",),
    creates=False,
    destructive=True,
    docs=(DOCS_MODELS_DELETE,),
)
def delete_model(p: DeleteModel, ctx: RunContext) -> ActionResult:
    return _take_away("vertex.delete_model", p.model, [p.model], ["models", "delete", p.model], p.region, ctx)


def _take_away(action_name: str, resource: str, ids: list[str], args: list[str], region: str, ctx: RunContext) -> ActionResult:
    try:
        project = _check_project(ctx)
        region = _region(region, ctx)
        if wrong := [value for value in ids if not re.fullmatch(r"[0-9]{1,20}", value)]:
            raise ValidationError(f"this needs the id in numbers, not a name: {wrong[0]!r}")
    except ValidationError as exc:
        return _fail(action_name, resource, str(exc))
    gone = runner.run_gcloud(["ai", *args, f"--region={region}", f"--project={project}", "--quiet"], timeout=DEPLOY_TIMEOUT_S)
    if gone.ok:
        return ActionResult(action_name, Status.DELETED, resource)
    if _not_found(_err(gone)):
        return ActionResult(action_name, Status.DELETED, resource, "already absent")
    return _fail(action_name, resource, _err(gone))
