"""IAM service plugin: service accounts and role grants.

See docs/build-on-it.md. Handlers never enable APIs, never print, and never
rewrite caller-supplied IDs.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import different
from orchestrator_core.validate import ValidationError

_ALLOWED_RESOURCE_TYPES = ("bucket", "topic", "secret")
_RESOURCE_KIND = {"bucket": "bucket", "topic": "pubsub_id", "secret": "secret"}
_ALREADY_EXISTS_MARKERS = ("already exists", "ALREADY_EXISTS", "alreadyExists")


class CreateSa(BaseModel):
    account_id: str
    display_name: str = ""
    description: str = ""


class GrantRole(BaseModel):
    member: str
    role: str


class GrantResourceRole(BaseModel):
    resource_type: str
    resource: str
    member: str
    role: str
    location: str = ""


class DeleteSa(BaseModel):
    account_id: str


def _fail(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, message.strip()[:500])


def _stderr(result: runner.RunResult) -> str:
    return (result.stderr or result.stdout or "gcloud command failed").strip()[:500]


def _check_project(ctx: RunContext) -> str:
    return validate.check("project", ctx.project)


def _check_account_id(account_id: str) -> str:
    if not isinstance(account_id, str) or "@" in account_id:
        raise ValidationError(
            f"invalid service_account name: {account_id!r}; "
            "pass the account ID (for example pubsub-sa), not an email. "
            "IDs are not rewritten."
        )
    return validate.check("service_account", account_id)


def _check_role(role: str) -> str:
    if not isinstance(role, str) or "roles/" not in role:
        raise ValidationError(
            f"invalid role name: {role!r}; role must match roles/... "
            "or projects/<project>/roles/.... IDs are not rewritten."
        )
    return validate.check("role", role)


def _check_member(member: str) -> str:
    if member in ("allUsers", "allAuthenticatedUsers"):
        raise ValidationError(
            f"invalid member name: {member!r}; public principals are not granted "
            "by iam.grant_role or iam.grant_resource_role"
        )
    if not isinstance(member, str) or ":" not in member:
        raise ValidationError(
            f"invalid member name: {member!r}; member must look like "
            "user:..., serviceAccount:..., group:..., or domain:.... "
            "IDs are not rewritten."
        )
    return validate.check("member", member)


def _check_optional_text(kind: str, value: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError(f"invalid {kind}: {value!r}")
    if "\x00" in value or "\n" in value or "\r" in value:
        raise ValidationError(f"invalid {kind}: control character in value")
    return value


def _sa_email(account_id: str, project: str) -> str:
    return f"{account_id}@{project}.iam.gserviceaccount.com"


def _already_exists(stderr: str) -> bool:
    text = stderr or ""
    return any(marker in text for marker in _ALREADY_EXISTS_MARKERS)


def _parse_json(stdout: str, what: str) -> Any:
    raw = (stdout or "").strip()
    if not raw:
        return [] if what == "service account list" else {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"could not parse {what} JSON: {exc}") from exc


def _list_service_accounts(project: str) -> tuple[list[dict] | None, str]:
    result = runner.run_gcloud(
        [
            "iam",
            "service-accounts",
            "list",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )
    if not result.ok:
        return None, _stderr(result)
    try:
        parsed = _parse_json(result.stdout, "service account list")
    except ValidationError as exc:
        return None, str(exc)
    if parsed == {}:
        parsed = []
    if not isinstance(parsed, list):
        return None, "service account list JSON was not an array"
    return parsed, ""


def _existing_sa(name: str, accounts: list[dict], email: str) -> ActionResult:
    if any(a.get("email") == email and a.get("disabled") for a in accounts if isinstance(a, dict)):
        return different(name, email, "this account is turned off", "Turn it on in IAM, Service accounts, or use another name.")
    return ActionResult(
        name, Status.EXISTS_OWNED, email,
        "service account already exists in this project. It keeps any access it already had.",
    )


def _sa_in_project(accounts: list[dict], email: str) -> bool:
    for item in accounts:
        if isinstance(item, dict) and item.get("email") == email:
            return True
    return False


def _policy_has_binding(policy: Any, role: str, member: str) -> bool:
    if not isinstance(policy, dict):
        return False
    for binding in policy.get("bindings") or []:
        if not isinstance(binding, dict) or binding.get("condition"):
            continue  # A grant with a condition gives less than the plan says.
        if binding.get("role") == role and member in (binding.get("members") or []):
            return True
    return False


def _get_policy(args: list[str]) -> tuple[Any | None, str]:
    result = runner.run_gcloud(args)
    if not result.ok:
        return None, _stderr(result)
    try:
        parsed = _parse_json(result.stdout, "IAM policy")
    except ValidationError as exc:
        return None, str(exc)
    if parsed == []:
        parsed = {}
    if not isinstance(parsed, dict):
        return None, "IAM policy JSON was not an object"
    return parsed, ""


@action(
    "iam.create_sa",
    params=CreateSa,
    summary="Create a service account in the project",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("iam.googleapis.com",),
    creates=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/create",
        "https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/list",
        "https://cloud.google.com/iam/docs/service-accounts-create",
    ),
)
def create_sa(p: CreateSa, ctx: RunContext) -> ActionResult:
    name = "iam.create_sa"
    try:
        project = _check_project(ctx)
        account_id = _check_account_id(p.account_id)
        display_name = _check_optional_text("display_name", p.display_name)
        description = _check_optional_text("description", p.description)
    except ValidationError as exc:
        return _fail(name, getattr(p, "account_id", ""), str(exc))

    email = _sa_email(account_id, project)
    accounts, err = _list_service_accounts(project)
    if accounts is None:
        return _fail(name, email, err)
    if _sa_in_project(accounts, email):
        return _existing_sa(name, accounts, email)

    cmd = ["iam", "service-accounts", "create", account_id]
    if display_name:
        cmd.append(f"--display-name={display_name}")
    if description:
        cmd.append(f"--description={description}")
    cmd.extend([f"--project={project}", "--quiet"])
    created = runner.run_gcloud(cmd)
    if created.ok:
        return ActionResult(name, Status.CREATED, email)

    if _already_exists(created.stderr):
        accounts, err = _list_service_accounts(project)
        if accounts is None:
            return _fail(name, email, err)
        if _sa_in_project(accounts, email):
            return _existing_sa(name, accounts, email)
        return _fail(name, email, created.stderr)
    return _fail(name, email, _stderr(created))


def _grant(
    *,
    action_name: str,
    resource: str,
    member: str,
    role: str,
    get_args: list[str],
    add_args: list[str],
) -> ActionResult:
    policy, err = _get_policy(get_args)
    if policy is None:
        return _fail(action_name, resource, err)
    if _policy_has_binding(policy, role, member):
        return ActionResult(
            action_name,
            Status.EXISTS_OWNED,
            resource,
            f"{member} already has {role}",
        )
    added = runner.run_gcloud(add_args)
    if added.ok:
        return ActionResult(action_name, Status.UPDATED, resource, f"granted {role} to {member}")
    return _fail(action_name, resource, _stderr(added))


@action(
    "iam.grant_role",
    params=GrantRole,
    summary="Grant a project-level IAM role to a member",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("cloudresourcemanager.googleapis.com",),
    creates=False,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/projects/add-iam-policy-binding",
        "https://cloud.google.com/sdk/gcloud/reference/projects/get-iam-policy",
    ),
)
def grant_role(p: GrantRole, ctx: RunContext) -> ActionResult:
    name = "iam.grant_role"
    try:
        project = _check_project(ctx)
        member = _check_member(p.member)
        role = _check_role(p.role)
    except ValidationError as exc:
        return _fail(name, getattr(ctx, "project", ""), str(exc))

    return _grant(
        action_name=name,
        resource=project,
        member=member,
        role=role,
        get_args=[
            "projects",
            "get-iam-policy",
            project,
            f"--project={project}",
            "--format=json",
            "--quiet",
        ],
        add_args=[
            "projects",
            "add-iam-policy-binding",
            project,
            f"--member={member}",
            f"--role={role}",
            f"--project={project}",
            "--quiet",
        ],
    )


def _resource_iam_commands(
    resource_type: str, resource: str, project: str, member: str, role: str, location: str
) -> tuple[list[str], list[str]]:
    if resource_type == "bucket":
        url = f"gs://{resource}"
        get_args = [
            "storage",
            "buckets",
            "get-iam-policy",
            url,
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
        add_args = [
            "storage",
            "buckets",
            "add-iam-policy-binding",
            url,
            f"--member={member}",
            f"--role={role}",
            f"--project={project}",
            "--quiet",
        ]
        return get_args, add_args
    if resource_type == "topic":
        get_args = [
            "pubsub",
            "topics",
            "get-iam-policy",
            resource,
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
        add_args = [
            "pubsub",
            "topics",
            "add-iam-policy-binding",
            resource,
            f"--member={member}",
            f"--role={role}",
            f"--project={project}",
            "--quiet",
        ]
        return get_args, add_args
    get_args = ["secrets", "get-iam-policy", resource]
    add_args = [
        "secrets",
        "add-iam-policy-binding",
        resource,
        f"--member={member}",
        f"--role={role}",
    ]
    if location:
        get_args.append(f"--location={location}")
        add_args.append(f"--location={location}")
    get_args.extend([f"--project={project}", "--format=json", "--quiet"])
    add_args.extend([f"--project={project}", "--quiet"])
    return get_args, add_args


@action(
    "iam.grant_resource_role",
    params=GrantResourceRole,
    summary="Grant an IAM role on a bucket, Pub/Sub topic, or secret",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("storage.googleapis.com", "pubsub.googleapis.com", "secretmanager.googleapis.com"),
    creates=False,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/storage/buckets/add-iam-policy-binding",
        "https://cloud.google.com/sdk/gcloud/reference/storage/buckets/get-iam-policy",
        "https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/add-iam-policy-binding",
        "https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/get-iam-policy",
        "https://cloud.google.com/sdk/gcloud/reference/secrets/add-iam-policy-binding",
        "https://cloud.google.com/sdk/gcloud/reference/secrets/get-iam-policy",
    ),
)
def grant_resource_role(p: GrantResourceRole, ctx: RunContext) -> ActionResult:
    name = "iam.grant_resource_role"
    resource_label = getattr(p, "resource", "")
    try:
        project = _check_project(ctx)
        member = _check_member(p.member)
        role = _check_role(p.role)
        resource_type = p.resource_type
        if resource_type not in _ALLOWED_RESOURCE_TYPES:
            raise ValidationError(
                f"invalid resource_type: {resource_type!r}; "
                "must be exactly bucket, topic, or secret"
            )
        if isinstance(p.resource, str) and p.resource.startswith("gs://"):
            raise ValidationError(
                f"invalid {resource_type} name: {p.resource!r}; "
                "pass the bare resource name, not a gs:// URL. IDs are not rewritten."
            )
        resource = validate.check(_RESOURCE_KIND[resource_type], p.resource)
        if resource_type == "secret" and not resource[0].isalnum():
            raise ValidationError(
                f"invalid secret name: {resource!r}; "
                "secret names must start with a letter or digit so they cannot be parsed as a flag"
            )
        location = p.location or ""
        if location:
            if resource_type != "secret":
                raise ValidationError("location is only valid when resource_type is secret")
            validate.check("location", location)
        resource_label = f"{resource_type}:{resource}"
    except ValidationError as exc:
        return _fail(name, resource_label, str(exc))

    get_args, add_args = _resource_iam_commands(
        resource_type, resource, project, member, role, location
    )
    return _grant(
        action_name=name,
        resource=resource_label,
        member=member,
        role=role,
        get_args=get_args,
        add_args=add_args,
    )


@action(
    "iam.delete_sa",
    params=DeleteSa,
    summary="Delete a service account from the project",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("iam.googleapis.com",),
    creates=False,
    destructive=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/delete",
        "https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/list",
    ),
)
def delete_sa(p: DeleteSa, ctx: RunContext) -> ActionResult:
    name = "iam.delete_sa"
    try:
        project = _check_project(ctx)
        account_id = _check_account_id(p.account_id)
    except ValidationError as exc:
        return _fail(name, getattr(p, "account_id", ""), str(exc))

    email = _sa_email(account_id, project)
    accounts, err = _list_service_accounts(project)
    if accounts is None:
        return _fail(name, email, err)
    if not _sa_in_project(accounts, email):
        return ActionResult(
            name, Status.OK, email, "service account is already absent from this project"
        )

    deleted = runner.run_gcloud(
        [
            "iam",
            "service-accounts",
            "delete",
            email,
            f"--project={project}",
            "--quiet",
        ]
    )
    if deleted.ok:
        return ActionResult(name, Status.DELETED, email)
    return _fail(name, email, _stderr(deleted))
