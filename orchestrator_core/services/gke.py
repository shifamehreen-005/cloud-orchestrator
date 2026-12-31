"""GKE Autopilot, Helm, and kubectl actions.

Every action is PAID and experimental. Temporary KUBECONFIG is passed through
env= so ~/.kube/config and gcloud defaults stay untouched. Missing helm,
kubectl, or gke-gcloud-auth-plugin returns NOT_SUPPORTED with install steps.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from typing import Any, Iterator, Optional

import yaml
from pydantic import BaseModel, Field

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import compare, different, parsed
from orchestrator_core.validate import ValidationError

API = ("container.googleapis.com",)
DEFAULT_RELEASE_CHANNEL = "regular"
ALLOWED_RELEASE_CHANNELS = frozenset({"rapid", "regular", "stable"})
MAX_REPLICAS = 10
CLUSTER_TIMEOUT_S = 1800.0
HELM_TIMEOUT_S = 600.0
KUBECTL_TIMEOUT_S = 120.0

# GKE cluster names: RFC 1123, start with a letter, at most 40 characters.
# https://cloud.google.com/kubernetes-engine/docs/reference/rest/v1/projects.locations.clusters
_CLUSTER_RE = re.compile(r"[a-z]([-a-z0-9]{0,38}[a-z0-9])?")
# Helm release names: DNS-1123 label, at most 53 characters.
_RELEASE_RE = re.compile(r"[a-z0-9]([-a-z0-9]{0,51}[a-z0-9])?")
_NAMESPACE_RE = re.compile(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?")
_OCI_CHART_RE = re.compile(r"oci://[A-Za-z0-9][A-Za-z0-9._\-/:@]{1,511}")
_REPO_CHART_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]{0,127}(?:/[A-Za-z0-9][A-Za-z0-9._\-]{0,127})?")
_REPO_URL_RE = re.compile(r"https://[A-Za-z0-9][A-Za-z0-9._\-/:@]{1,511}")
_CHART_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\-]{0,63}")

DOCS_CREATE = "https://cloud.google.com/sdk/gcloud/reference/container/clusters/create-auto"
DOCS_DESCRIBE = "https://cloud.google.com/sdk/gcloud/reference/container/clusters/describe"
DOCS_DELETE = "https://cloud.google.com/sdk/gcloud/reference/container/clusters/delete"
DOCS_CREDS = "https://cloud.google.com/sdk/gcloud/reference/container/clusters/get-credentials"
DOCS_HELM = "https://helm.sh/docs/helm/helm_upgrade/"
DOCS_HELM_INSTALL = "https://helm.sh/docs/intro/install/"
DOCS_KUBECTL = "https://kubernetes.io/docs/reference/kubectl/generated/kubectl_scale/"
DOCS_KUBECTL_INSTALL = "https://cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl"

HELM_INSTALL_HELP = (
    "helm is not installed, so gke.helm_install cannot run. "
    "Install Helm 3, then re-run this step. "
    "Linux: curl -fsSL -o get_helm.sh https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 "
    "&& chmod 700 get_helm.sh && ./get_helm.sh. "
    "macOS: brew install helm. "
    f"Docs: {DOCS_HELM_INSTALL}"
)
KUBECTL_INSTALL_HELP = (
    "kubectl is not installed, so this GKE action cannot talk to the cluster. "
    "Install kubectl, then re-run this step. "
    "gcloud components install kubectl. "
    f"Docs: {DOCS_KUBECTL_INSTALL}"
)
AUTH_PLUGIN_HELP = (
    "gke-gcloud-auth-plugin is not installed, so kubectl cannot authenticate to GKE. "
    "Install the plugin, then re-run this step. "
    "gcloud components install gke-gcloud-auth-plugin. "
    f"Docs: {DOCS_KUBECTL_INSTALL}"
)


class CreateAutopilotCluster(BaseModel):
    cluster: str = Field(..., description="GKE Autopilot cluster name. Used to run a container cluster.")
    region: str = ""
    release_channel: str = DEFAULT_RELEASE_CHANNEL


class HelmInstall(BaseModel):
    cluster: str
    release: str = Field(..., description="Helm release name, kept separate from the chart")
    chart: str = Field(..., description="oci:// chart URI, or a repo chart such as bitnami/nginx")
    repo_url: str = Field("", description="HTTPS chart repository URL for non-OCI charts")
    namespace: str = "default"
    values_yaml: str = ""
    version: str = ""
    region: str = ""


class ScaleDeployment(BaseModel):
    cluster: str
    deployment: str
    replicas: int
    namespace: str = "default"
    region: str = ""


class DeleteCluster(BaseModel):
    cluster: str
    region: str = ""


def _which(name: str) -> Optional[str]:
    """Look up a CLI. Tests replace this."""
    return shutil.which(name)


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
    lowered = (text or "").lower()
    return (
        "not found" in lowered
        or "not_found" in lowered
        or "was not found" in lowered
        or "(notfound)" in lowered.replace(" ", "")
    )


def _release_missing(text: str) -> bool:
    lowered = (text or "").lower()
    return "release: not found" in lowered or "not found" in lowered


def _check_project(ctx: RunContext) -> str:
    return validate.check("project", ctx.project)


def _region(p_region: str, ctx: RunContext) -> str:
    region = p_region or ctx.region or "us-central1"
    return validate.check("location", region)


def _cluster_name(name: str) -> str:
    if not isinstance(name, str) or not _CLUSTER_RE.fullmatch(name):
        raise ValidationError(f"invalid GKE cluster name: {name!r}")
    # Also apply the frozen resource rule so leading '-' stays blocked.
    validate.check("resource", name)
    return name


def _release_name(name: str) -> str:
    if not isinstance(name, str) or not _RELEASE_RE.fullmatch(name):
        raise ValidationError(f"invalid Helm release name: {name!r}")
    return name


def _namespace(name: str) -> str:
    if not isinstance(name, str) or not _NAMESPACE_RE.fullmatch(name):
        raise ValidationError(f"invalid Kubernetes namespace: {name!r}")
    return name


def _deployment_name(name: str) -> str:
    return validate.check("resource", name)


def _chart_and_repo(chart: str, repo_url: str) -> tuple[str, str]:
    if not isinstance(chart, str) or not chart or chart.startswith("-"):
        raise ValidationError(f"invalid Helm chart: {chart!r}")
    if any(ch in chart for ch in (" ", "\n", "\x00", "..", ";", "|", "&", "$", "`")):
        raise ValidationError(f"invalid Helm chart: {chart!r}")
    repo_url = repo_url or ""
    if repo_url:
        if not _REPO_URL_RE.fullmatch(repo_url) or repo_url.startswith("-"):
            raise ValidationError(f"invalid Helm repo_url: {repo_url!r}")
    if chart.startswith("oci://"):
        if not _OCI_CHART_RE.fullmatch(chart):
            raise ValidationError(f"invalid OCI chart URI: {chart!r}")
        if repo_url:
            raise ValidationError("repo_url is not used with an oci:// chart")
        return chart, ""
    if not _REPO_CHART_RE.fullmatch(chart):
        raise ValidationError(
            f"chart must be an oci:// URI or a repo chart name, got {chart!r}"
        )
    if not repo_url:
        raise ValidationError(
            "repo_url is required for a repository chart "
            "(example: https://charts.bitnami.com/bitnami). "
            "OCI charts use chart=oci://... and leave repo_url empty."
        )
    return chart, repo_url


def _chart_version(version: str) -> str:
    if not version:
        return ""
    if not isinstance(version, str) or not _CHART_VERSION_RE.fullmatch(version):
        raise ValidationError(f"invalid Helm chart version: {version!r}")
    return version


def _values_yaml(text: str) -> str:
    if not text:
        return ""
    if not isinstance(text, str):
        raise ValidationError("values_yaml must be a string")
    if "\x00" in text:
        raise ValidationError("values_yaml contains a control character")
    if len(text) > 100_000:
        raise ValidationError("values_yaml is too large")
    return text


def _replicas(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValidationError(f"replicas must be an integer, got {value!r}")
    if value < 0 or value > MAX_REPLICAS:
        raise ValidationError(
            f"replicas must be between 0 and {MAX_REPLICAS} to limit cost, got {value}"
        )
    return value


def _parse_object(stdout: str) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(stdout or "")
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _describe_cluster(project: str, region: str, cluster: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "container",
            "clusters",
            "describe",
            cluster,
            f"--region={region}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )


def _kube_env(path: str) -> dict[str, str]:
    env = os.environ.copy()
    env["KUBECONFIG"] = path
    return env


@contextmanager
def _temp_kubeconfig() -> Iterator[tuple[str, dict[str, str]]]:
    fd, path = tempfile.mkstemp(prefix="gke-kube-", suffix=".yaml")
    os.close(fd)
    try:
        yield path, _kube_env(path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _need_cluster_clis(action_name: str, resource: str, *, helm: bool) -> Optional[ActionResult]:
    if helm and not _which("helm"):
        return _unsupported(action_name, resource, HELM_INSTALL_HELP)
    if not _which("kubectl"):
        return _unsupported(action_name, resource, KUBECTL_INSTALL_HELP)
    if not _which("gke-gcloud-auth-plugin"):
        return _unsupported(action_name, resource, AUTH_PLUGIN_HELP)
    return None


def _get_credentials(project: str, region: str, cluster: str, env: dict[str, str]) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "container",
            "clusters",
            "get-credentials",
            cluster,
            f"--region={region}",
            f"--project={project}",
            "--quiet",
        ],
        env=env,
        timeout=KUBECTL_TIMEOUT_S,
    )


def _existing_cluster(action_name: str, cluster: str, channel: str, stdout: str) -> ActionResult:
    info = parsed(stdout)
    mode = None
    if "autopilot" in info:
        mode = "Autopilot" if (info["autopilot"] or {}).get("enabled") else "not Autopilot, so you manage its machines"
    now = str((info.get("releaseChannel") or {}).get("channel") or "").lower() or None
    checks = [("its mode", mode, "Autopilot"), ("its update channel", now, channel)]
    return compare(action_name, cluster, checks, "The cluster already exists in this project.")


def _existing_release(
    action_name: str, release: str, chart: str, version: str, values_yaml: str, stdout: str
) -> ActionResult:
    info = parsed(stdout)
    then = "Use another release name, or remove the old release first."
    try:
        wanted = yaml.safe_load(values_yaml) or {}
    except yaml.YAMLError:
        return _fail(action_name, release, "The settings (values_yaml) are not valid YAML. Nothing was changed.")
    # Settings can hold passwords, so say only that they differ.
    if "config" in info and (info["config"] or {}) != wanted:
        return different(action_name, release, "its settings are not the ones in the plan", then)
    now = (info.get("chart") or {}).get("metadata") or {}
    checks = [
        ("its state", (info.get("info") or {}).get("status"), "deployed"),
        ("its chart", now.get("name"), chart.rsplit("/", 1)[-1].split(":")[0]),
    ]
    if version:
        checks.append(("its version", now.get("version"), version))
    if "config" not in info:
        checks.append(("its settings", None, ""))
    return compare(action_name, release, checks, "The Helm release already exists on this cluster.", then)


@action(
    "gke.create_autopilot_cluster",
    params=CreateAutopilotCluster,
    summary=(
        "Create a GKE Autopilot cluster to run a container cluster on Google Kubernetes Engine. "
        "PAID: clusters bill while they exist. Needs approval. Experimental."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=True,
    docs=(DOCS_CREATE, DOCS_DESCRIBE),
)
def create_autopilot_cluster(p: CreateAutopilotCluster, ctx: RunContext) -> ActionResult:
    action_name = "gke.create_autopilot_cluster"
    try:
        project = _check_project(ctx)
        cluster = _cluster_name(p.cluster)
        region = _region(p.region, ctx)
        channel = (p.release_channel or DEFAULT_RELEASE_CHANNEL).lower()
        if channel not in ALLOWED_RELEASE_CHANNELS:
            raise ValidationError(
                f"release_channel must be one of {sorted(ALLOWED_RELEASE_CHANNELS)}, got {p.release_channel!r}"
            )
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "cluster", ""), str(exc))

    described = _describe_cluster(project, region, cluster)
    if described.ok:
        return _existing_cluster(action_name, cluster, channel, described.stdout)
    if not _not_found(_err(described) + described.stdout):
        return _fail(action_name, cluster, _err(described))

    # create-auto writes kubeconfig; keep that off ~/.kube/config.
    with _temp_kubeconfig() as (_path, env):
        created = runner.run_gcloud(
            [
                "container",
                "clusters",
                "create-auto",
                cluster,
                f"--region={region}",
                f"--release-channel={channel}",
                f"--project={project}",
                "--quiet",
            ],
            env=env,
            timeout=CLUSTER_TIMEOUT_S,
        )
    if created.ok:
        return ActionResult(action_name, Status.CREATED, cluster)
    if _already_exists(_err(created)):
        owned = _describe_cluster(project, region, cluster)
        if owned.ok:
            return _existing_cluster(action_name, cluster, channel, owned.stdout)
        return _fail(
            action_name,
            cluster,
            "cluster name is already taken and is not in this project",
        )
    return _fail(action_name, cluster, _err(created))


@action(
    "gke.helm_install",
    params=HelmInstall,
    summary=(
        "Install a Helm chart onto a GKE cluster. Release name is separate from the chart. "
        "Supports oci:// charts and HTTPS repo charts. PAID. Needs approval. Experimental."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=True,
    docs=(DOCS_HELM, DOCS_CREDS, DOCS_HELM_INSTALL),
)
def helm_install(p: HelmInstall, ctx: RunContext) -> ActionResult:
    action_name = "gke.helm_install"
    try:
        project = _check_project(ctx)
        cluster = _cluster_name(p.cluster)
        release = _release_name(p.release)
        chart, repo_url = _chart_and_repo(p.chart, p.repo_url)
        namespace = _namespace(p.namespace or "default")
        version = _chart_version(p.version)
        values_yaml = _values_yaml(p.values_yaml)
        region = _region(p.region, ctx)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "release", ""), str(exc))

    missing = _need_cluster_clis(action_name, release, helm=True)
    if missing:
        return missing

    described = _describe_cluster(project, region, cluster)
    if not described.ok:
        if _not_found(_err(described)):
            return _fail(action_name, cluster, f"cluster {cluster!r} was not found in this project")
        return _fail(action_name, cluster, _err(described))

    values_path = ""
    try:
        with _temp_kubeconfig() as (_kube, env):
            creds = _get_credentials(project, region, cluster, env)
            if not creds.ok:
                return _fail(action_name, cluster, _err(creds))

            status = runner.run(
                [
                    "helm",
                    "status",
                    release,
                    f"--namespace={namespace}",
                    "--output=json",
                ],
                env=env,
                timeout=KUBECTL_TIMEOUT_S,
            )
            if status.ok:
                return _existing_release(action_name, release, chart, version, values_yaml, status.stdout)
            if not _release_missing(_err(status) + status.stdout):
                return _fail(action_name, release, _err(status))

            cmd = [
                "helm",
                "upgrade",
                "--install",
                release,
                chart,
                f"--namespace={namespace}",
                "--create-namespace",
                "--wait",
            ]
            if repo_url:
                cmd.append(f"--repo={repo_url}")
            if version:
                cmd.append(f"--version={version}")
            if values_yaml:
                fd, values_path = tempfile.mkstemp(prefix="gke-helm-values-", suffix=".yaml")
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(values_yaml)
                cmd.extend(["--values", values_path])
            installed = runner.run(cmd, env=env, timeout=HELM_TIMEOUT_S)
    finally:
        if values_path:
            try:
                os.remove(values_path)
            except OSError:
                pass

    if installed.ok:
        return ActionResult(action_name, Status.CREATED, release)
    return _fail(action_name, release, _err(installed))


@action(
    "gke.scale_deployment",
    params=ScaleDeployment,
    summary=(
        "Scale a Kubernetes Deployment on a GKE cluster to a replica count (0-10). "
        "PAID. Needs approval. Experimental."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=False,
    docs=(DOCS_KUBECTL, DOCS_CREDS),
)
def scale_deployment(p: ScaleDeployment, ctx: RunContext) -> ActionResult:
    action_name = "gke.scale_deployment"
    try:
        project = _check_project(ctx)
        cluster = _cluster_name(p.cluster)
        deployment = _deployment_name(p.deployment)
        namespace = _namespace(p.namespace or "default")
        replicas = _replicas(p.replicas)
        region = _region(p.region, ctx)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "deployment", ""), str(exc))

    missing = _need_cluster_clis(action_name, deployment, helm=False)
    if missing:
        return missing

    described = _describe_cluster(project, region, cluster)
    if not described.ok:
        if _not_found(_err(described)):
            return _fail(action_name, cluster, f"cluster {cluster!r} was not found in this project")
        return _fail(action_name, cluster, _err(described))

    with _temp_kubeconfig() as (_kube, env):
        creds = _get_credentials(project, region, cluster, env)
        if not creds.ok:
            return _fail(action_name, cluster, _err(creds))
        got = runner.run(
            [
                "kubectl",
                "get",
                "deployment",
                deployment,
                f"--namespace={namespace}",
                "--output=json",
            ],
            env=env,
            timeout=KUBECTL_TIMEOUT_S,
        )
        if not got.ok:
            return _fail(action_name, deployment, _err(got))
        info = _parse_object(got.stdout) or {}
        current = None
        spec = info.get("spec") if isinstance(info.get("spec"), dict) else {}
        if isinstance(spec, dict) and "replicas" in spec:
            current = spec.get("replicas")
        if current == replicas:
            return ActionResult(
                action_name,
                Status.EXISTS_OWNED,
                deployment,
                f"deployment already has {replicas} replicas",
                details={"replicas": replicas},
            )
        scaled = runner.run(
            [
                "kubectl",
                "scale",
                "deployment",
                deployment,
                f"--replicas={replicas}",
                f"--namespace={namespace}",
            ],
            env=env,
            timeout=KUBECTL_TIMEOUT_S,
        )
    if scaled.ok:
        return ActionResult(
            action_name,
            Status.UPDATED,
            deployment,
            details={"replicas": replicas},
        )
    return _fail(action_name, deployment, _err(scaled))


@action(
    "gke.delete_cluster",
    params=DeleteCluster,
    summary=(
        "Delete a GKE cluster. Destructive and PAID. Needs approval. Experimental."
    ),
    cost=Cost.PAID,
    maturity=Maturity.EXPERIMENTAL,
    apis=API,
    creates=False,
    destructive=True,
    docs=(DOCS_DELETE, DOCS_DESCRIBE),
)
def delete_cluster(p: DeleteCluster, ctx: RunContext) -> ActionResult:
    action_name = "gke.delete_cluster"
    try:
        project = _check_project(ctx)
        cluster = _cluster_name(p.cluster)
        region = _region(p.region, ctx)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "cluster", ""), str(exc))

    described = _describe_cluster(project, region, cluster)
    if not described.ok:
        if _not_found(_err(described) + described.stdout):
            return ActionResult(action_name, Status.DELETED, cluster, "cluster already absent")
        return _fail(action_name, cluster, _err(described))

    deleted = runner.run_gcloud(
        [
            "container",
            "clusters",
            "delete",
            cluster,
            f"--region={region}",
            f"--project={project}",
            "--quiet",
        ],
        timeout=CLUSTER_TIMEOUT_S,
    )
    if deleted.ok:
        return ActionResult(action_name, Status.DELETED, cluster)
    if _not_found(_err(deleted)):
        return ActionResult(action_name, Status.DELETED, cluster, "cluster already absent")
    return _fail(action_name, cluster, _err(deleted))
