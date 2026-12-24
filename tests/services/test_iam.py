"""Offline tests for the IAM plugin. Uses fake_runner only."""

from __future__ import annotations

import json

import pytest

from orchestrator_core.registry import Cost, Maturity, RunContext, discover, get
from orchestrator_core.results import Status
from orchestrator_core.services import iam
from orchestrator_core.testing import fake_runner

PROJECT = "demo-proj1"
ACCOUNT = "pubsub-sa"
EMAIL = f"{ACCOUNT}@{PROJECT}.iam.gserviceaccount.com"
MEMBER = f"serviceAccount:{EMAIL}"
ROLE = "roles/pubsub.publisher"
CTX = RunContext(project=PROJECT)

LIST_CMD = [
    "gcloud",
    "iam",
    "service-accounts",
    "list",
    f"--project={PROJECT}",
    "--format=json",
    "--quiet",
]


@pytest.fixture(autouse=True)
def _discover_iam():
    discover()


def _sa_list(*emails: str) -> str:
    return json.dumps([{"email": e} for e in emails])


def _policy(*bindings: tuple[str, list[str]]) -> str:
    return json.dumps(
        {"bindings": [{"role": role, "members": members} for role, members in bindings]}
    )


def test_actions_registered_offline_tested_and_free():
    names = {
        "iam.create_sa",
        "iam.grant_role",
        "iam.grant_resource_role",
        "iam.delete_sa",
    }
    for name in names:
        act = get(name)
        assert act is not None
        assert act.maturity == Maturity.OFFLINE_TESTED
        assert act.cost == Cost.FREE
        assert act.docs
    assert get("iam.delete_sa").destructive is True
    assert get("iam.create_sa").creates is True
    assert get("iam.grant_role").creates is False
    assert "iam.googleapis.com" in get("iam.create_sa").apis
    assert "cloudresourcemanager.googleapis.com" in get("iam.grant_role").apis


def test_create_sa_success_and_exact_commands():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, stdout=_sa_list())
        fr.on(
            "gcloud",
            "iam",
            "service-accounts",
            "create",
            stdout="",
        )
        result = iam.create_sa(
            iam.CreateSa(account_id=ACCOUNT, display_name="Pub/Sub SA", description="demo"),
            CTX,
        )
    assert result.status == Status.CREATED
    assert result.resource == EMAIL
    assert fr.commands == [
        LIST_CMD,
        [
            "gcloud",
            "iam",
            "service-accounts",
            "create",
            ACCOUNT,
            "--display-name=Pub/Sub SA",
            "--description=demo",
            f"--project={PROJECT}",
            "--quiet",
        ],
    ]
    assert all("services" not in cmd for cmd in fr.commands)


def test_create_sa_already_exists():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, stdout=_sa_list(EMAIL))
        result = iam.create_sa(iam.CreateSa(account_id=ACCOUNT), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert result.resource == EMAIL
    assert fr.commands == [LIST_CMD]


def test_create_sa_already_exists_after_create_conflict():
    from orchestrator_core import runner
    from orchestrator_core.runner import RunResult

    calls: list[list[str]] = []
    list_n = {"n": 0}

    def sequenced(args, stdin, timeout, env):
        calls.append(list(args))
        if list(args[: len(LIST_CMD)]) == LIST_CMD:
            list_n["n"] += 1
            stdout = _sa_list() if list_n["n"] == 1 else _sa_list(EMAIL)
            return RunResult(list(args), 0, stdout, "")
        if args[:4] == ["gcloud", "iam", "service-accounts", "create"]:
            return RunResult(
                list(args),
                1,
                "",
                (
                    "ERROR: (gcloud.iam.service-accounts.create) Resource in projects "
                    f"[{PROJECT}] is the subject of a conflict: Service account {ACCOUNT} "
                    f"already exists within project projects/{PROJECT}."
                ),
            )
        raise AssertionError(f"unexpected command: {args}")

    runner.set_backend(sequenced)
    try:
        result = iam.create_sa(iam.CreateSa(account_id=ACCOUNT), CTX)
    finally:
        runner.set_backend(None)
    assert result.status == Status.EXISTS_OWNED
    assert result.resource == EMAIL
    assert list_n["n"] == 2


def test_create_sa_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, stdout=_sa_list())
        fr.on(
            "gcloud",
            "iam",
            "service-accounts",
            "create",
            returncode=1,
            stderr="PERMISSION_DENIED: caller cannot create service accounts",
        )
        result = iam.create_sa(iam.CreateSa(account_id=ACCOUNT), CTX)
    assert result.status == Status.FAILED
    assert "PERMISSION_DENIED" in result.message


def test_create_sa_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = iam.create_sa(iam.CreateSa(account_id="Bad_Name"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_sa_email_is_not_rewritten():
    with fake_runner(strict=True) as fr:
        result = iam.create_sa(iam.CreateSa(account_id=EMAIL), CTX)
    assert result.status == Status.FAILED
    assert "not an email" in result.message
    assert fr.commands == []


def test_create_sa_missing_required_param():
    with pytest.raises(Exception):
        iam.CreateSa()


def test_grant_role_success_and_exact_commands():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "projects", "get-iam-policy", stdout=_policy())
        fr.on("gcloud", "projects", "add-iam-policy-binding", stdout="")
        result = iam.grant_role(iam.GrantRole(member=MEMBER, role=ROLE), CTX)
    assert result.status == Status.UPDATED
    assert fr.commands == [
        [
            "gcloud",
            "projects",
            "get-iam-policy",
            PROJECT,
            f"--project={PROJECT}",
            "--format=json",
            "--quiet",
        ],
        [
            "gcloud",
            "projects",
            "add-iam-policy-binding",
            PROJECT,
            f"--member={MEMBER}",
            f"--role={ROLE}",
            f"--project={PROJECT}",
            "--quiet",
        ],
    ]


def test_grant_role_already_exists():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "projects",
            "get-iam-policy",
            stdout=_policy((ROLE, [MEMBER])),
        )
        result = iam.grant_role(iam.GrantRole(member=MEMBER, role=ROLE), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert len(fr.commands) == 1


def test_grant_role_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "projects", "get-iam-policy", stdout=_policy())
        fr.on(
            "gcloud",
            "projects",
            "add-iam-policy-binding",
            returncode=1,
            stderr="PERMISSION_DENIED: cannot set IAM policy",
        )
        result = iam.grant_role(iam.GrantRole(member=MEMBER, role=ROLE), CTX)
    assert result.status == Status.FAILED
    assert "PERMISSION_DENIED" in result.message


def test_grant_role_rejects_role_without_roles_prefix():
    with fake_runner(strict=True) as fr:
        result = iam.grant_role(iam.GrantRole(member=MEMBER, role="pubsub.publisher"), CTX)
    assert result.status == Status.FAILED
    assert "roles/" in result.message
    assert fr.commands == []


def test_grant_role_rejects_bare_member():
    with fake_runner(strict=True) as fr:
        result = iam.grant_role(iam.GrantRole(member=EMAIL, role=ROLE), CTX)
    assert result.status == Status.FAILED
    assert "IDs are not rewritten" in result.message
    assert fr.commands == []


def test_grant_role_rejects_public_member():
    with fake_runner(strict=True) as fr:
        result = iam.grant_role(iam.GrantRole(member="allUsers", role=ROLE), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_grant_role_bad_project_rejected():
    with fake_runner(strict=True) as fr:
        result = iam.grant_role(
            iam.GrantRole(member=MEMBER, role=ROLE),
            RunContext(project="BAD"),
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


@pytest.mark.parametrize(
    "resource_type,resource,get_cmd,add_cmd",
    [
        (
            "bucket",
            "demo-bucket",
            [
                "gcloud",
                "storage",
                "buckets",
                "get-iam-policy",
                "gs://demo-bucket",
                f"--project={PROJECT}",
                "--format=json",
                "--quiet",
            ],
            [
                "gcloud",
                "storage",
                "buckets",
                "add-iam-policy-binding",
                "gs://demo-bucket",
                f"--member={MEMBER}",
                "--role=roles/storage.objectViewer",
                f"--project={PROJECT}",
                "--quiet",
            ],
        ),
        (
            "topic",
            "demo-topic",
            [
                "gcloud",
                "pubsub",
                "topics",
                "get-iam-policy",
                "demo-topic",
                f"--project={PROJECT}",
                "--format=json",
                "--quiet",
            ],
            [
                "gcloud",
                "pubsub",
                "topics",
                "add-iam-policy-binding",
                "demo-topic",
                f"--member={MEMBER}",
                "--role=roles/pubsub.publisher",
                f"--project={PROJECT}",
                "--quiet",
            ],
        ),
        (
            "secret",
            "demo-secret",
            [
                "gcloud",
                "secrets",
                "get-iam-policy",
                "demo-secret",
                f"--project={PROJECT}",
                "--format=json",
                "--quiet",
            ],
            [
                "gcloud",
                "secrets",
                "add-iam-policy-binding",
                "demo-secret",
                f"--member={MEMBER}",
                "--role=roles/secretmanager.secretAccessor",
                f"--project={PROJECT}",
                "--quiet",
            ],
        ),
    ],
)
def test_grant_resource_role_success_and_exact_commands(
    resource_type, resource, get_cmd, add_cmd
):
    role = next(a.split("=", 1)[1] for a in add_cmd if a.startswith("--role="))
    with fake_runner(strict=True) as fr:
        fr.on(*get_cmd, stdout=_policy())
        fr.on(*add_cmd[:4], stdout="")
        result = iam.grant_resource_role(
            iam.GrantResourceRole(
                resource_type=resource_type,
                resource=resource,
                member=MEMBER,
                role=role,
            ),
            CTX,
        )
    assert result.status == Status.UPDATED
    assert result.resource == f"{resource_type}:{resource}"
    assert fr.commands == [get_cmd, add_cmd]


def test_grant_resource_role_secret_with_location():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "secrets", "get-iam-policy", stdout=_policy())
        fr.on("gcloud", "secrets", "add-iam-policy-binding", stdout="")
        result = iam.grant_resource_role(
            iam.GrantResourceRole(
                resource_type="secret",
                resource="demo-secret",
                member=MEMBER,
                role="roles/secretmanager.secretAccessor",
                location="us-central1",
            ),
            CTX,
        )
    assert result.status == Status.UPDATED
    assert fr.commands[0] == [
        "gcloud",
        "secrets",
        "get-iam-policy",
        "demo-secret",
        "--location=us-central1",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert "--location=us-central1" in fr.commands[1]


def test_grant_resource_role_already_exists():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "storage",
            "buckets",
            "get-iam-policy",
            stdout=_policy(("roles/storage.objectViewer", [MEMBER])),
        )
        result = iam.grant_resource_role(
            iam.GrantResourceRole(
                resource_type="bucket",
                resource="demo-bucket",
                member=MEMBER,
                role="roles/storage.objectViewer",
            ),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert len(fr.commands) == 1


def test_grant_resource_role_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "pubsub", "topics", "get-iam-policy", stdout=_policy())
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "add-iam-policy-binding",
            returncode=1,
            stderr="NOT_FOUND: topic missing",
        )
        result = iam.grant_resource_role(
            iam.GrantResourceRole(
                resource_type="topic",
                resource="demo-topic",
                member=MEMBER,
                role=ROLE,
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "NOT_FOUND" in result.message


def test_grant_resource_role_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = iam.grant_resource_role(
            iam.GrantResourceRole(
                resource_type="bucket",
                resource="Bad_Bucket",
                member=MEMBER,
                role="roles/storage.objectViewer",
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_grant_resource_role_gs_url_not_rewritten():
    with fake_runner(strict=True) as fr:
        result = iam.grant_resource_role(
            iam.GrantResourceRole(
                resource_type="bucket",
                resource="gs://demo-bucket",
                member=MEMBER,
                role="roles/storage.objectViewer",
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "not rewritten" in result.message
    assert fr.commands == []


def test_grant_resource_role_secret_leading_hyphen_rejected():
    with fake_runner(strict=True) as fr:
        result = iam.grant_resource_role(
            iam.GrantResourceRole(
                resource_type="secret",
                resource="--flag",
                member=MEMBER,
                role="roles/secretmanager.secretAccessor",
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_grant_resource_role_unknown_type_rejected():
    with fake_runner(strict=True) as fr:
        result = iam.grant_resource_role(
            iam.GrantResourceRole(
                resource_type="Bucket",
                resource="demo-bucket",
                member=MEMBER,
                role="roles/storage.objectViewer",
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_grant_resource_role_get_policy_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "secrets",
            "get-iam-policy",
            returncode=1,
            stderr="NOT_FOUND: secret missing",
        )
        result = iam.grant_resource_role(
            iam.GrantResourceRole(
                resource_type="secret",
                resource="demo-secret",
                member=MEMBER,
                role="roles/secretmanager.secretAccessor",
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "NOT_FOUND" in result.message


def test_delete_sa_success_and_exact_commands():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, stdout=_sa_list(EMAIL))
        fr.on("gcloud", "iam", "service-accounts", "delete", stdout="")
        result = iam.delete_sa(iam.DeleteSa(account_id=ACCOUNT), CTX)
    assert result.status == Status.DELETED
    assert result.resource == EMAIL
    assert fr.commands == [
        LIST_CMD,
        [
            "gcloud",
            "iam",
            "service-accounts",
            "delete",
            EMAIL,
            f"--project={PROJECT}",
            "--quiet",
        ],
    ]


def test_delete_sa_already_absent():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, stdout=_sa_list())
        result = iam.delete_sa(iam.DeleteSa(account_id=ACCOUNT), CTX)
    assert result.status == Status.OK
    assert result.ok
    assert fr.commands == [LIST_CMD]


def test_delete_sa_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, stdout=_sa_list(EMAIL))
        fr.on(
            "gcloud",
            "iam",
            "service-accounts",
            "delete",
            returncode=1,
            stderr="PERMISSION_DENIED: cannot delete service account",
        )
        result = iam.delete_sa(iam.DeleteSa(account_id=ACCOUNT), CTX)
    assert result.status == Status.FAILED
    assert "PERMISSION_DENIED" in result.message


def test_delete_sa_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = iam.delete_sa(iam.DeleteSa(account_id="-bad"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_delete_sa_list_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, returncode=1, stderr="PERMISSION_DENIED: cannot list")
        result = iam.delete_sa(iam.DeleteSa(account_id=ACCOUNT), CTX)
    assert result.status == Status.FAILED
    assert "PERMISSION_DENIED" in result.message


def test_custom_project_role_accepted():
    role = f"projects/{PROJECT}/roles/customPubsub"
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "projects", "get-iam-policy", stdout=_policy())
        fr.on("gcloud", "projects", "add-iam-policy-binding", stdout="")
        result = iam.grant_role(iam.GrantRole(member=MEMBER, role=role), CTX)
    assert result.status == Status.UPDATED
    assert f"--role={role}" in fr.commands[1]
