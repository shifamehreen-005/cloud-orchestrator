"""Offline tests for the Secret Manager plugin. Dummy values only."""

from __future__ import annotations

import base64
import hashlib
import json

import pytest

from orchestrator_core.registry import Cost, Maturity, RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.services import secret_manager as sm
from orchestrator_core.testing import fake_runner

PROJECT = "demo-project"
SECRET_ID = "db-password"
DUMMY = "DummyPass-123"
CTX = RunContext(project=PROJECT)


def _b64(value: str = DUMMY) -> str:
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def _access_json(value: str = DUMMY) -> str:
    return json.dumps({"name": f"projects/{PROJECT}/secrets/{SECRET_ID}/versions/1", "payload": {"data": _b64(value)}})


def _describe_json() -> str:
    return json.dumps({"name": f"projects/{PROJECT}/secrets/{SECRET_ID}"})


def _assert_no_secret(result, fr, secret: str = DUMMY) -> None:
    blob = json.dumps(
        {
            "status": result.status.value,
            "resource": result.resource,
            "message": result.message,
            "details": result.details,
        }
    )
    assert secret not in blob
    for call in fr.calls:
        assert secret not in " ".join(call["args"])
        if call["stdin"]:
            assert call["args"][1:3] in (["secrets", "create"], ["secrets", "versions"])


def test_actions_registered_with_honest_metadata():
    create = get("secret_manager.create_secret")
    add = get("secret_manager.add_version")
    access = get("secret_manager.access_secret")
    delete = get("secret_manager.delete_secret")
    assert create and add and access and delete
    for item in (create, add, access, delete):
        assert item.maturity == Maturity.OFFLINE_TESTED
        assert item.cost == Cost.LOW
        assert item.apis == ("secretmanager.googleapis.com",)
        assert item.docs
    assert create.creates and add.creates
    assert not access.creates and not delete.creates
    assert delete.destructive
    assert delete.needs_approval
    assert not access.destructive


def test_create_secret_success_sends_value_on_stdin_only():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "describe",
            returncode=1,
            stderr="ERROR: (gcloud.secrets.describe) NOT_FOUND: Secret not found.",
        )
        fr.on("gcloud", "secrets", "create", returncode=0, stdout="Created secret.\n")
        result = sm.create_secret(sm.CreateSecret(secret_id=SECRET_ID, value=DUMMY), CTX)
        assert result.status == Status.CREATED
        assert result.resource == SECRET_ID
        assert fr.commands == [
            [
                "gcloud",
                "secrets",
                "describe",
                SECRET_ID,
                f"--project={PROJECT}",
                "--quiet",
                "--format=json",
            ],
            [
                "gcloud",
                "secrets",
                "create",
                SECRET_ID,
                "--data-file=-",
                "--replication-policy=automatic",
                f"--project={PROJECT}",
                "--quiet",
            ],
        ]
        assert fr.calls[0]["stdin"] is None
        assert fr.calls[1]["stdin"] == DUMMY
        _assert_no_secret(result, fr)


def test_create_secret_already_exists_does_not_add_a_version():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "secrets", "describe", returncode=0, stdout=_describe_json())
        result = sm.create_secret(sm.CreateSecret(secret_id=SECRET_ID, value=DUMMY), CTX)
        assert result.status == Status.EXISTS_OWNED
        assert fr.commands == [
            [
                "gcloud",
                "secrets",
                "describe",
                SECRET_ID,
                f"--project={PROJECT}",
                "--quiet",
                "--format=json",
            ]
        ]
        assert all(call["stdin"] in (None, "") for call in fr.calls)
        assert not any(cmd[1:4] == ["secrets", "versions", "add"] for cmd in fr.commands)
        _assert_no_secret(result, fr)


def test_create_secret_already_exists_race_does_not_add_a_version():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "describe",
            returncode=1,
            stderr="ERROR: (gcloud.secrets.describe) NOT_FOUND: not found.",
        )
        fr.on(
            "gcloud",
            "secrets",
            "create",
            returncode=1,
            stderr="ERROR: (gcloud.secrets.create) ALREADY_EXISTS: Secret already exists.",
        )
        result = sm.create_secret(sm.CreateSecret(secret_id=SECRET_ID, value=DUMMY), CTX)
        assert result.status == Status.EXISTS_OWNED
        assert not any(cmd[1:4] == ["secrets", "versions", "add"] for cmd in fr.commands)
        _assert_no_secret(result, fr)


def test_create_secret_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "describe",
            returncode=1,
            stderr="ERROR: (gcloud.secrets.describe) NOT_FOUND: not found.",
        )
        fr.on(
            "gcloud",
            "secrets",
            "create",
            returncode=1,
            stderr=f"ERROR: permission denied while writing {DUMMY}",
        )
        result = sm.create_secret(sm.CreateSecret(secret_id=SECRET_ID, value=DUMMY), CTX)
        assert result.status == Status.FAILED
        assert DUMMY not in result.message
        _assert_no_secret(result, fr)


def test_create_secret_describe_permission_error_does_not_create():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "describe",
            returncode=1,
            stderr="ERROR: (gcloud.secrets.describe) PERMISSION_DENIED: caller lacks permission",
        )
        result = sm.create_secret(sm.CreateSecret(secret_id=SECRET_ID, value=DUMMY), CTX)
        assert result.status == Status.FAILED
        assert fr.commands == [
            [
                "gcloud",
                "secrets",
                "describe",
                SECRET_ID,
                f"--project={PROJECT}",
                "--quiet",
                "--format=json",
            ]
        ]


@pytest.mark.parametrize("bad", ["", "--flag", "has space", "bad/name", "x" * 256])
def test_create_secret_rejects_bad_name(bad):
    with fake_runner(strict=True) as fr:
        result = sm.create_secret(sm.CreateSecret(secret_id=bad, value=DUMMY), CTX)
        assert result.status == Status.FAILED
        assert fr.commands == []
        _assert_no_secret(result, fr)


def test_add_version_success():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "versions",
            "add",
            returncode=0,
            stdout=json.dumps({"name": f"projects/{PROJECT}/secrets/{SECRET_ID}/versions/2"}),
        )
        result = sm.add_version(sm.AddVersion(secret_id=SECRET_ID, value=DUMMY), CTX)
        assert result.status == Status.UPDATED
        assert result.details["version"].endswith("/versions/2")
        assert fr.commands == [
            [
                "gcloud",
                "secrets",
                "versions",
                "add",
                SECRET_ID,
                "--data-file=-",
                f"--project={PROJECT}",
                "--quiet",
                "--format=json",
            ]
        ]
        assert fr.calls[0]["stdin"] == DUMMY
        _assert_no_secret(result, fr)


def test_add_version_when_secret_already_exists_adds_a_new_version():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "versions",
            "add",
            returncode=0,
            stdout=json.dumps({"name": f"projects/{PROJECT}/secrets/{SECRET_ID}/versions/3"}),
        )
        result = sm.add_version(sm.AddVersion(secret_id=SECRET_ID, value=DUMMY), CTX)
        assert result.status == Status.UPDATED
        assert fr.calls[0]["stdin"] == DUMMY
        _assert_no_secret(result, fr)


def test_add_version_failure_missing_secret():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "versions",
            "add",
            returncode=1,
            stderr="ERROR: (gcloud.secrets.versions.add) NOT_FOUND: Secret not found.",
        )
        result = sm.add_version(sm.AddVersion(secret_id=SECRET_ID, value=DUMMY), CTX)
        assert result.status == Status.FAILED
        assert "does not exist" in result.message
        _assert_no_secret(result, fr)


def test_add_version_rejects_bad_name():
    with fake_runner(strict=True) as fr:
        result = sm.add_version(sm.AddVersion(secret_id="--inject", value=DUMMY), CTX)
        assert result.status == Status.FAILED
        assert fr.commands == []


def test_access_secret_returns_only_length_and_fingerprint():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "secrets", "versions", "access", returncode=0, stdout=_access_json())
        result = sm.access_secret(sm.AccessSecret(secret_id=SECRET_ID), CTX)
        expected = hashlib.sha256(DUMMY.encode("utf-8")).hexdigest()
        assert result.status == Status.OK
        assert result.details == {
            "length": len(DUMMY.encode("utf-8")),
            "fingerprint": expected,
            "version": "latest",
        }
        assert "value" not in result.details
        assert fr.commands == [
            [
                "gcloud",
                "secrets",
                "versions",
                "access",
                "latest",
                f"--secret={SECRET_ID}",
                f"--project={PROJECT}",
                "--quiet",
                "--format=json",
            ]
        ]
        _assert_no_secret(result, fr)
        dumped = json.dumps(result.details)
        assert DUMMY not in dumped
        assert _b64() not in dumped


def test_access_secret_specific_version():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "secrets", "versions", "access", returncode=0, stdout=_access_json())
        result = sm.access_secret(sm.AccessSecret(secret_id=SECRET_ID, version="2"), CTX)
        assert result.status == Status.OK
        assert fr.commands[0][4] == "2"
        assert result.details["version"] == "2"


def test_access_secret_already_exists_is_the_success_path():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "secrets", "versions", "access", returncode=0, stdout=_access_json())
        result = sm.access_secret(sm.AccessSecret(secret_id=SECRET_ID, version="latest"), CTX)
        assert result.ok
        assert result.status == Status.OK


def test_access_secret_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "versions",
            "access",
            returncode=1,
            stderr="ERROR: (gcloud.secrets.versions.access) NOT_FOUND: Secret not found.",
            stdout=_access_json(),
        )
        result = sm.access_secret(sm.AccessSecret(secret_id=SECRET_ID), CTX)
        assert result.status == Status.FAILED
        _assert_no_secret(result, fr)
        assert _b64() not in result.message


def test_access_secret_rejects_bad_name_and_version():
    with fake_runner(strict=True) as fr:
        bad_name = sm.access_secret(sm.AccessSecret(secret_id="bad name"), CTX)
        bad_version = sm.access_secret(sm.AccessSecret(secret_id=SECRET_ID, version="latest;rm"), CTX)
        assert bad_name.status == Status.FAILED
        assert bad_version.status == Status.FAILED
        assert fr.commands == []


def test_delete_secret_success():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "secrets", "describe", returncode=0, stdout=_describe_json())
        fr.on("gcloud", "secrets", "delete", returncode=0)
        result = sm.delete_secret(sm.DeleteSecret(secret_id=SECRET_ID), CTX)
        assert result.status == Status.DELETED
        assert fr.commands == [
            [
                "gcloud",
                "secrets",
                "describe",
                SECRET_ID,
                f"--project={PROJECT}",
                "--quiet",
                "--format=json",
            ],
            [
                "gcloud",
                "secrets",
                "delete",
                SECRET_ID,
                f"--project={PROJECT}",
                "--quiet",
            ],
        ]


def test_delete_secret_already_absent_is_idempotent():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "describe",
            returncode=1,
            stderr="ERROR: (gcloud.secrets.describe) NOT_FOUND: Secret not found.",
        )
        result = sm.delete_secret(sm.DeleteSecret(secret_id=SECRET_ID), CTX)
        assert result.status == Status.OK
        assert "already absent" in result.message
        assert fr.commands == [
            [
                "gcloud",
                "secrets",
                "describe",
                SECRET_ID,
                f"--project={PROJECT}",
                "--quiet",
                "--format=json",
            ]
        ]


def test_delete_secret_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "secrets", "describe", returncode=0, stdout=_describe_json())
        fr.on(
            "gcloud",
            "secrets",
            "delete",
            returncode=1,
            stderr="ERROR: (gcloud.secrets.delete) PERMISSION_DENIED",
        )
        result = sm.delete_secret(sm.DeleteSecret(secret_id=SECRET_ID), CTX)
        assert result.status == Status.FAILED


def test_delete_secret_rejects_bad_name():
    with fake_runner(strict=True) as fr:
        result = sm.delete_secret(sm.DeleteSecret(secret_id="nope!"), CTX)
        assert result.status == Status.FAILED
        assert fr.commands == []


def test_handlers_never_print(capsys):
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "describe",
            returncode=1,
            stderr="NOT_FOUND: not found",
        )
        fr.on("gcloud", "secrets", "create", returncode=0)
        fr.on("gcloud", "secrets", "versions", "add", returncode=0, stdout="{}")
        fr.on("gcloud", "secrets", "versions", "access", returncode=0, stdout=_access_json())
        sm.create_secret(sm.CreateSecret(secret_id=SECRET_ID, value=DUMMY), CTX)
        sm.add_version(sm.AddVersion(secret_id=SECRET_ID, value=DUMMY), CTX)
        sm.access_secret(sm.AccessSecret(secret_id=SECRET_ID), CTX)
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == ""
        assert DUMMY not in captured.out
        assert DUMMY not in captured.err


def test_empty_and_oversize_values_are_rejected():
    with fake_runner(strict=True) as fr:
        empty = sm.create_secret(sm.CreateSecret(secret_id=SECRET_ID, value=""), CTX)
        huge = sm.add_version(sm.AddVersion(secret_id=SECRET_ID, value="x" * 65537), CTX)
        assert empty.status == Status.FAILED
        assert huge.status == Status.FAILED
        assert fr.commands == []


def test_invalid_project_is_rejected():
    with fake_runner(strict=True) as fr:
        ctx = RunContext(project="BAD")
        result = sm.create_secret(sm.CreateSecret(secret_id=SECRET_ID, value=DUMMY), ctx)
        assert result.status == Status.FAILED
        assert fr.commands == []
        _assert_no_secret(result, fr)
