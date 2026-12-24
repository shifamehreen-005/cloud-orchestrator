from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestrator_core import runner
from orchestrator_core.registry import Cost, Maturity, RunContext, all_actions, get
from orchestrator_core.results import Status
from orchestrator_core.services import cloud_storage as storage
from orchestrator_core.testing import fake_runner
from orchestrator_core.validate import ValidationError

PROJECT = "my-gcp-project"
BUCKET = "demo-lost-found"
CTX = RunContext(project=PROJECT, region="us-central1", name_prefix="demo")


def _ctx(**kwargs) -> RunContext:
    data = {"project": PROJECT, "region": "us-central1", "name_prefix": "demo"}
    data.update(kwargs)
    return RunContext(**data)


@pytest.fixture
def source_file(tmp_path: Path) -> Path:
    path = tmp_path / "notes.txt"
    path.write_text("lost keys\n", encoding="utf-8")
    return path


def test_actions_registered_offline_tested_and_safe_defaults():
    names = {
        "storage.create_bucket",
        "storage.upload_blob",
        "storage.set_lifecycle_rule",
        "storage.set_public_read",
        "storage.delete_bucket",
    }
    registered = all_actions()
    assert names <= set(registered)
    for name in names:
        act = get(name)
        assert act is not None
        assert act.maturity == Maturity.OFFLINE_TESTED
        assert act.cost == Cost.FREE
        assert act.apis == ("storage.googleapis.com",)
        assert act.docs
    assert get("storage.set_public_read").destructive is True
    assert get("storage.set_public_read").needs_approval is True
    assert get("storage.delete_bucket").destructive is True
    assert get("storage.delete_bucket").needs_approval is True
    assert get("storage.create_bucket").creates is True
    assert get("storage.upload_blob").creates is True


# --- create_bucket ---


def test_create_bucket_success_and_exact_command():
    with fake_runner(strict=False) as fr:
        result = storage.create_bucket(storage.CreateBucket(bucket=BUCKET), CTX)
    assert result.status == Status.CREATED
    assert result.resource == BUCKET
    assert fr.commands == [
        [
            "gcloud",
            "storage",
            "buckets",
            "create",
            f"gs://{BUCKET}",
            "--location=us-central1",
            "--uniform-bucket-level-access",
            "--public-access-prevention",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_create_bucket_already_owned_on_409():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "create",
            returncode=1,
            stderr="HTTPError 409: You already own this bucket. Please select another name.",
        )
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "list",
            stdout=json.dumps([{"name": BUCKET}]),
        )
        result = storage.create_bucket(storage.CreateBucket(bucket=BUCKET), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands[1] == [
        "gcloud",
        "storage",
        "buckets",
        "list",
        f"--filter=name={BUCKET}",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]


def test_create_bucket_409_owned_by_another_project(monkeypatch):
    monkeypatch.setattr(storage.secrets, "token_hex", lambda n: "ab12")
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "create",
            returncode=1,
            stderr="HTTPError 409: The requested bucket name is not available.",
        )
        fr.on("gcloud", "storage", "buckets", "list", stdout="[]")
        result = storage.create_bucket(storage.CreateBucket(bucket=BUCKET), CTX)
    assert result.status == Status.FAILED
    assert "name owned by another project" in result.message
    assert result.details["suggested_name"] == f"demo-{BUCKET}-ab12"


def test_create_bucket_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "create",
            returncode=1,
            stderr="HTTPError 403: forbidden",
        )
        result = storage.create_bucket(storage.CreateBucket(bucket=BUCKET), CTX)
    assert result.status == Status.FAILED
    assert "403" in result.message
    assert len(fr.commands) == 1


def test_create_bucket_rejects_bad_name():
    with fake_runner(strict=True) as fr:
        with pytest.raises(ValidationError):
            storage.create_bucket(storage.CreateBucket(bucket="Bad_Name"), CTX)
        with pytest.raises(ValidationError):
            storage.create_bucket(storage.CreateBucket(bucket="googbucket"), CTX)
        with pytest.raises(ValidationError):
            storage.create_bucket(storage.CreateBucket(bucket="-starts-with-dash"), CTX)
    assert fr.commands == []


def test_create_bucket_uses_explicit_location():
    with fake_runner(strict=False) as fr:
        storage.create_bucket(
            storage.CreateBucket(bucket=BUCKET, location="US-EAST1"), CTX
        )
    assert "--location=us-east1" in fr.commands[0]


# --- upload_blob ---


def test_upload_blob_success_and_exact_commands(source_file: Path):
    dest = "inbox/notes.txt"
    with fake_runner(strict=False) as fr:
        fr.on(
            "gcloud",
            "storage",
            "objects",
            "describe",
            returncode=1,
            stderr="HTTPError 404: Not Found",
        )
        result = storage.upload_blob(
            storage.UploadBlob(bucket=BUCKET, source=str(source_file), destination=dest),
            CTX,
        )
    assert result.status == Status.CREATED
    assert result.resource == f"gs://{BUCKET}/{dest}"
    assert fr.commands == [
        [
            "gcloud",
            "storage",
            "objects",
            "describe",
            f"gs://{BUCKET}/{dest}",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ],
        [
            "gcloud",
            "storage",
            "cp",
            str(source_file),
            f"gs://{BUCKET}/{dest}",
            f"--project={PROJECT}",
            "--quiet",
        ],
    ]


def test_upload_blob_already_exists(source_file: Path):
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "objects",
            "describe",
            stdout=json.dumps({"name": "notes.txt"}),
        )
        result = storage.upload_blob(
            storage.UploadBlob(bucket=BUCKET, source=str(source_file)),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert all(cmd[1:3] != ["storage", "cp"] for cmd in fr.commands)


def test_upload_blob_failure(source_file: Path):
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "objects",
            "describe",
            returncode=1,
            stderr="HTTPError 404: Not Found",
        )
        fr.on(
            "gcloud",
            "storage",
            "cp",
            returncode=1,
            stderr="HTTPError 403: forbidden",
        )
        result = storage.upload_blob(
            storage.UploadBlob(bucket=BUCKET, source=str(source_file)),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "403" in result.message


def test_upload_blob_rejects_bad_names(source_file: Path):
    with fake_runner(strict=True) as fr:
        with pytest.raises(ValidationError):
            storage.upload_blob(
                storage.UploadBlob(bucket="NOPE", source=str(source_file)), CTX
            )
        with pytest.raises(ValidationError):
            storage.upload_blob(
                storage.UploadBlob(
                    bucket=BUCKET, source=str(source_file), destination="-flag"
                ),
                CTX,
            )
        with pytest.raises(ValidationError):
            storage.upload_blob(
                storage.UploadBlob(bucket=BUCKET, source="-evil.txt"), CTX
            )
        with pytest.raises(ValidationError):
            storage.upload_blob(
                storage.UploadBlob(
                    bucket=BUCKET, source=str(source_file), destination="../escape"
                ),
                CTX,
            )
    assert fr.commands == []


# --- set_lifecycle_rule ---


def test_set_lifecycle_rule_success_and_exact_command():
    captured: dict = {}
    desired = {
        "rule": [
            {"action": {"type": "Delete"}, "condition": {"age": 30}},
        ]
    }
    with fake_runner(strict=False) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "describe",
            stdout=json.dumps({"name": BUCKET, "lifecycle_config": None}),
        )
        inner = fr.__call__

        def wrapped(args, stdin, timeout, env):
            for arg in args:
                if isinstance(arg, str) and arg.startswith("--lifecycle-file="):
                    path = arg.split("=", 1)[1]
                    captured["path"] = path
                    captured["json"] = json.loads(Path(path).read_text(encoding="utf-8"))
                    captured["cmd"] = list(args)
            return inner(args, stdin, timeout, env)

        runner.set_backend(wrapped)
        result = storage.set_lifecycle_rule(
            storage.SetLifecycleRule(bucket=BUCKET, expire_after_days=30),
            CTX,
        )
    assert result.status == Status.UPDATED
    assert captured["json"] == desired
    assert captured["cmd"][:5] == [
        "gcloud",
        "storage",
        "buckets",
        "update",
        f"gs://{BUCKET}",
    ]
    assert captured["cmd"][-2:] == [f"--project={PROJECT}", "--quiet"]
    assert captured["cmd"][5].startswith("--lifecycle-file=")


def test_set_lifecycle_rule_already_matches():
    current = {
        "name": BUCKET,
        "lifecycle_config": {
            "rule": [{"action": {"type": "Delete"}, "condition": {"age": 14}}]
        },
    }
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "describe",
            stdout=json.dumps(current),
        )
        result = storage.set_lifecycle_rule(
            storage.SetLifecycleRule(bucket=BUCKET, expire_after_days=14),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert all(cmd[3] != "update" for cmd in fr.commands)


def test_set_lifecycle_rule_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "describe",
            stdout=json.dumps({"name": BUCKET}),
        )
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "update",
            returncode=1,
            stderr="HTTPError 403: forbidden",
        )
        result = storage.set_lifecycle_rule(
            storage.SetLifecycleRule(bucket=BUCKET, expire_after_days=7),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "403" in result.message


def test_set_lifecycle_rule_rejects_bad_name():
    with fake_runner(strict=True) as fr:
        with pytest.raises(ValidationError):
            storage.set_lifecycle_rule(
                storage.SetLifecycleRule(bucket="BAD NAME", expire_after_days=7),
                CTX,
            )
    assert fr.commands == []


def test_set_lifecycle_rule_requires_a_condition():
    with fake_runner(strict=True) as fr:
        result = storage.set_lifecycle_rule(storage.SetLifecycleRule(bucket=BUCKET), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- set_public_read ---


def test_set_public_read_success_and_exact_commands():
    with fake_runner(strict=False) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "describe",
            stdout=json.dumps(
                {"name": BUCKET, "public_access_prevention": "enforced"}
            ),
        )
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "get-iam-policy",
            stdout=json.dumps({"bindings": []}),
        )
        result = storage.set_public_read(storage.SetPublicRead(bucket=BUCKET), CTX)
    assert result.status == Status.UPDATED
    assert fr.commands == [
        [
            "gcloud",
            "storage",
            "buckets",
            "describe",
            f"gs://{BUCKET}",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ],
        [
            "gcloud",
            "storage",
            "buckets",
            "get-iam-policy",
            f"gs://{BUCKET}",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ],
        [
            "gcloud",
            "storage",
            "buckets",
            "update",
            f"gs://{BUCKET}",
            "--no-public-access-prevention",
            f"--project={PROJECT}",
            "--quiet",
        ],
        [
            "gcloud",
            "storage",
            "buckets",
            "add-iam-policy-binding",
            f"gs://{BUCKET}",
            "--member=allUsers",
            "--role=roles/storage.objectViewer",
            f"--project={PROJECT}",
            "--quiet",
        ],
    ]


def test_set_public_read_already_public():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "describe",
            stdout=json.dumps(
                {"name": BUCKET, "public_access_prevention": "inherited"}
            ),
        )
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "get-iam-policy",
            stdout=json.dumps(
                {
                    "bindings": [
                        {
                            "role": "roles/storage.objectViewer",
                            "members": ["allUsers"],
                        }
                    ]
                }
            ),
        )
        result = storage.set_public_read(storage.SetPublicRead(bucket=BUCKET), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert all("add-iam-policy-binding" not in cmd for cmd in fr.commands)


def test_set_public_read_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "describe",
            stdout=json.dumps(
                {"name": BUCKET, "public_access_prevention": "enforced"}
            ),
        )
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "get-iam-policy",
            stdout=json.dumps({"bindings": []}),
        )
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "update",
            returncode=1,
            stderr="HTTPError 412: org policy prevents disabling public access prevention",
        )
        result = storage.set_public_read(storage.SetPublicRead(bucket=BUCKET), CTX)
    assert result.status == Status.FAILED
    assert "412" in result.message


def test_set_public_read_rejects_bad_name():
    with fake_runner(strict=True) as fr:
        with pytest.raises(ValidationError):
            storage.set_public_read(storage.SetPublicRead(bucket="goog-public"), CTX)
    assert fr.commands == []


# --- delete_bucket ---


def test_delete_bucket_success_and_exact_command():
    with fake_runner(strict=False) as fr:
        result = storage.delete_bucket(storage.DeleteBucket(bucket=BUCKET), CTX)
    assert result.status == Status.DELETED
    assert fr.commands == [
        [
            "gcloud",
            "storage",
            "buckets",
            "delete",
            f"gs://{BUCKET}",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_delete_bucket_already_absent():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "delete",
            returncode=1,
            stderr="HTTPError 404: Not Found",
        )
        result = storage.delete_bucket(storage.DeleteBucket(bucket=BUCKET), CTX)
    assert result.status == Status.DELETED
    assert "already absent" in result.message


def test_delete_bucket_failure_when_not_empty():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "delete",
            returncode=1,
            stderr="HTTPError 409: The bucket you tried to delete is not empty.",
        )
        result = storage.delete_bucket(storage.DeleteBucket(bucket=BUCKET), CTX)
    assert result.status == Status.FAILED
    assert "not empty" in result.message


def test_delete_bucket_rejects_bad_name():
    with fake_runner(strict=True) as fr:
        with pytest.raises(ValidationError):
            storage.delete_bucket(storage.DeleteBucket(bucket="UPPER"), CTX)
    assert fr.commands == []


def test_rejects_invalid_project():
    with fake_runner(strict=True) as fr:
        with pytest.raises(ValidationError):
            storage.create_bucket(
                storage.CreateBucket(bucket=BUCKET),
                _ctx(project="BAD"),
            )
    assert fr.commands == []
