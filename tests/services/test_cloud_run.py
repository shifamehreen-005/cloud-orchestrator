"""Offline tests for the Cloud Run plugin. No real Google Cloud calls."""

from __future__ import annotations

import json

import pytest

from orchestrator_core.registry import RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.services import cloud_run
from orchestrator_core.testing import fake_runner

PROJECT = "demo-project"
REGION = "us-central1"
SERVICE = "hello-svc"
IMAGE = cloud_run.DEFAULT_IMAGE
CTX = RunContext(project=PROJECT, region=REGION)
URL = "https://hello-svc-abc-uc.a.run.app"

DESCRIBE_PREFIX = (
    "gcloud",
    "run",
    "services",
    "describe",
    SERVICE,
    f"--region={REGION}",
    f"--project={PROJECT}",
    "--quiet",
    "--format=json",
)
POLICY_PREFIX = ("gcloud", "run", "services", "get-iam-policy", SERVICE)
DEPLOY_PREFIX = ("gcloud", "run", "deploy", SERVICE)
UPDATE_PREFIX = ("gcloud", "run", "services", "update", SERVICE)
DELETE_PREFIX = (
    "gcloud",
    "run",
    "services",
    "delete",
    SERVICE,
    f"--region={REGION}",
    f"--project={PROJECT}",
    "--quiet",
)

NOT_FOUND = f"ERROR: (gcloud.run.services.describe) Service [{SERVICE}] could not be found in project [{PROJECT}] region [{REGION}]."


def _service_json(*, image: str = IMAGE, env: dict[str, str] | None = None, url: str = URL) -> str:
    env_list = [{"name": k, "value": v} for k, v in (env or {}).items()]
    return json.dumps(
        {
            "apiVersion": "serving.knative.dev/v1",
            "kind": "Service",
            "metadata": {"name": SERVICE},
            "spec": {
                "template": {
                    "spec": {"containers": [{"image": image, "env": env_list}]}
                }
            },
            "status": {"url": url},
        }
    )


def _private_deploy_cmd(image: str = IMAGE, env: dict[str, str] | None = None) -> list[str]:
    cmd = [
        "gcloud",
        "run",
        "deploy",
        SERVICE,
        f"--image={image}",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--quiet",
        "--min-instances=0",
        "--no-allow-unauthenticated",
        "--format=json",
    ]
    if env:
        pairs = ",".join(f"{k}={v}" for k, v in env.items())
        cmd.append(f"--set-env-vars={pairs}")
    return cmd


# --- registration ---


def test_actions_registered_offline_tested():
    for name in (
        "cloud_run.deploy_service",
        "cloud_run.update_env",
        "cloud_run.get_url",
        "cloud_run.delete_service",
    ):
        act = get(name)
        assert act is not None, name
        assert act.maturity.value == "offline_tested"
        assert "run.googleapis.com" in act.apis
    assert get("cloud_run.delete_service").destructive is True
    assert get("cloud_run.get_url").creates is False


# --- deploy_service ---


def test_deploy_success_creates_private_hello_service():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, returncode=1, stderr=NOT_FOUND)
        fr.on(*DEPLOY_PREFIX, stdout=_service_json())
        result = cloud_run.deploy_service(cloud_run.DeployService(service=SERVICE), CTX)
    assert result.status == Status.CREATED
    assert result.resource == SERVICE
    assert result.details["url"] == URL
    assert fr.commands[0] == list(DESCRIBE_PREFIX)
    assert fr.commands[1] == _private_deploy_cmd()
    assert "--allow-unauthenticated" not in fr.commands[1]
    assert "--no-allow-unauthenticated" in fr.commands[1]


def test_deploy_default_image_is_google_hello_container():
    assert cloud_run.DeployService(service=SERVICE).image == (
        "us-docker.pkg.dev/cloudrun/container/hello"
    )


def test_deploy_already_exists_same_image_is_idempotent():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        fr.on(*POLICY_PREFIX, stdout="{}")
        result = cloud_run.deploy_service(cloud_run.DeployService(service=SERVICE), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [
        list(DESCRIBE_PREFIX),
        [*POLICY_PREFIX, f"--region={REGION}", f"--project={PROJECT}", "--quiet", "--format=json"],
    ]


def test_deploy_existing_service_new_image_updates():
    new_image = "us-docker.pkg.dev/cloudrun/container/hello:v2"
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json(image=IMAGE))
        fr.on(*POLICY_PREFIX, stdout="{}")
        fr.on(*DEPLOY_PREFIX, stdout=_service_json(image=new_image))
        result = cloud_run.deploy_service(
            cloud_run.DeployService(service=SERVICE, image=new_image, replaces=IMAGE), CTX
        )
    assert result.status == Status.UPDATED
    assert fr.commands[2] == _private_deploy_cmd(image=new_image)


def test_deploy_failure_returns_failed():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, returncode=1, stderr=NOT_FOUND)
        fr.on(*DEPLOY_PREFIX, returncode=1, stderr="ERROR: permission denied")
        result = cloud_run.deploy_service(cloud_run.DeployService(service=SERVICE), CTX)
    assert result.status == Status.FAILED
    assert "permission denied" in result.message


def test_deploy_bad_name_rejected_without_gcloud():
    with fake_runner(strict=True) as fr:
        result = cloud_run.deploy_service(cloud_run.DeployService(service="--evil"), CTX)
    assert result.status == Status.FAILED
    assert "invalid resource name" in result.message
    assert fr.commands == []


def test_deploy_bad_image_rejected_without_gcloud():
    with fake_runner(strict=True) as fr:
        result = cloud_run.deploy_service(
            cloud_run.DeployService(service=SERVICE, image="evil image; rm -rf /"), CTX
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_deploy_public_without_approval_needs_approval():
    with fake_runner(strict=True) as fr:
        result = cloud_run.deploy_service(
            cloud_run.DeployService(service=SERVICE, public=True), CTX
        )
    assert result.status == Status.NEEDS_APPROVAL
    assert fr.commands == []


def test_deploy_public_with_approval_uses_allow_unauthenticated():
    ctx = RunContext(
        project=PROJECT, region=REGION, approved=frozenset({"cloud_run.deploy_service"})
    )
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, returncode=1, stderr=NOT_FOUND)
        fr.on(*DEPLOY_PREFIX, stdout=_service_json())
        result = cloud_run.deploy_service(
            cloud_run.DeployService(service=SERVICE, public=True), ctx
        )
    assert result.status == Status.CREATED
    assert "--allow-unauthenticated" in fr.commands[1]
    assert "--no-allow-unauthenticated" not in fr.commands[1]


def test_deploy_with_env_sets_vars_on_create():
    env = {"COLOR": "blue"}
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, returncode=1, stderr=NOT_FOUND)
        fr.on(*DEPLOY_PREFIX, stdout=_service_json(env=env))
        result = cloud_run.deploy_service(
            cloud_run.DeployService(service=SERVICE, env=env), CTX
        )
    assert result.status == Status.CREATED
    assert fr.commands[1] == _private_deploy_cmd(env=env)
    assert "--set-env-vars=COLOR=blue" in fr.commands[1]


def test_deploy_with_env_on_existing_service_updates_vars():
    env = {"COLOR": "green"}
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json(env={"COLOR": "blue"}))
        fr.on(*POLICY_PREFIX, stdout="{}")
        fr.on(*DEPLOY_PREFIX, stdout=_service_json(env=env))
        result = cloud_run.deploy_service(
            cloud_run.DeployService(service=SERVICE, env=env), CTX
        )
    assert result.status == Status.UPDATED
    assert "--update-env-vars=COLOR=green" in fr.commands[2]
    assert "--set-env-vars=COLOR=green" not in fr.commands[2]


def test_deploy_exact_command_includes_project_quiet_and_region_from_ctx():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, returncode=1, stderr=NOT_FOUND)
        fr.on(*DEPLOY_PREFIX, stdout=_service_json())
        cloud_run.deploy_service(
            cloud_run.DeployService(service=SERVICE, region=""), CTX
        )
    assert fr.commands[1] == _private_deploy_cmd()


# --- update_env ---


def test_update_env_success():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        fr.on(*UPDATE_PREFIX, stdout=_service_json(env={"COLOR": "blue"}))
        result = cloud_run.update_env(
            cloud_run.UpdateEnv(service=SERVICE, env={"COLOR": "blue"}), CTX
        )
    assert result.status == Status.UPDATED
    assert result.details["keys"] == ["COLOR"]
    assert "blue" not in result.message
    assert fr.commands[1] == [
        "gcloud",
        "run",
        "services",
        "update",
        SERVICE,
        "--update-env-vars=COLOR=blue",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]


def test_update_env_already_set_is_idempotent():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json(env={"COLOR": "blue"}))
        result = cloud_run.update_env(
            cloud_run.UpdateEnv(service=SERVICE, env={"COLOR": "blue"}), CTX
        )
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [list(DESCRIBE_PREFIX)]


def test_update_env_missing_service_fails():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, returncode=1, stderr=NOT_FOUND)
        result = cloud_run.update_env(
            cloud_run.UpdateEnv(service=SERVICE, env={"COLOR": "blue"}), CTX
        )
    assert result.status == Status.FAILED
    assert "could not be found" in result.message
    assert fr.commands == [list(DESCRIBE_PREFIX)]


def test_update_env_gcloud_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        fr.on(*UPDATE_PREFIX, returncode=1, stderr="ERROR: quota exceeded")
        result = cloud_run.update_env(
            cloud_run.UpdateEnv(service=SERVICE, env={"COLOR": "blue"}), CTX
        )
    assert result.status == Status.FAILED
    assert "quota exceeded" in result.message


def test_update_env_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = cloud_run.update_env(
            cloud_run.UpdateEnv(service="Bad_Name", env={"COLOR": "blue"}), CTX
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_update_env_rejects_reserved_port_and_commas():
    with fake_runner(strict=True) as fr:
        port = cloud_run.update_env(
            cloud_run.UpdateEnv(service=SERVICE, env={"PORT": "8080"}), CTX
        )
        comma = cloud_run.update_env(
            cloud_run.UpdateEnv(service=SERVICE, env={"COLOR": "a,b"}), CTX
        )
    assert port.status == Status.FAILED
    assert comma.status == Status.FAILED
    assert fr.commands == []


# --- get_url ---


def test_get_url_success():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        result = cloud_run.get_url(cloud_run.GetUrl(service=SERVICE), CTX)
    assert result.status == Status.OK
    assert result.details["url"] == URL
    assert result.message == URL
    assert fr.commands == [list(DESCRIBE_PREFIX)]


def test_get_url_already_exists_read_is_ok():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        first = cloud_run.get_url(cloud_run.GetUrl(service=SERVICE), CTX)
        second = cloud_run.get_url(cloud_run.GetUrl(service=SERVICE), CTX)
    assert first.status == Status.OK
    assert second.status == Status.OK


def test_get_url_missing_service_fails():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, returncode=1, stderr=NOT_FOUND)
        result = cloud_run.get_url(cloud_run.GetUrl(service=SERVICE), CTX)
    assert result.status == Status.FAILED
    assert "could not be found" in result.message


def test_get_url_failure_without_url_in_json():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=json.dumps({"status": {}}))
        result = cloud_run.get_url(cloud_run.GetUrl(service=SERVICE), CTX)
    assert result.status == Status.FAILED


def test_get_url_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = cloud_run.get_url(cloud_run.GetUrl(service="../etc"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- delete_service ---


def test_delete_success():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        fr.on(*DELETE_PREFIX, returncode=0)
        result = cloud_run.delete_service(cloud_run.DeleteService(service=SERVICE), CTX)
    assert result.status == Status.DELETED
    assert fr.commands[0] == list(DESCRIBE_PREFIX)
    assert fr.commands[1] == list(DELETE_PREFIX)


def test_delete_already_absent_is_idempotent():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, returncode=1, stderr=NOT_FOUND)
        result = cloud_run.delete_service(cloud_run.DeleteService(service=SERVICE), CTX)
    assert result.status == Status.DELETED
    assert fr.commands == [list(DESCRIBE_PREFIX)]


def test_delete_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        fr.on(*DELETE_PREFIX, returncode=1, stderr="ERROR: permission denied")
        result = cloud_run.delete_service(cloud_run.DeleteService(service=SERVICE), CTX)
    assert result.status == Status.FAILED
    assert "permission denied" in result.message


def test_delete_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = cloud_run.delete_service(cloud_run.DeleteService(service=""), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_delete_exact_command_list():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        fr.on(*DELETE_PREFIX)
        cloud_run.delete_service(cloud_run.DeleteService(service=SERVICE), CTX)
    assert fr.commands[1] == [
        "gcloud",
        "run",
        "services",
        "delete",
        SERVICE,
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_handlers_never_enable_apis():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, returncode=1, stderr=NOT_FOUND)
        fr.on(*DEPLOY_PREFIX, stdout=_service_json())
        cloud_run.deploy_service(cloud_run.DeployService(service=SERVICE), CTX)
    for cmd in fr.commands:
        assert cmd[:3] != ["gcloud", "services", "enable"]
        assert "enable" not in cmd


@pytest.mark.parametrize(
    "bad",
    ["Hello", "hello_svc", "-hello", "hello-"],
)
def test_service_names_must_match_resource_rules(bad):
    with fake_runner(strict=True) as fr:
        result = cloud_run.get_url(cloud_run.GetUrl(service=bad), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_a_service_that_vanished_on_its_own_was_not_deleted_by_us():
    with fake_runner() as fake:
        fake.on("gcloud", "run", "services", "describe", stdout="{}")
        fake.on("gcloud", "run", "services", "delete", returncode=1, stderr=f"ERROR: (gcloud.run.services.delete) Service [{SERVICE}] could not be found.")
        result = cloud_run.delete_service(cloud_run.DeleteService(service=SERVICE), CTX)
    assert "already gone" in result.message


# --- a service that is already public ---


def _policy(*members: str) -> str:
    return json.dumps({"bindings": [{"role": "roles/run.invoker", "members": list(members)}]})


@pytest.mark.parametrize("image", [IMAGE, "gcr.io/demo/new:1"])
@pytest.mark.parametrize("who", ["allUsers", "allAuthenticatedUsers"])
def test_a_public_service_is_not_reported_as_private(image, who):
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        fr.on(*POLICY_PREFIX, stdout=_policy("user:ana@example.com", who))
        result = cloud_run.deploy_service(cloud_run.DeployService(service=SERVICE, image=image), CTX)
    assert result.status == Status.FAILED
    assert result.message.startswith("already there, but different: ")
    assert "on the internet" in result.message or "Google account" in result.message
    assert [c[1:4] for c in fr.commands] == [["run", "services", "describe"], ["run", "services", "get-iam-policy"]]


def test_a_service_open_without_an_access_check_is_public_too():
    data = json.loads(_service_json())
    data["metadata"]["annotations"] = {"run.googleapis.com/invoker-iam-disabled": "true"}
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=json.dumps(data))
        fr.on(*POLICY_PREFIX, stdout=_policy())
        result = cloud_run.deploy_service(cloud_run.DeployService(service=SERVICE), CTX)
    assert result.status == Status.FAILED


@pytest.mark.parametrize("answer", [{"returncode": 1, "stderr": "PERMISSION_DENIED"}, {"stdout": "not json"}, {"stdout": ""}])
def test_access_that_cannot_be_checked_is_said_and_nothing_changes(answer):
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json())
        fr.on(*POLICY_PREFIX, **answer)
        result = cloud_run.deploy_service(cloud_run.DeployService(service=SERVICE), CTX)
    assert result.status == Status.FAILED
    assert "could not check" in result.message and "Nothing was changed" in result.message


def test_settings_that_stay_are_named_without_their_values():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_PREFIX, stdout=_service_json(env={"OLD_KEY": "zqx-9"}))
        fr.on(*POLICY_PREFIX, stdout="{}")
        fr.on(*DEPLOY_PREFIX, stdout=_service_json())
        result = cloud_run.deploy_service(cloud_run.DeployService(service=SERVICE, env={"COLOR": "blue"}), CTX)
    assert result.status == Status.UPDATED
    assert "OLD_KEY" in result.message and "zqx-9" not in str(result)
