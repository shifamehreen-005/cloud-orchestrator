"""Offline tests for the Cloud Deploy plugin. No real Google Cloud calls."""
from __future__ import annotations

import json

from orchestrator_core.registry import Cost, Maturity, RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.services import cloud_deploy
from orchestrator_core.testing import fake_runner

PROJECT = "demo-proj-1"
REGION = "us-central1"
PIPELINE = "app-pipe"
RELEASE = "rel-1"
TARGET = "prod"
CTX = RunContext(project=PROJECT, region=REGION)

LIST_PIPELINES = (
    "gcloud",
    "deploy",
    "delivery-pipelines",
    "list",
    f"--region={REGION}",
    f"--project={PROJECT}",
    "--format=json",
    "--quiet",
)
DESCRIBE_PIPELINE = ("gcloud", "deploy", "delivery-pipelines", "describe", PIPELINE)
DESCRIBE_RELEASE = ("gcloud", "deploy", "releases", "describe", RELEASE)
LIST_ROLLOUTS = ("gcloud", "deploy", "rollouts", "list")
PROMOTE = ("gcloud", "deploy", "releases", "promote")
ROLLBACK = ("gcloud", "deploy", "targets", "rollback", TARGET)

PIPELINE_NOT_FOUND = (
    f"ERROR: (gcloud.deploy.delivery-pipelines.describe) NOT_FOUND: "
    f"Pipeline '{PIPELINE}' not found"
)
RELEASE_NOT_FOUND = (
    f"ERROR: (gcloud.deploy.releases.describe) NOT_FOUND: Release '{RELEASE}' not found"
)


def _pipelines_json() -> str:
    return json.dumps(
        [
            {
                "name": f"projects/{PROJECT}/locations/{REGION}/deliveryPipelines/{PIPELINE}",
                "description": "demo",
            }
        ]
    )


def _pipeline_json(*, active_release: str = "") -> str:
    payload = {
        "name": f"projects/{PROJECT}/locations/{REGION}/deliveryPipelines/{PIPELINE}",
        "targets": [],
    }
    if active_release:
        payload["targets"] = [{"targetId": TARGET, "release": active_release}]
    return json.dumps(payload)


def _release_json() -> str:
    return json.dumps(
        {"name": f"projects/{PROJECT}/locations/{REGION}/deliveryPipelines/{PIPELINE}/releases/{RELEASE}"}
    )


def test_actions_are_registered_paid_experimental():
    for name in (
        "cloud_deploy.list_pipelines",
        "cloud_deploy.promote_release",
        "cloud_deploy.rollback",
        "cloud_deploy.create_pipeline",
    ):
        spec = get(name)
        assert spec is not None, name
        assert spec.cost == Cost.PAID
        assert spec.maturity == Maturity.EXPERIMENTAL
        assert spec.needs_approval is True
        assert spec.apis == ("clouddeploy.googleapis.com",)
        assert spec.docs
    assert get("cloud_deploy.rollback").destructive is True
    assert get("cloud_deploy.list_pipelines").creates is False
    assert "promote" in get("cloud_deploy.promote_release").summary.lower()
    assert "release" in get("cloud_deploy.promote_release").summary.lower()


def test_list_pipelines_success_and_rerun():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_PIPELINES, stdout=_pipelines_json())
        first = cloud_deploy.list_pipelines(cloud_deploy.ListPipelines(), CTX)
        second = cloud_deploy.list_pipelines(cloud_deploy.ListPipelines(), CTX)
    assert first.status == Status.OK
    assert second.status == Status.OK
    assert first.details["pipelines"][0]["name"] == PIPELINE
    assert fr.commands[0] == list(LIST_PIPELINES)
    assert fr.commands[1] == list(LIST_PIPELINES)


def test_list_pipelines_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_PIPELINES, returncode=1, stderr="ERROR: permission denied")
        result = cloud_deploy.list_pipelines(cloud_deploy.ListPipelines(), CTX)
    assert result.status == Status.FAILED
    assert "permission denied" in result.message


def test_list_pipelines_bad_region_rejected():
    with fake_runner(strict=True) as fr:
        result = cloud_deploy.list_pipelines(cloud_deploy.ListPipelines(region="Not A Region"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_promote_success_exact_command():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PIPELINE, stdout=_pipeline_json())
        fr.on(*DESCRIBE_RELEASE, stdout=_release_json())
        fr.on(*LIST_ROLLOUTS, stdout="[]")
        fr.on(*PROMOTE, stdout=json.dumps({"name": "rollout-1"}))
        result = cloud_deploy.promote_release(
            cloud_deploy.PromoteRelease(pipeline=PIPELINE, release=RELEASE, to_target=TARGET),
            CTX,
        )
    assert result.status == Status.UPDATED
    assert fr.commands[0] == [
        "gcloud",
        "deploy",
        "delivery-pipelines",
        "describe",
        PIPELINE,
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[1] == [
        "gcloud",
        "deploy",
        "releases",
        "describe",
        RELEASE,
        f"--delivery-pipeline={PIPELINE}",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[2] == [
        "gcloud",
        "deploy",
        "rollouts",
        "list",
        f"--release={RELEASE}",
        f"--delivery-pipeline={PIPELINE}",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[3] == [
        "gcloud",
        "deploy",
        "releases",
        "promote",
        f"--release={RELEASE}",
        f"--delivery-pipeline={PIPELINE}",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
        f"--to-target={TARGET}",
    ]


def test_promote_already_active_is_idempotent():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PIPELINE, stdout=_pipeline_json(active_release=RELEASE))
        fr.on(*DESCRIBE_RELEASE, stdout=_release_json())
        result = cloud_deploy.promote_release(
            cloud_deploy.PromoteRelease(pipeline=PIPELINE, release=RELEASE, to_target=TARGET),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert not any(cmd[:4] == list(PROMOTE) for cmd in fr.commands)


def test_promote_missing_pipeline_explains_fix():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PIPELINE, returncode=1, stderr=PIPELINE_NOT_FOUND)
        result = cloud_deploy.promote_release(
            cloud_deploy.PromoteRelease(pipeline=PIPELINE, release=RELEASE, to_target=TARGET),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "gcloud deploy apply" in result.message
    assert "existing pipeline" in result.message


def test_promote_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PIPELINE, stdout=_pipeline_json())
        fr.on(*DESCRIBE_RELEASE, stdout=_release_json())
        fr.on(*LIST_ROLLOUTS, stdout="[]")
        fr.on(*PROMOTE, returncode=1, stderr="ERROR: promotion failed")
        result = cloud_deploy.promote_release(
            cloud_deploy.PromoteRelease(pipeline=PIPELINE, release=RELEASE, to_target=TARGET),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "promotion failed" in result.message


def test_promote_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = cloud_deploy.promote_release(
            cloud_deploy.PromoteRelease(pipeline="Bad_Pipe", release=RELEASE),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_rollback_success_exact_command():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PIPELINE, stdout=_pipeline_json(active_release="rel-2"))
        fr.on(*ROLLBACK, stdout=json.dumps({"name": "rollback-1"}))
        result = cloud_deploy.rollback(
            cloud_deploy.Rollback(pipeline=PIPELINE, target=TARGET, release=RELEASE),
            CTX,
        )
    assert result.status == Status.UPDATED
    assert fr.commands[-1] == [
        "gcloud",
        "deploy",
        "targets",
        "rollback",
        TARGET,
        f"--delivery-pipeline={PIPELINE}",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
        f"--release={RELEASE}",
    ]


def test_rollback_already_on_release_is_idempotent():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PIPELINE, stdout=_pipeline_json(active_release=RELEASE))
        result = cloud_deploy.rollback(
            cloud_deploy.Rollback(pipeline=PIPELINE, target=TARGET, release=RELEASE),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert not any(cmd[:4] == list(ROLLBACK) for cmd in fr.commands)


def test_rollback_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PIPELINE, stdout=_pipeline_json())
        fr.on(*ROLLBACK, returncode=1, stderr="ERROR: rollback failed")
        result = cloud_deploy.rollback(
            cloud_deploy.Rollback(pipeline=PIPELINE, target=TARGET),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "rollback failed" in result.message


def test_rollback_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = cloud_deploy.rollback(
            cloud_deploy.Rollback(pipeline=PIPELINE, target="--prod"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_pipeline_not_supported_explains_fix():
    with fake_runner(strict=True) as fr:
        result = cloud_deploy.create_pipeline(
            cloud_deploy.CreatePipeline(pipeline=PIPELINE),
            CTX,
        )
    assert result.status == Status.NOT_SUPPORTED
    assert "not supported" in result.message.lower()
    assert "gcloud deploy apply" in result.message
    assert "cloud_deploy.promote_release" in result.message
    assert fr.commands == []


def test_create_pipeline_rerun_still_not_supported():
    with fake_runner(strict=True) as fr:
        first = cloud_deploy.create_pipeline(cloud_deploy.CreatePipeline(pipeline=PIPELINE), CTX)
        second = cloud_deploy.create_pipeline(cloud_deploy.CreatePipeline(pipeline=PIPELINE), CTX)
    assert first.status == Status.NOT_SUPPORTED
    assert second.status == Status.NOT_SUPPORTED
    assert fr.commands == []


def test_create_pipeline_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = cloud_deploy.create_pipeline(cloud_deploy.CreatePipeline(pipeline="PIPE"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_pipeline_does_not_call_gcloud_create():
    with fake_runner(strict=True) as fr:
        cloud_deploy.create_pipeline(cloud_deploy.CreatePipeline(pipeline=PIPELINE), CTX)
    assert fr.commands == []


def test_handlers_never_enable_apis():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_PIPELINES, stdout="[]")
        cloud_deploy.list_pipelines(cloud_deploy.ListPipelines(), CTX)
    for cmd in fr.commands:
        assert cmd[:3] != ["gcloud", "services", "enable"]
