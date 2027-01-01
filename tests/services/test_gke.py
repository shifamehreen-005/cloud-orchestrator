"""Offline tests for the GKE plugin. No real Google Cloud calls."""
from __future__ import annotations

import json
import os

import pytest

from orchestrator_core.registry import Cost, Maturity, RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.services import gke
from orchestrator_core.testing import fake_runner

PROJECT = "demo-proj-1"
REGION = "us-central1"
CLUSTER = "apps-cluster"
RELEASE = "web-release"
CHART = "nginx"
REPO = "https://charts.example.com/stable"
OCI = "oci://us-docker.pkg.dev/demo-proj-1/charts/nginx"
DEPLOY = "web"
NS = "default"
CTX = RunContext(project=PROJECT, region=REGION)

DESCRIBE = (
    "gcloud",
    "container",
    "clusters",
    "describe",
    CLUSTER,
    f"--region={REGION}",
    f"--project={PROJECT}",
    "--format=json",
    "--quiet",
)
CREATE = (
    "gcloud",
    "container",
    "clusters",
    "create-auto",
    CLUSTER,
)
DELETE = (
    "gcloud",
    "container",
    "clusters",
    "delete",
    CLUSTER,
)
CREDS = (
    "gcloud",
    "container",
    "clusters",
    "get-credentials",
    CLUSTER,
)
NOT_FOUND = (
    "ERROR: (gcloud.container.clusters.describe) ResponseError: code=404, "
    f"message=Not found: projects/{PROJECT}/locations/{REGION}/clusters/{CLUSTER}."
)
ALREADY = (
    "ERROR: (gcloud.container.clusters.create-auto) ResponseError: code=409, "
    f"message=Already exists: projects/{PROJECT}/locations/{REGION}/clusters/{CLUSTER}."
)


@pytest.fixture(autouse=True)
def _clis_present(monkeypatch):
    monkeypatch.setattr(gke, "_which", lambda name: f"/usr/bin/{name}")


def _cluster_json() -> str:
    return json.dumps({"name": CLUSTER, "status": "RUNNING", "location": REGION})


def _deploy_json(replicas: int) -> str:
    return json.dumps({"metadata": {"name": DEPLOY}, "spec": {"replicas": replicas}})


def test_actions_are_registered_paid_experimental_and_need_approval():
    names = [
        "gke.create_autopilot_cluster",
        "gke.helm_install",
        "gke.scale_deployment",
        "gke.delete_cluster",
    ]
    for name in names:
        spec = get(name)
        assert spec is not None, name
        assert spec.cost == Cost.PAID
        assert spec.maturity == Maturity.EXPERIMENTAL
        assert spec.maturity != Maturity.STABLE
        assert spec.needs_approval is True
        assert spec.apis == ("container.googleapis.com",)
        assert spec.docs
    assert get("gke.delete_cluster").destructive is True
    assert "container cluster" in get("gke.create_autopilot_cluster").summary.lower()


def test_create_success_exact_commands_and_temp_kubeconfig():
    home_kube = os.path.expanduser("~/.kube/config")
    before = os.path.exists(home_kube)
    with fake_runner() as fr:
        fr.on(*DESCRIBE, returncode=1, stderr=NOT_FOUND)
        result = gke.create_autopilot_cluster(
            gke.CreateAutopilotCluster(cluster=CLUSTER),
            CTX,
        )
    assert result.status == Status.CREATED
    assert result.resource == CLUSTER
    assert fr.commands[0] == list(DESCRIBE)
    assert fr.commands[1] == [
        "gcloud",
        "container",
        "clusters",
        "create-auto",
        CLUSTER,
        f"--region={REGION}",
        "--release-channel=regular",
        f"--project={PROJECT}",
        "--quiet",
    ]
    env = fr.calls[1]["env"]
    assert env is not None
    assert env["KUBECONFIG"]
    assert env["KUBECONFIG"] != home_kube
    assert os.path.exists(home_kube) is before


def test_create_already_exists():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        result = gke.create_autopilot_cluster(
            gke.CreateAutopilotCluster(cluster=CLUSTER),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [list(DESCRIBE)]


def test_create_already_exists_on_create_race():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, returncode=1, stderr=NOT_FOUND)
        fr.on(*CREATE, returncode=1, stderr=ALREADY)
        calls = {"n": 0}
        original = fr.__call__

        def wrapped(args, stdin, timeout, env):
            if list(args[:4]) == ["gcloud", "container", "clusters", "describe"]:
                calls["n"] += 1
                if calls["n"] > 1:
                    fr.on(*DESCRIBE, stdout=_cluster_json())
            return original(args, stdin, timeout, env)

        from orchestrator_core import runner

        runner.set_backend(wrapped)
        result = gke.create_autopilot_cluster(
            gke.CreateAutopilotCluster(cluster=CLUSTER),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED


def test_create_failure():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, returncode=1, stderr=NOT_FOUND)
        fr.on(*CREATE, returncode=1, stderr="ERROR: quota exceeded")
        result = gke.create_autopilot_cluster(
            gke.CreateAutopilotCluster(cluster=CLUSTER),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "quota exceeded" in result.message


@pytest.mark.parametrize("bad", ["", "-cluster", "Apps", "goog;rm", "a" * 41, "has_under"])
def test_create_rejects_bad_name(bad):
    with fake_runner() as fr:
        result = gke.create_autopilot_cluster(
            gke.CreateAutopilotCluster(cluster=bad),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_helm_install_repo_chart_exact_commands():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        fr.on("helm", "status", RELEASE, returncode=1, stderr="Error: release: not found")
        result = gke.helm_install(
            gke.HelmInstall(
                cluster=CLUSTER,
                release=RELEASE,
                chart=CHART,
                repo_url=REPO,
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands[0] == list(DESCRIBE)
    assert fr.commands[1] == [
        "gcloud",
        "container",
        "clusters",
        "get-credentials",
        CLUSTER,
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--quiet",
    ]
    assert fr.commands[2] == [
        "helm",
        "status",
        RELEASE,
        f"--namespace={NS}",
        "--output=json",
    ]
    assert fr.commands[3] == [
        "helm",
        "upgrade",
        "--install",
        RELEASE,
        CHART,
        f"--namespace={NS}",
        "--create-namespace",
        "--wait",
        f"--repo={REPO}",
    ]
    assert RELEASE != CHART
    for call in fr.calls[1:]:
        assert call["env"]["KUBECONFIG"]
        assert not call["env"]["KUBECONFIG"].endswith("/.kube/config")


def test_helm_install_oci_chart_exact_commands():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        fr.on("helm", "status", RELEASE, returncode=1, stderr="Error: release: not found")
        result = gke.helm_install(
            gke.HelmInstall(cluster=CLUSTER, release=RELEASE, chart=OCI),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands[3][4] == OCI
    assert not any(part.startswith("--repo=") for part in fr.commands[3])


def test_helm_already_exists():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        fr.on("helm", "status", RELEASE, stdout='{"name":"web-release"}')
        result = gke.helm_install(
            gke.HelmInstall(cluster=CLUSTER, release=RELEASE, chart=CHART, repo_url=REPO),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert not any(cmd[:3] == ["helm", "upgrade", "--install"] for cmd in fr.commands)


def test_helm_failure():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        fr.on("helm", "status", RELEASE, returncode=1, stderr="Error: release: not found")
        fr.on("helm", "upgrade", returncode=1, stderr="Error: chart not found")
        result = gke.helm_install(
            gke.HelmInstall(cluster=CLUSTER, release=RELEASE, chart=CHART, repo_url=REPO),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "chart not found" in result.message


def test_helm_missing_returns_not_supported_with_install_steps(monkeypatch):
    monkeypatch.setattr(gke, "_which", lambda name: None if name == "helm" else f"/usr/bin/{name}")
    with fake_runner() as fr:
        result = gke.helm_install(
            gke.HelmInstall(cluster=CLUSTER, release=RELEASE, chart=CHART, repo_url=REPO),
            CTX,
        )
    assert result.status == Status.NOT_SUPPORTED
    assert "helm is not installed" in result.message
    assert "get-helm-3" in result.message
    assert "https://helm.sh/docs/intro/install/" in result.message
    assert fr.commands == []


def test_helm_rejects_bad_release_and_chart():
    with fake_runner() as fr:
        bad_release = gke.helm_install(
            gke.HelmInstall(cluster=CLUSTER, release="-bad", chart=CHART, repo_url=REPO),
            CTX,
        )
        bad_chart = gke.helm_install(
            gke.HelmInstall(cluster=CLUSTER, release=RELEASE, chart="../etc/passwd", repo_url=REPO),
            CTX,
        )
        missing_repo = gke.helm_install(
            gke.HelmInstall(cluster=CLUSTER, release=RELEASE, chart=CHART),
            CTX,
        )
    assert bad_release.status == Status.FAILED
    assert bad_chart.status == Status.FAILED
    assert missing_repo.status == Status.FAILED
    assert fr.commands == []


def test_scale_success_exact_commands():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        fr.on("kubectl", "get", "deployment", DEPLOY, stdout=_deploy_json(1))
        result = gke.scale_deployment(
            gke.ScaleDeployment(cluster=CLUSTER, deployment=DEPLOY, replicas=3),
            CTX,
        )
    assert result.status == Status.UPDATED
    assert fr.commands[-1] == [
        "kubectl",
        "scale",
        "deployment",
        DEPLOY,
        "--replicas=3",
        f"--namespace={NS}",
    ]
    assert fr.commands[-2] == [
        "kubectl",
        "get",
        "deployment",
        DEPLOY,
        f"--namespace={NS}",
        "--output=json",
    ]


def test_scale_already_at_replicas():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        fr.on("kubectl", "get", "deployment", DEPLOY, stdout=_deploy_json(3))
        result = gke.scale_deployment(
            gke.ScaleDeployment(cluster=CLUSTER, deployment=DEPLOY, replicas=3),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert not any(cmd[:2] == ["kubectl", "scale"] for cmd in fr.commands)


def test_scale_failure():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        fr.on("kubectl", "get", "deployment", DEPLOY, stdout=_deploy_json(1))
        fr.on("kubectl", "scale", returncode=1, stderr="Error from server (NotFound)")
        result = gke.scale_deployment(
            gke.ScaleDeployment(cluster=CLUSTER, deployment=DEPLOY, replicas=2),
            CTX,
        )
    assert result.status == Status.FAILED


def test_scale_rejects_bad_name_and_replicas():
    with fake_runner() as fr:
        bad = gke.scale_deployment(
            gke.ScaleDeployment(cluster=CLUSTER, deployment="-web", replicas=1),
            CTX,
        )
        too_many = gke.scale_deployment(
            gke.ScaleDeployment(cluster=CLUSTER, deployment=DEPLOY, replicas=99),
            CTX,
        )
    assert bad.status == Status.FAILED
    assert too_many.status == Status.FAILED
    assert fr.commands == []


def test_scale_kubectl_missing(monkeypatch):
    monkeypatch.setattr(gke, "_which", lambda name: None if name == "kubectl" else f"/usr/bin/{name}")
    with fake_runner() as fr:
        result = gke.scale_deployment(
            gke.ScaleDeployment(cluster=CLUSTER, deployment=DEPLOY, replicas=1),
            CTX,
        )
    assert result.status == Status.NOT_SUPPORTED
    assert "kubectl is not installed" in result.message
    assert "gcloud components install kubectl" in result.message
    assert fr.commands == []


def test_auth_plugin_missing(monkeypatch):
    monkeypatch.setattr(
        gke,
        "_which",
        lambda name: None if name == "gke-gcloud-auth-plugin" else f"/usr/bin/{name}",
    )
    with fake_runner() as fr:
        result = gke.scale_deployment(
            gke.ScaleDeployment(cluster=CLUSTER, deployment=DEPLOY, replicas=1),
            CTX,
        )
    assert result.status == Status.NOT_SUPPORTED
    assert "gke-gcloud-auth-plugin" in result.message
    assert "gcloud components install gke-gcloud-auth-plugin" in result.message
    assert fr.commands == []


def test_delete_success_exact_commands():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        result = gke.delete_cluster(gke.DeleteCluster(cluster=CLUSTER), CTX)
    assert result.status == Status.DELETED
    assert fr.commands == [
        list(DESCRIBE),
        [
            "gcloud",
            "container",
            "clusters",
            "delete",
            CLUSTER,
            f"--region={REGION}",
            f"--project={PROJECT}",
            "--quiet",
        ],
    ]


def test_delete_already_absent():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, returncode=1, stderr=NOT_FOUND)
        result = gke.delete_cluster(gke.DeleteCluster(cluster=CLUSTER), CTX)
    assert result.status == Status.DELETED
    assert fr.commands == [list(DESCRIBE)]


def test_delete_failure():
    with fake_runner() as fr:
        fr.on(*DESCRIBE, stdout=_cluster_json())
        fr.on(*DELETE, returncode=1, stderr="ERROR: permission denied")
        result = gke.delete_cluster(gke.DeleteCluster(cluster=CLUSTER), CTX)
    assert result.status == Status.FAILED
    assert "permission denied" in result.message


def test_delete_rejects_bad_name():
    with fake_runner() as fr:
        result = gke.delete_cluster(gke.DeleteCluster(cluster="Bad_Name"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []
