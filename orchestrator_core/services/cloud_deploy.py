"""Cloud Deploy actions for an existing delivery pipeline (PLAN.md S17).

Creating a pipeline is not supported. promote_release and rollback operate on
a pipeline that already exists. Rollback uses `gcloud deploy targets rollback`
because this Cloud SDK has no `gcloud deploy rollouts rollback` command.

The worker enables APIs. No shell, no prints, no secrets.
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.validate import ValidationError

API = ("clouddeploy.googleapis.com",)

DOCS_LIST = ("https://cloud.google.com/sdk/gcloud/reference/deploy/delivery-pipelines/list",)
DOCS_PIPELINE_DESCRIBE = (
    "https://cloud.google.com/sdk/gcloud/reference/deploy/delivery-pipelines/describe",
)
DOCS_PROMOTE = ("https://cloud.google.com/sdk/gcloud/reference/deploy/releases/promote",)
DOCS_RELEASE_DESCRIBE = (
    "https://cloud.google.com/sdk/gcloud/reference/deploy/releases/describe",
)
DOCS_ROLLOUTS_LIST = ("https://cloud.google.com/sdk/gcloud/reference/deploy/rollouts/list",)
DOCS_ROLLBACK = ("https://cloud.google.com/sdk/gcloud/reference/deploy/targets/rollback",)
DOCS_APPLY = ("https://cloud.google.com/deploy/docs/create-pipeline",)

_SUCCEEDED = {"succeeded", "success", "succeeded_rollout"}


class ListPipelines(BaseModel):
    region: str = ""


class PromoteRelease(BaseModel):
    pipeline: str = Field(..., description="Existing Cloud Deploy delivery pipeline name")
    release: str = Field(..., description="Existing release to promote")
    to_target: str = Field(
        default="",
        description="Destination target to promote the release into",
    )
    region: str = ""


class Rollback(BaseModel):
    pipeline: str = Field(..., description="Existing Cloud Deploy delivery pipeline name")
    target: str = Field(..., description="Target to roll back")
    release: str = Field(
        default="",
        description="Optional release to roll back to; omit to use the last successful release",
    )
    region: str = ""


class CreatePipeline(BaseModel):
    pipeline: str = Field(..., description="Delivery pipeline name the user asked to create")
    region: str = ""


def _clip(text: str) -> str:
    return (text or "").strip()[:500]


def _err(result: runner.RunResult) -> str:
    return _clip(result.stderr or result.stdout)


def _fail(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, _clip(message))


def _unsupported(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.NOT_SUPPORTED, resource, _clip(message))


def _not_found(text: str) -> bool:
    lowered = text.lower()
    return "not found" in lowered or "not_found" in lowered or "was not found" in lowered


def _already_exists(text: str) -> bool:
    lowered = text.lower()
    return "already exists" in lowered or "alreadyexists" in lowered.replace("_", "")


def _region(raw: str, ctx: RunContext) -> str:
    return validate.check("location", raw or ctx.region)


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


def _last_segment(value: str) -> str:
    return (value or "").rstrip("/").split("/")[-1]


def _describe_pipeline(project: str, region: str, pipeline: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "deploy",
            "delivery-pipelines",
            "describe",
            pipeline,
            f"--region={region}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )


def _describe_release(project: str, region: str, pipeline: str, release: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "deploy",
            "releases",
            "describe",
            release,
            f"--delivery-pipeline={pipeline}",
            f"--region={region}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )


def _list_rollouts(project: str, region: str, pipeline: str, release: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "deploy",
            "rollouts",
            "list",
            f"--release={release}",
            f"--delivery-pipeline={pipeline}",
            f"--region={region}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )


def _pipeline_missing_message(pipeline: str, region: str) -> str:
    return (
        f"Cloud Deploy pipeline '{pipeline}' was not found in region '{region}'. "
        "This plugin only works with an existing pipeline. Create the pipeline, "
        "targets, and first release in the Cloud console or with `gcloud deploy apply`, "
        "then retry list/promote/rollback. "
        "See https://cloud.google.com/deploy/docs/create-pipeline."
    )


def _rollout_target(row: dict[str, Any]) -> str:
    for key in ("targetId", "target_id", "target"):
        value = row.get(key)
        if isinstance(value, str) and value:
            return _last_segment(value)
    metadata = row.get("metadata")
    if isinstance(metadata, dict):
        name = str(metadata.get("name") or "")
        if name:
            return _last_segment(name)
    return ""


def _rollout_state(row: dict[str, Any]) -> str:
    return str(row.get("state") or row.get("rolloutState") or "").strip()


def _active_release_on_target(info: dict[str, Any], target: str) -> str:
    targets = info.get("targets") or info.get("targetArtifacts") or []
    if isinstance(targets, dict):
        targets = list(targets.values())
    if not isinstance(targets, list):
        return ""
    for item in targets:
        if not isinstance(item, dict):
            continue
        name = _last_segment(str(item.get("target") or item.get("name") or item.get("targetId") or ""))
        if name != target:
            continue
        release = item.get("release") or item.get("activeRelease") or item.get("latestRelease") or ""
        if isinstance(release, dict):
            release = release.get("name") or release.get("release") or ""
        return _last_segment(str(release))
    return ""


@action(
    "cloud_deploy.list_pipelines",
    params=ListPipelines,
    summary=(
        "List existing Cloud Deploy delivery pipelines in a region. "
        "Use this before promote release or rollback. Does not create pipelines."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=False,
    docs=DOCS_LIST,
)
def list_pipelines(p: ListPipelines, ctx: RunContext) -> ActionResult:
    action_name = "cloud_deploy.list_pipelines"
    try:
        project = validate.check("project", ctx.project)
        region = _region(p.region, ctx)
    except ValidationError as exc:
        return _fail(action_name, "", str(exc))

    listed = runner.run_gcloud(
        [
            "deploy",
            "delivery-pipelines",
            "list",
            f"--region={region}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )
    if not listed.ok:
        return _fail(action_name, region, _err(listed))
    data = _parse_json(listed.stdout) if listed.stdout.strip() else []
    if listed.stdout.strip() and data is None:
        return _fail(action_name, region, "pipeline list returned invalid JSON")
    pipelines = []
    for row in _as_list(data):
        name = _last_segment(str(row.get("name") or row.get("uid") or ""))
        pipelines.append(
            {
                "name": name,
                "description": str(row.get("description") or ""),
            }
        )
    return ActionResult(
        action_name,
        Status.OK,
        region,
        f"{len(pipelines)} Cloud Deploy pipeline(s) in {region}",
        {"pipelines": pipelines, "region": region},
    )


@action(
    "cloud_deploy.promote_release",
    params=PromoteRelease,
    summary=(
        "Promote an existing Cloud Deploy release to the next target or to "
        "to_target. The delivery pipeline must already exist. PAID because "
        "the rolled-out workload can bill."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=True,
    docs=DOCS_PROMOTE + DOCS_PIPELINE_DESCRIBE + DOCS_RELEASE_DESCRIBE + DOCS_ROLLOUTS_LIST,
)
def promote_release(p: PromoteRelease, ctx: RunContext) -> ActionResult:
    action_name = "cloud_deploy.promote_release"
    try:
        project = validate.check("project", ctx.project)
        pipeline = validate.check("resource", p.pipeline)
        release = validate.check("resource", p.release)
        region = _region(p.region, ctx)
        to_target = ""
        if p.to_target:
            to_target = validate.check("resource", p.to_target)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "pipeline", ""), str(exc))

    described = _describe_pipeline(project, region, pipeline)
    if not described.ok:
        if _not_found(_err(described)):
            return _fail(action_name, pipeline, _pipeline_missing_message(pipeline, region))
        return _fail(action_name, pipeline, _err(described))
    pipeline_info = _parse_json(described.stdout)
    if not isinstance(pipeline_info, dict):
        return _fail(action_name, pipeline, "pipeline describe returned invalid JSON")

    release_info = _describe_release(project, region, pipeline, release)
    if not release_info.ok:
        if _not_found(_err(release_info)):
            return _fail(
                action_name,
                release,
                (
                    f"Cloud Deploy release '{release}' was not found on pipeline '{pipeline}'. "
                    "Create the release first with `gcloud deploy releases create`, then promote it."
                ),
            )
        return _fail(action_name, release, _err(release_info))
    if not isinstance(_parse_json(release_info.stdout), dict):
        return _fail(action_name, release, "release describe returned invalid JSON")

    if to_target:
        current = _active_release_on_target(pipeline_info, to_target)
        if current == release:
            return ActionResult(
                action_name,
                Status.EXISTS_OWNED,
                release,
                f"Release '{release}' is already active on target '{to_target}'",
                {"pipeline": pipeline, "to_target": to_target},
            )
        rollouts = _list_rollouts(project, region, pipeline, release)
        if rollouts.ok:
            data = _parse_json(rollouts.stdout) if rollouts.stdout.strip() else []
            for row in _as_list(data):
                if _rollout_target(row) == to_target and _rollout_state(row).lower() in _SUCCEEDED:
                    return ActionResult(
                        action_name,
                        Status.EXISTS_OWNED,
                        release,
                        f"Release '{release}' already has a successful rollout to '{to_target}'",
                        {"pipeline": pipeline, "to_target": to_target},
                    )
        elif not _not_found(_err(rollouts)):
            return _fail(action_name, release, _err(rollouts))

    cmd = [
        "deploy",
        "releases",
        "promote",
        f"--release={release}",
        f"--delivery-pipeline={pipeline}",
        f"--region={region}",
        f"--project={project}",
        "--format=json",
        "--quiet",
    ]
    if to_target:
        cmd.append(f"--to-target={to_target}")

    promoted = runner.run_gcloud(cmd)
    if promoted.ok:
        payload = _parse_json(promoted.stdout) if promoted.stdout.strip() else {}
        rollout = ""
        if isinstance(payload, dict):
            rollout = _last_segment(str(payload.get("name") or payload.get("rollout") or ""))
        return ActionResult(
            action_name,
            Status.UPDATED,
            release,
            f"Release '{release}' promotion started on pipeline '{pipeline}'",
            {"pipeline": pipeline, "to_target": to_target, "rollout": rollout},
        )
    err = _err(promoted)
    if _already_exists(err) or "already" in err.lower():
        return ActionResult(
            action_name,
            Status.EXISTS_OWNED,
            release,
            f"Release '{release}' is already promoted",
            {"pipeline": pipeline, "to_target": to_target},
        )
    return _fail(action_name, release, err)


@action(
    "cloud_deploy.rollback",
    params=Rollback,
    summary=(
        "Roll back a Cloud Deploy target on an existing delivery pipeline. "
        "Destructive. Uses gcloud deploy targets rollback."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=False,
    destructive=True,
    docs=DOCS_ROLLBACK + DOCS_PIPELINE_DESCRIBE,
)
def rollback(p: Rollback, ctx: RunContext) -> ActionResult:
    action_name = "cloud_deploy.rollback"
    try:
        project = validate.check("project", ctx.project)
        pipeline = validate.check("resource", p.pipeline)
        target = validate.check("resource", p.target)
        region = _region(p.region, ctx)
        release = ""
        if p.release:
            release = validate.check("resource", p.release)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "pipeline", ""), str(exc))

    described = _describe_pipeline(project, region, pipeline)
    if not described.ok:
        if _not_found(_err(described)):
            return _fail(action_name, pipeline, _pipeline_missing_message(pipeline, region))
        return _fail(action_name, pipeline, _err(described))
    info = _parse_json(described.stdout)
    if not isinstance(info, dict):
        return _fail(action_name, pipeline, "pipeline describe returned invalid JSON")

    if release:
        current = _active_release_on_target(info, target)
        if current == release:
            return ActionResult(
                action_name,
                Status.EXISTS_OWNED,
                target,
                f"Target '{target}' is already on release '{release}'",
                {"pipeline": pipeline, "release": release},
            )

    cmd = [
        "deploy",
        "targets",
        "rollback",
        target,
        f"--delivery-pipeline={pipeline}",
        f"--region={region}",
        f"--project={project}",
        "--format=json",
        "--quiet",
    ]
    if release:
        cmd.append(f"--release={release}")

    rolled = runner.run_gcloud(cmd)
    if rolled.ok:
        payload = _parse_json(rolled.stdout) if rolled.stdout.strip() else {}
        rollout = ""
        if isinstance(payload, dict):
            rollout = _last_segment(str(payload.get("name") or ""))
        return ActionResult(
            action_name,
            Status.UPDATED,
            target,
            f"Rollback started for target '{target}' on pipeline '{pipeline}'",
            {"pipeline": pipeline, "release": release, "rollout": rollout},
        )
    err = _err(rolled)
    if "already" in err.lower():
        return ActionResult(
            action_name,
            Status.EXISTS_OWNED,
            target,
            f"Target '{target}' is already rolled back",
            {"pipeline": pipeline, "release": release},
        )
    return _fail(action_name, target, err)


@action(
    "cloud_deploy.create_pipeline",
    params=CreatePipeline,
    summary=(
        "Create a Cloud Deploy delivery pipeline. Not supported yet: returns "
        "NOT_SUPPORTED. Create the pipeline outside this tool, then promote "
        "or roll back releases on that existing pipeline."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=False,
    docs=DOCS_APPLY,
)
def create_pipeline(p: CreatePipeline, ctx: RunContext) -> ActionResult:
    action_name = "cloud_deploy.create_pipeline"
    try:
        validate.check("project", ctx.project)
        pipeline = validate.check("resource", p.pipeline)
        _region(p.region, ctx)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "pipeline", ""), str(exc))

    return _unsupported(
        action_name,
        pipeline,
        (
            f"Creating Cloud Deploy pipeline '{pipeline}' is not supported yet. "
            "Missing: this plugin cannot apply skaffold/pipeline YAML or create targets. "
            "Fix: create the delivery pipeline, targets, and first release in the "
            "Cloud console or with `gcloud deploy apply --file=clouddeploy.yaml` "
            f"in project {ctx.project}, then use cloud_deploy.list_pipelines, "
            "cloud_deploy.promote_release, and cloud_deploy.rollback. "
            "See https://cloud.google.com/deploy/docs/create-pipeline."
        ),
    )
