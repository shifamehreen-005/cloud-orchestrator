"""Cloud Run service plugin. See docs/build-on-it.md."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import different

# Official public hello container used by the Cloud Run quickstart and console.
# https://cloud.google.com/run/docs/deploying
# https://github.com/GoogleCloudPlatform/cloud-run-hello
DEFAULT_IMAGE = "us-docker.pkg.dev/cloudrun/container/hello"

# Cloud Run service IDs: lowercase RFC 1123, at most 49 characters.
# https://cloud.google.com/run/docs/deploying
_SERVICE_MAX = 49

# Conservative image reference: no whitespace, no leading '-', no shell chars.
_IMAGE_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._\-/:@]{0,511}$"
)

# Env var names Cloud Run accepts, minus reserved PORT / X_GOOGLE_ keys.
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")

_NOT_FOUND_MARKERS = ("could not be found", "NOT_FOUND", "Cannot find service")

_RUN_API = ("run.googleapis.com",)

_DOCS_DEPLOY = "https://cloud.google.com/sdk/gcloud/reference/run/deploy"
_DOCS_UPDATE = "https://cloud.google.com/sdk/gcloud/reference/run/services/update"
_DOCS_DESCRIBE = "https://cloud.google.com/sdk/gcloud/reference/run/services/describe"
_DOCS_DELETE = "https://cloud.google.com/sdk/gcloud/reference/run/services/delete"


class DeployService(BaseModel):
    service: str
    image: str = DEFAULT_IMAGE
    region: str = ""
    public: bool = False
    env: dict[str, str] = Field(default_factory=dict)
    replaces: str = Field(
        "",
        description="Only when the user asked to replace what runs on a service that is already there: the image it runs now. Leave empty otherwise",
    )


class UpdateEnv(BaseModel):
    service: str
    env: dict[str, str]
    region: str = ""


class GetUrl(BaseModel):
    service: str
    region: str = ""


class DeleteService(BaseModel):
    service: str
    region: str = ""


def _fail(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, message.strip()[:500])


def _region(p_region: str, ctx: RunContext) -> str:
    region = p_region or ctx.region
    return validate.check("location", region)


def _service_name(name: str) -> str:
    validate.check("resource", name)
    if len(name) > _SERVICE_MAX:
        raise validate.ValidationError(
            f"invalid resource name: {name!r} (Cloud Run service names are at most {_SERVICE_MAX} characters)"
        )
    return name


def _image(image: str) -> str:
    if not isinstance(image, str) or not _IMAGE_RE.fullmatch(image) or image.startswith("-"):
        raise validate.ValidationError(f"invalid container image: {image!r}")
    return image


def _env_map(env: dict[str, str] | None) -> dict[str, str]:
    if not env:
        return {}
    cleaned: dict[str, str] = {}
    for key, value in env.items():
        if not isinstance(key, str) or not _ENV_KEY_RE.fullmatch(key):
            raise validate.ValidationError(f"invalid env var name: {key!r}")
        if key == "PORT" or key.startswith("X_GOOGLE_"):
            raise validate.ValidationError(f"reserved env var name: {key!r}")
        if not isinstance(value, str):
            raise validate.ValidationError(f"invalid env var value for {key!r}")
        if any(ch in value for ch in (",", "\n", "\x00", "\r")):
            raise validate.ValidationError(
                f"env var value for {key!r} cannot contain commas or control characters"
            )
        cleaned[key] = value
    return cleaned


def _env_flag(env: dict[str, str], flag: str) -> str:
    pairs = ",".join(f"{k}={v}" for k, v in env.items())
    return f"{flag}={pairs}"


def _approved_public(ctx: RunContext) -> bool:
    return "cloud_run.deploy_service" in ctx.approved or "public" in ctx.approved


def _not_found(stderr: str, stdout: str = "") -> bool:
    blob = f"{stderr}\n{stdout}"
    return any(marker in blob for marker in _NOT_FOUND_MARKERS)


def _describe(service: str, region: str, project: str):
    return runner.run_gcloud(
        [
            "run",
            "services",
            "describe",
            service,
            f"--region={region}",
            f"--project={project}",
            "--quiet",
            "--format=json",
        ]
    )


def _parse_service(stdout: str) -> dict[str, Any]:
    if not stdout.strip():
        return {}
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _current_image(data: dict[str, Any]) -> str:
    try:
        containers = data["spec"]["template"]["spec"]["containers"]
        if containers:
            return str(containers[0].get("image") or "")
    except (KeyError, TypeError, IndexError, AttributeError):
        pass
    try:
        containers = data["template"]["containers"]
        if containers:
            return str(containers[0].get("image") or "")
    except (KeyError, TypeError, IndexError, AttributeError):
        pass
    return ""


def _same_image(a: str, b: str) -> bool:
    """`app` and `app:latest` are the same image."""
    def full(image: str) -> str:
        return image if "@" in image or ":" in image.rsplit("/", 1)[-1] else f"{image}:latest"

    return full(a) == full(b)


def _current_env(data: dict[str, Any]) -> dict[str, str]:
    env_list: list[Any] = []
    try:
        env_list = data["spec"]["template"]["spec"]["containers"][0].get("env") or []
    except (KeyError, TypeError, IndexError, AttributeError):
        try:
            env_list = data["template"]["containers"][0].get("env") or []
        except (KeyError, TypeError, IndexError, AttributeError):
            env_list = []
    out: dict[str, str] = {}
    if isinstance(env_list, list):
        for item in env_list:
            if isinstance(item, dict) and "name" in item and "value" in item:
                out[str(item["name"])] = str(item["value"])
    return out


def _service_url(data: dict[str, Any]) -> str:
    status = data.get("status")
    if isinstance(status, dict):
        url = status.get("url")
        if not url:
            address = status.get("address")
            if isinstance(address, dict):
                url = address.get("url")
        if url:
            return str(url)
    uri = data.get("uri")
    return str(uri) if uri else ""


# Set by `gcloud run deploy --no-invoker-iam-check`: anyone can open the service, whatever the policy says.
# https://cloud.google.com/run/docs/securing/managing-access
_NO_ACCESS_CHECK = "run.googleapis.com/invoker-iam-disabled"


def _who_can_open(service: str, region: str, project: str, data: dict[str, Any]) -> str | None:
    """Words for the public who can open it, "" when nobody public can, None when it can't be checked."""
    notes = (data.get("metadata") or {}).get("annotations") or {}
    if str(notes.get(_NO_ACCESS_CHECK) or "").lower() == "true":
        return "anyone on the internet"
    policy = runner.run_gcloud(
        [
            "run",
            "services",
            "get-iam-policy",
            service,
            f"--region={region}",
            f"--project={project}",
            "--quiet",
            "--format=json",
        ]
    )
    try:
        found = json.loads(policy.stdout) if policy.ok else None
        members = {m for binding in found.get("bindings") or [] for m in binding.get("members") or []}
    except (AttributeError, TypeError, json.JSONDecodeError):
        return None
    if "allUsers" in members:
        return "anyone on the internet"
    return "anyone with a Google account" if "allAuthenticatedUsers" in members else ""


def _deploy_args(
    service: str,
    image: str,
    region: str,
    project: str,
    public: bool,
    env: dict[str, str],
    *,
    existed: bool,
) -> list[str]:
    args = [
        "run",
        "deploy",
        service,
        f"--image={image}",
        f"--region={region}",
        f"--project={project}",
        "--quiet",
        "--min-instances=0",
        "--allow-unauthenticated" if public else "--no-allow-unauthenticated",
        "--format=json",
    ]
    if env:
        # --set-env-vars replaces the whole map; use --update-env-vars on an existing service.
        args.append(_env_flag(env, "--update-env-vars" if existed else "--set-env-vars"))
    return args


@action(
    "cloud_run.deploy_service",
    params=DeployService,
    summary="Deploy a Cloud Run service from a container image (private by default)",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_RUN_API,
    creates=True,
    docs=(
        _DOCS_DEPLOY,
        "https://cloud.google.com/run/docs/deploying",
        "https://cloud.google.com/sdk/gcloud/reference/run/services/get-iam-policy",
    ),
)
def deploy_service(p: DeployService, ctx: RunContext) -> ActionResult:
    name = "cloud_run.deploy_service"
    try:
        validate.check("project", ctx.project)
        service = _service_name(p.service)
        image = _image(p.image or DEFAULT_IMAGE)
        replaces = _image(p.replaces) if p.replaces else ""
        region = _region(p.region, ctx)
        env = _env_map(p.env)
    except validate.ValidationError as exc:
        return _fail(name, getattr(p, "service", ""), str(exc))

    if p.public and not _approved_public(ctx):
        return ActionResult(
            name,
            Status.NEEDS_APPROVAL,
            service,
            "Public (unauthenticated) Cloud Run access needs explicit approval.",
        )

    described = _describe(service, region, ctx.project)
    existed = described.ok
    if not described.ok and not _not_found(described.stderr, described.stdout):
        return _fail(name, service, described.stderr or described.stdout)

    kept = ""
    if existed:
        current = _parse_service(described.stdout)
        live = _current_image(current)
        if not live:
            return _fail(
                name,
                service,
                "This service is already there, and I could not read what runs on it. Nothing was changed. "
                "Check it in Cloud Run, or use another name.",
            )
        if not p.public:
            who = _who_can_open(service, region, ctx.project, current)
            if who is None:
                return _fail(
                    name,
                    service,
                    "This service is already there, and I could not check who can open it. The plan says only people "
                    "you allow. Nothing was changed. Check its Security page in Cloud Run, or use another name.",
                )
            if who:
                return different(
                    name,
                    service,
                    f"{who} can open it, the plan says only people you allow",
                    "Close it on its Security page in Cloud Run and ask again, use another name, or ask for a public one.",
                    {"url": _service_url(current), "public": True},
                )
        same_image = _same_image(live, image)
        if not same_image and not (replaces and _same_image(live, replaces)):
            return different(
                name,
                service,
                f"it runs {live}, the plan says {image}",
                "To replace it, ask me to replace that image on this service. Or use another name.",
                {"url": _service_url(current), "image": live},
            )
        current_env = _current_env(current)
        if others := sorted(set(current_env) - set(env)):
            kept = f" It keeps settings it already had: {', '.join(others)}."
        env_already = all(current_env.get(k) == v for k, v in env.items()) if env else True
        if same_image and env_already and not p.public:
            return ActionResult(
                name,
                Status.EXISTS_OWNED,
                service,
                "Cloud Run service already exists in this project." + kept[:400],
                {"url": _service_url(current), "image": _current_image(current) or image},
            )

    deployed = runner.run_gcloud(
        _deploy_args(service, image, region, ctx.project, p.public, env, existed=existed)
    )
    if not deployed.ok:
        return _fail(name, service, deployed.stderr or deployed.stdout)

    data = _parse_service(deployed.stdout)
    details = {"url": _service_url(data), "image": image, "public": p.public}
    if existed:
        return ActionResult(name, Status.UPDATED, service, "Cloud Run service updated." + kept[:400], details)
    return ActionResult(name, Status.CREATED, service, "Cloud Run service created.", details)


@action(
    "cloud_run.update_env",
    params=UpdateEnv,
    summary="Add or change environment variables on an existing Cloud Run service",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_RUN_API,
    creates=True,
    docs=(_DOCS_UPDATE, "https://cloud.google.com/run/docs/configuring/services/environment-variables"),
)
def update_env(p: UpdateEnv, ctx: RunContext) -> ActionResult:
    name = "cloud_run.update_env"
    try:
        validate.check("project", ctx.project)
        service = _service_name(p.service)
        region = _region(p.region, ctx)
        env = _env_map(p.env)
        if not env:
            raise validate.ValidationError("update_env requires at least one environment variable")
    except validate.ValidationError as exc:
        return _fail(name, getattr(p, "service", ""), str(exc))

    described = _describe(service, region, ctx.project)
    if not described.ok:
        if _not_found(described.stderr, described.stdout):
            return _fail(name, service, f"Cloud Run service {service!r} could not be found.")
        return _fail(name, service, described.stderr or described.stdout)

    current = _current_env(_parse_service(described.stdout))
    if all(current.get(k) == v for k, v in env.items()):
        return ActionResult(
            name,
            Status.EXISTS_OWNED,
            service,
            "Requested environment variables are already set.",
            {"keys": sorted(env)},
        )

    updated = runner.run_gcloud(
        [
            "run",
            "services",
            "update",
            service,
            _env_flag(env, "--update-env-vars"),
            f"--region={region}",
            f"--project={ctx.project}",
            "--quiet",
            "--format=json",
        ]
    )
    if not updated.ok:
        return _fail(name, service, updated.stderr or updated.stdout)
    return ActionResult(
        name,
        Status.UPDATED,
        service,
        "Environment variables updated.",
        {"keys": sorted(env)},
    )


@action(
    "cloud_run.get_url",
    params=GetUrl,
    summary="Read the HTTPS URL of a Cloud Run service",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_RUN_API,
    creates=False,
    docs=(_DOCS_DESCRIBE,),
)
def get_url(p: GetUrl, ctx: RunContext) -> ActionResult:
    name = "cloud_run.get_url"
    try:
        validate.check("project", ctx.project)
        service = _service_name(p.service)
        region = _region(p.region, ctx)
    except validate.ValidationError as exc:
        return _fail(name, getattr(p, "service", ""), str(exc))

    described = _describe(service, region, ctx.project)
    if not described.ok:
        if _not_found(described.stderr, described.stdout):
            return _fail(name, service, f"Cloud Run service {service!r} could not be found.")
        return _fail(name, service, described.stderr or described.stdout)

    url = _service_url(_parse_service(described.stdout))
    if not url:
        return _fail(name, service, "Cloud Run describe output did not include a service URL.")
    return ActionResult(name, Status.OK, service, url, {"url": url})


@action(
    "cloud_run.delete_service",
    params=DeleteService,
    summary="Delete a Cloud Run service",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_RUN_API,
    creates=False,
    destructive=True,
    docs=(_DOCS_DELETE, "https://cloud.google.com/run/docs/managing/services"),
)
def delete_service(p: DeleteService, ctx: RunContext) -> ActionResult:
    name = "cloud_run.delete_service"
    try:
        validate.check("project", ctx.project)
        service = _service_name(p.service)
        region = _region(p.region, ctx)
    except validate.ValidationError as exc:
        return _fail(name, getattr(p, "service", ""), str(exc))

    described = _describe(service, region, ctx.project)
    if not described.ok:
        if _not_found(described.stderr, described.stdout):
            return ActionResult(
                name,
                Status.DELETED,
                service,
                "Cloud Run service was already absent.",
            )
        return _fail(name, service, described.stderr or described.stdout)

    deleted = runner.run_gcloud(
        [
            "run",
            "services",
            "delete",
            service,
            f"--region={region}",
            f"--project={ctx.project}",
            "--quiet",
        ]
    )
    if deleted.ok:
        return ActionResult(name, Status.DELETED, service, "Cloud Run service deleted.")
    if _not_found(deleted.stderr, deleted.stdout):
        return ActionResult(name, Status.DELETED, service, "Cloud Run service was already gone.")
    return _fail(name, service, deleted.stderr or deleted.stdout)
