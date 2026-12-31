"""Artifact Registry repositories and Cloud Build image builds.

The worker enables APIs. This plugin never enables APIs, never uses a shell,
never runs local Docker, and never prints.
"""
from __future__ import annotations

import os
import re

from pydantic import BaseModel

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import compare, parsed
from orchestrator_core.validate import ValidationError

# Official Cloud Build Dockerfile builds: --tag must be in gcr.io or pkg.dev.
# https://cloud.google.com/sdk/gcloud/reference/builds/submit
# Image path: LOCATION-docker.pkg.dev/PROJECT-ID/REPOSITORY/IMAGE
# https://cloud.google.com/artifact-registry/docs/docker/names
_IMAGE_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*")
_TAG_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}")
_REGION_RE = re.compile(r"[a-z]+-[a-z]+[0-9]+")
_DESC_RE = re.compile(r"[^\x00-\x1f\x7f]{0,256}")

_BUILD_TIMEOUT_SECONDS = 3660.0


class CreateRepo(BaseModel):
    repository: str
    location: str = ""
    description: str = ""


class BuildImage(BaseModel):
    repository: str
    image: str
    source: str
    tag: str = "latest"
    location: str = ""


class DeleteRepo(BaseModel):
    repository: str
    location: str = ""


def _err_text(result: runner.RunResult) -> str:
    text = (result.stderr or result.stdout or "").strip()
    return text[:500]


def _is_not_found(result: runner.RunResult) -> bool:
    blob = f"{result.stderr}\n{result.stdout}".lower()
    return "not_found" in blob or "not found" in blob


def _is_already_exists(result: runner.RunResult) -> bool:
    blob = f"{result.stderr}\n{result.stdout}"
    return "ALREADY_EXISTS" in blob or "already exists" in blob.lower()


def _location(raw: str, ctx: RunContext) -> str:
    value = raw or ctx.region
    return validate.check("location", value)


def _check_repository(name: str) -> str:
    # Frozen validate.py has no artifact-registry kind. `resource` matches the
    # documented ID shape: lowercase, start with a letter, hyphens allowed.
    return validate.check("resource", name)


def _check_image(name: str) -> str:
    if not isinstance(name, str) or not _IMAGE_RE.fullmatch(name):
        raise ValidationError(f"invalid image name: {name!r}")
    if name.startswith("-") or ".." in name:
        raise ValidationError(f"invalid image name: {name!r}")
    return name


def _check_tag(tag: str) -> str:
    if not isinstance(tag, str) or not _TAG_RE.fullmatch(tag):
        raise ValidationError(f"invalid image tag: {tag!r}")
    return tag


def _check_description(description: str) -> str:
    if description is None:
        return ""
    if not isinstance(description, str) or not _DESC_RE.fullmatch(description):
        raise ValidationError("invalid repository description")
    return description


def _check_source(source: str) -> str:
    if not isinstance(source, str) or not source or source.startswith("-"):
        raise ValidationError(f"invalid build source: {source!r}")
    lowered = source.lower()
    if lowered.startswith(("gs://", "http://", "https://")):
        raise ValidationError("build source must be a local directory")
    if "\x00" in source or "\n" in source:
        raise ValidationError("invalid build source")
    path = os.path.abspath(source)
    if not os.path.isdir(path):
        raise ValidationError(f"build source is not a directory: {source!r}")
    dockerfile = os.path.join(path, "Dockerfile")
    if not os.path.isfile(dockerfile):
        raise ValidationError(f"Dockerfile missing in build source: {source!r}")
    return path


def _image_uri(location: str, project: str, repository: str, image: str, tag: str) -> str:
    return f"{location}-docker.pkg.dev/{project}/{repository}/{image}:{tag}"


def _repo_resource(project: str, location: str, repository: str) -> str:
    return f"projects/{project}/locations/{location}/repositories/{repository}"


def _describe_repo_cmd(repository: str, location: str, project: str) -> list[str]:
    return [
        "artifacts",
        "repositories",
        "describe",
        repository,
        f"--location={location}",
        f"--project={project}",
        "--quiet",
        "--format=json",
    ]


def _create_repo_cmd(
    repository: str, location: str, project: str, description: str
) -> list[str]:
    cmd = [
        "artifacts",
        "repositories",
        "create",
        repository,
        "--repository-format=docker",
        f"--location={location}",
        f"--project={project}",
        "--quiet",
        "--format=json",
    ]
    if description:
        cmd.append(f"--description={description}")
    return cmd


def _delete_repo_cmd(repository: str, location: str, project: str) -> list[str]:
    return [
        "artifacts",
        "repositories",
        "delete",
        repository,
        f"--location={location}",
        f"--project={project}",
        "--quiet",
    ]


def _describe_image_cmd(image_uri: str, project: str) -> list[str]:
    return [
        "artifacts",
        "docker",
        "images",
        "describe",
        image_uri,
        f"--project={project}",
        "--quiet",
        "--format=json",
    ]


def _submit_build_cmd(source: str, tag: str, project: str, location: str) -> list[str]:
    cmd = [
        "builds",
        "submit",
        source,
        f"--tag={tag}",
        f"--project={project}",
        "--quiet",
        "--format=json",
    ]
    if _REGION_RE.fullmatch(location):
        cmd.append(f"--region={location}")
    return cmd


def _failed(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, message[:500])


def _existing_repo(name: str, resource: str, stdout: str) -> ActionResult:
    return compare(name, resource, [("its kind", parsed(stdout).get("format"), "DOCKER")], "The repository already exists.")


@action(
    "artifacts.create_repo",
    params=CreateRepo,
    summary="Create a Docker Artifact Registry repository",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("artifactregistry.googleapis.com",),
    creates=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/artifacts/repositories/create",
        "https://cloud.google.com/artifact-registry/docs/repositories/create-repos",
        "https://cloud.google.com/artifact-registry/docs/docker/names",
    ),
)
def create_repo(p: CreateRepo, ctx: RunContext) -> ActionResult:
    name = "artifacts.create_repo"
    try:
        project = validate.check("project", ctx.project)
        repository = _check_repository(p.repository)
        location = _location(p.location, ctx)
        description = _check_description(p.description)
    except ValidationError as exc:
        return _failed(name, getattr(p, "repository", ""), str(exc))

    resource = _repo_resource(project, location, repository)
    described = runner.run_gcloud(_describe_repo_cmd(repository, location, project))
    if described.ok:
        return _existing_repo(name, resource, described.stdout)
    if not _is_not_found(described):
        return _failed(name, resource, _err_text(described))

    created = runner.run_gcloud(
        _create_repo_cmd(repository, location, project, description)
    )
    if created.ok:
        return ActionResult(name, Status.CREATED, resource)
    if _is_already_exists(created):
        again = runner.run_gcloud(_describe_repo_cmd(repository, location, project))
        if again.ok:
            return _existing_repo(name, resource, again.stdout)
        return _failed(name, resource, _err_text(again) or _err_text(created))
    return _failed(name, resource, _err_text(created))


@action(
    "artifacts.build_image",
    params=BuildImage,
    summary="Build a container image with Cloud Build and push it to Artifact Registry (no local Docker)",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(
        "cloudbuild.googleapis.com",
        "artifactregistry.googleapis.com",
        "storage.googleapis.com",
    ),
    creates=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/builds/submit",
        "https://cloud.google.com/build/docs/building/build-containers",
        "https://cloud.google.com/sdk/gcloud/reference/artifacts/docker/images/describe",
        "https://cloud.google.com/artifact-registry/docs/docker/names",
    ),
)
def build_image(p: BuildImage, ctx: RunContext) -> ActionResult:
    name = "artifacts.build_image"
    try:
        project = validate.check("project", ctx.project)
        repository = _check_repository(p.repository)
        location = _location(p.location, ctx)
        image = _check_image(p.image)
        tag = _check_tag(p.tag)
        source = _check_source(p.source)
    except ValidationError as exc:
        return _failed(name, getattr(p, "image", ""), str(exc))

    image_uri = _image_uri(location, project, repository, image, tag)
    repo = runner.run_gcloud(_describe_repo_cmd(repository, location, project))
    if not repo.ok:
        if _is_not_found(repo):
            return _failed(
                name,
                image_uri,
                f"repository {repository!r} was not found in {location}; run artifacts.create_repo first",
            )
        return _failed(name, image_uri, _err_text(repo))

    existing = runner.run_gcloud(_describe_image_cmd(image_uri, project))
    if existing.ok:
        return ActionResult(
            name,
            Status.EXISTS_OWNED,
            image_uri,
            "An image with this tag already exists, so nothing was built. "
            "I could not check if it was made from your files. Use a new tag to build again.",
        )
    if not _is_not_found(existing):
        return _failed(name, image_uri, _err_text(existing))

    built = runner.run_gcloud(
        _submit_build_cmd(source, image_uri, project, location),
        timeout=_BUILD_TIMEOUT_SECONDS,
    )
    if built.ok:
        return ActionResult(
            name,
            Status.CREATED,
            image_uri,
            details={"image": image_uri, "source": source},
        )
    return _failed(name, image_uri, _err_text(built))


@action(
    "artifacts.delete_repo",
    params=DeleteRepo,
    summary="Delete an Artifact Registry repository and its images",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("artifactregistry.googleapis.com",),
    creates=False,
    destructive=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/artifacts/repositories/delete",
        "https://cloud.google.com/artifact-registry/docs/repositories/delete-repos",
    ),
)
def delete_repo(p: DeleteRepo, ctx: RunContext) -> ActionResult:
    name = "artifacts.delete_repo"
    try:
        project = validate.check("project", ctx.project)
        repository = _check_repository(p.repository)
        location = _location(p.location, ctx)
    except ValidationError as exc:
        return _failed(name, getattr(p, "repository", ""), str(exc))

    resource = _repo_resource(project, location, repository)
    deleted = runner.run_gcloud(_delete_repo_cmd(repository, location, project))
    if deleted.ok:
        return ActionResult(name, Status.DELETED, resource)
    if _is_not_found(deleted):
        return ActionResult(name, Status.DELETED, resource, "repository already absent")
    return _failed(name, resource, _err_text(deleted))
