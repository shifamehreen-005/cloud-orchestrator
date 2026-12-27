"""Offline tests for orchestrator_core.services.artifacts."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from orchestrator_core import runner
from orchestrator_core.registry import Cost, Maturity, RunContext, discover, get
from orchestrator_core.results import Status
from orchestrator_core.services import artifacts
from orchestrator_core.testing import fake_runner

PROJECT = "demo-project"
REGION = "us-central1"
REPO = "demo-images"
IMAGE = "hello-app"
CTX = RunContext(project=PROJECT, region=REGION)


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    (tmp_path / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    return tmp_path


def test_actions_registered_with_honest_metadata():
    discover()
    create = get("artifacts.create_repo")
    build = get("artifacts.build_image")
    delete = get("artifacts.delete_repo")
    assert create is not None and build is not None and delete is not None
    assert create.cost == Cost.LOW
    assert build.cost == Cost.PAID
    assert build.needs_approval is True
    assert delete.destructive is True
    assert delete.needs_approval is True
    assert create.maturity == Maturity.OFFLINE_TESTED
    assert build.maturity == Maturity.OFFLINE_TESTED
    assert delete.maturity == Maturity.OFFLINE_TESTED
    assert "artifactregistry.googleapis.com" in create.apis
    assert "cloudbuild.googleapis.com" in build.apis
    assert create.docs and build.docs and delete.docs


def test_create_repo_success_exact_commands():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            returncode=1,
            stderr="ERROR: (gcloud.artifacts.repositories.describe) NOT_FOUND: Requested entity was not found.",
        )
        fr.on("gcloud", "artifacts", "repositories", "create", returncode=0, stdout="{}")
        result = artifacts.create_repo(artifacts.CreateRepo(repository=REPO), CTX)
    assert result.status == Status.CREATED
    assert result.resource.endswith(f"/repositories/{REPO}")
    assert fr.commands == [
        [
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            REPO,
            f"--location={REGION}",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ],
        [
            "gcloud",
            "artifacts",
            "repositories",
            "create",
            REPO,
            "--repository-format=docker",
            f"--location={REGION}",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ],
    ]


def test_create_repo_already_exists_is_exists_owned():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            returncode=0,
            stdout='{"name":"demo"}',
        )
        result = artifacts.create_repo(artifacts.CreateRepo(repository=REPO), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [
        [
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            REPO,
            f"--location={REGION}",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ]
    ]


def test_create_repo_already_exists_race_then_describe():
    with fake_runner(strict=True) as fr:
        describe_calls = {"n": 0}
        recorded = fr.__call__

        def sequenced(args, stdin, timeout, env):
            if list(args[:4]) == ["gcloud", "artifacts", "repositories", "describe"]:
                describe_calls["n"] += 1
                if describe_calls["n"] == 1:
                    fr.on(
                        "gcloud",
                        "artifacts",
                        "repositories",
                        "describe",
                        returncode=1,
                        stderr="NOT_FOUND: Requested entity was not found.",
                    )
                else:
                    fr.on(
                        "gcloud",
                        "artifacts",
                        "repositories",
                        "describe",
                        returncode=0,
                        stdout="{}",
                    )
            return recorded(args, stdin, timeout, env)

        runner.set_backend(sequenced)
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "create",
            returncode=1,
            stderr="ERROR: (gcloud.artifacts.repositories.create) ALREADY_EXISTS: the repository already exist",
        )
        result = artifacts.create_repo(artifacts.CreateRepo(repository=REPO), CTX)
        runner.set_backend(fr)
    assert result.status == Status.EXISTS_OWNED


def test_create_repo_describe_permission_error_does_not_create():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            returncode=1,
            stderr="PERMISSION_DENIED: caller cannot describe repositories",
        )
        result = artifacts.create_repo(artifacts.CreateRepo(repository=REPO), CTX)
    assert result.status == Status.FAILED
    assert "PERMISSION_DENIED" in result.message
    assert all(cmd[3] != "create" for cmd in fr.commands)


def test_create_repo_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            returncode=1,
            stderr="NOT_FOUND: Requested entity was not found.",
        )
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "create",
            returncode=1,
            stderr="PERMISSION_DENIED: caller lacks artifactregistry.repositories.create",
        )
        result = artifacts.create_repo(artifacts.CreateRepo(repository=REPO), CTX)
    assert result.status == Status.FAILED
    assert "PERMISSION_DENIED" in result.message


def test_create_repo_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = artifacts.create_repo(artifacts.CreateRepo(repository="Bad_Repo"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []
    with fake_runner(strict=True) as fr:
        result = artifacts.create_repo(artifacts.CreateRepo(repository="--inject"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_repo_with_description_and_location():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            returncode=1,
            stderr="NOT_FOUND",
        )
        fr.on("gcloud", "artifacts", "repositories", "create", returncode=0)
        result = artifacts.create_repo(
            artifacts.CreateRepo(
                repository=REPO, location="europe-west1", description="demo images"
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands[1][-1] == "--description=demo images"
    assert "--location=europe-west1" in fr.commands[1]


def test_build_image_success_exact_commands(source_dir: Path):
    source = str(source_dir)
    uri = f"{REGION}-docker.pkg.dev/{PROJECT}/{REPO}/{IMAGE}:latest"
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            returncode=0,
            stdout="{}",
        )
        fr.on(
            "gcloud",
            "artifacts",
            "docker",
            "images",
            "describe",
            returncode=1,
            stderr="NOT_FOUND: image not found",
        )
        fr.on("gcloud", "builds", "submit", returncode=0, stdout="{}")
        result = artifacts.build_image(
            artifacts.BuildImage(repository=REPO, image=IMAGE, source=source),
            CTX,
        )
    assert result.status == Status.CREATED
    assert result.resource == uri
    abs_source = os.path.abspath(str(source_dir))
    assert fr.commands == [
        [
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            REPO,
            f"--location={REGION}",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ],
        [
            "gcloud",
            "artifacts",
            "docker",
            "images",
            "describe",
            uri,
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ],
        [
            "gcloud",
            "builds",
            "submit",
            abs_source,
            f"--tag={uri}",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
            f"--region={REGION}",
        ],
    ]
    joined = " ".join(" ".join(cmd) for cmd in fr.commands)
    assert "docker build" not in joined
    assert "docker push" not in joined


def test_build_image_already_exists(source_dir: Path):
    uri = f"{REGION}-docker.pkg.dev/{PROJECT}/{REPO}/{IMAGE}:v1"
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "artifacts", "repositories", "describe", returncode=0, stdout="{}")
        fr.on(
            "gcloud",
            "artifacts",
            "docker",
            "images",
            "describe",
            returncode=0,
            stdout="{}",
        )
        result = artifacts.build_image(
            artifacts.BuildImage(
                repository=REPO, image=IMAGE, source=str(source_dir), tag="v1"
            ),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert result.resource == uri
    assert all(cmd[1:3] != ["builds", "submit"] for cmd in fr.commands)


def test_build_image_failure(source_dir: Path):
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "artifacts", "repositories", "describe", returncode=0, stdout="{}")
        fr.on(
            "gcloud",
            "artifacts",
            "docker",
            "images",
            "describe",
            returncode=1,
            stderr="NOT_FOUND",
        )
        fr.on(
            "gcloud",
            "builds",
            "submit",
            returncode=1,
            stderr="ERROR: (gcloud.builds.submit) INVALID_ARGUMENT: Dockerfile required",
        )
        result = artifacts.build_image(
            artifacts.BuildImage(
                repository=REPO, image=IMAGE, source=str(source_dir)
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "INVALID_ARGUMENT" in result.message


def test_build_image_missing_repo(source_dir: Path):
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            returncode=1,
            stderr="NOT_FOUND: Requested entity was not found.",
        )
        result = artifacts.build_image(
            artifacts.BuildImage(
                repository=REPO, image=IMAGE, source=str(source_dir)
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "create_repo" in result.message
    assert all(cmd[1:3] != ["builds", "submit"] for cmd in fr.commands)


def test_build_image_bad_name_rejected(source_dir: Path):
    with fake_runner(strict=True) as fr:
        result = artifacts.build_image(
            artifacts.BuildImage(
                repository="NOPE", image=IMAGE, source=str(source_dir)
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []
    with fake_runner(strict=True) as fr:
        result = artifacts.build_image(
            artifacts.BuildImage(
                repository=REPO, image="../etc", source=str(source_dir)
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []
    with fake_runner(strict=True) as fr:
        result = artifacts.build_image(
            artifacts.BuildImage(
                repository=REPO, image=IMAGE, source=str(source_dir), tag="bad tag"
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_build_image_rejects_missing_dockerfile(tmp_path: Path):
    with fake_runner(strict=True) as fr:
        result = artifacts.build_image(
            artifacts.BuildImage(
                repository=REPO, image=IMAGE, source=str(tmp_path)
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "Dockerfile" in result.message
    assert fr.commands == []


def test_build_image_rejects_remote_source():
    with fake_runner(strict=True) as fr:
        result = artifacts.build_image(
            artifacts.BuildImage(
                repository=REPO, image=IMAGE, source="gs://bucket/src.zip"
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_build_image_multiregion_omits_region_flag(source_dir: Path):
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "artifacts", "repositories", "describe", returncode=0, stdout="{}")
        fr.on(
            "gcloud",
            "artifacts",
            "docker",
            "images",
            "describe",
            returncode=1,
            stderr="NOT_FOUND",
        )
        fr.on("gcloud", "builds", "submit", returncode=0)
        result = artifacts.build_image(
            artifacts.BuildImage(
                repository=REPO,
                image=IMAGE,
                source=str(source_dir),
                location="us",
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    submit = [cmd for cmd in fr.commands if cmd[1:3] == ["builds", "submit"]][0]
    assert not any(arg.startswith("--region=") for arg in submit)


def test_delete_repo_success_exact_command():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "artifacts", "repositories", "delete", returncode=0)
        result = artifacts.delete_repo(artifacts.DeleteRepo(repository=REPO), CTX)
    assert result.status == Status.DELETED
    assert fr.commands == [
        [
            "gcloud",
            "artifacts",
            "repositories",
            "delete",
            REPO,
            f"--location={REGION}",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_delete_repo_already_absent_is_deleted():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "delete",
            returncode=1,
            stderr="ERROR: (gcloud.artifacts.repositories.delete) NOT_FOUND: Requested entity was not found.",
        )
        result = artifacts.delete_repo(artifacts.DeleteRepo(repository=REPO), CTX)
    assert result.status == Status.DELETED
    assert "already absent" in result.message


def test_delete_repo_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "delete",
            returncode=1,
            stderr="PERMISSION_DENIED",
        )
        result = artifacts.delete_repo(artifacts.DeleteRepo(repository=REPO), CTX)
    assert result.status == Status.FAILED
    assert "PERMISSION_DENIED" in result.message


def test_delete_repo_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = artifacts.delete_repo(artifacts.DeleteRepo(repository="Repo!"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_handlers_do_not_enable_apis(source_dir: Path):
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            returncode=1,
            stderr="NOT_FOUND",
        )
        fr.on("gcloud", "artifacts", "repositories", "create", returncode=0)
        artifacts.create_repo(artifacts.CreateRepo(repository=REPO), CTX)
        fr.on(
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            returncode=0,
            stdout="{}",
        )
        fr.on(
            "gcloud",
            "artifacts",
            "docker",
            "images",
            "describe",
            returncode=1,
            stderr="NOT_FOUND",
        )
        fr.on("gcloud", "builds", "submit", returncode=0)
        artifacts.build_image(
            artifacts.BuildImage(
                repository=REPO, image=IMAGE, source=str(source_dir)
            ),
            CTX,
        )
        fr.on("gcloud", "artifacts", "repositories", "delete", returncode=0)
        artifacts.delete_repo(artifacts.DeleteRepo(repository=REPO), CTX)
    for cmd in fr.commands:
        assert cmd[1:3] != ["services", "enable"]
        assert "enable" not in cmd
