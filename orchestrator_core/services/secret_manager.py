"""Secret Manager plugin. Values travel only on gcloud stdin and never leave in results."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any

from pydantic import BaseModel, SecretStr

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status

_API = ("secretmanager.googleapis.com",)
_MAX_SECRET_BYTES = 65536
_VERSION_RE = re.compile(r"^(latest|[1-9][0-9]{0,18})$")
_NOT_FOUND_MARKERS = ("NOT_FOUND", "not found", "was not found", "HTTPError 404", "[404]")
_ALREADY_EXISTS_MARKERS = ("ALREADY_EXISTS", "already exists", "HTTPError 409", "[409]")

_NOT_SAVED = (
    "Your new password was not saved. This secret was already there, and it keeps its old value. "
    "Ask me to add a new version to change it."
)
_DOCS_CREATE = (
    "https://cloud.google.com/sdk/gcloud/reference/secrets/create",
    "https://cloud.google.com/secret-manager/docs/creating-and-accessing-secrets",
)
_DOCS_ADD = (
    "https://cloud.google.com/sdk/gcloud/reference/secrets/versions/add",
    "https://cloud.google.com/secret-manager/docs/add-secret-version",
)
_DOCS_ACCESS = (
    "https://cloud.google.com/sdk/gcloud/reference/secrets/versions/access",
    "https://cloud.google.com/secret-manager/docs/access-secret-version",
)
_DOCS_DELETE = (
    "https://cloud.google.com/sdk/gcloud/reference/secrets/delete",
    "https://cloud.google.com/secret-manager/docs/delete-secrets",
)
_DOCS_DESCRIBE = ("https://cloud.google.com/sdk/gcloud/reference/secrets/describe",)


class CreateSecret(BaseModel):
    secret_id: str
    value: SecretStr


class AddVersion(BaseModel):
    secret_id: str
    value: SecretStr


class AccessSecret(BaseModel):
    secret_id: str
    version: str = "latest"


class DeleteSecret(BaseModel):
    secret_id: str


def _project_flag(ctx: RunContext) -> str:
    return f"--project={ctx.project}"


def _contains_marker(text: str, markers: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(marker.lower() in lowered for marker in markers)


def _is_not_found(result: runner.RunResult) -> bool:
    return _contains_marker(f"{result.stderr}\n{result.stdout}", _NOT_FOUND_MARKERS)


def _is_already_exists(result: runner.RunResult) -> bool:
    return _contains_marker(f"{result.stderr}\n{result.stdout}", _ALREADY_EXISTS_MARKERS)


def _redact_text(text: str, secret: str | None) -> str:
    cleaned = (text or "").strip()
    if secret:
        cleaned = cleaned.replace(secret, "***")
    return cleaned[:500]


def _fail(action_name: str, resource: str, message: str, secret: str | None = None) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, _redact_text(message, secret))


def _check_project(ctx: RunContext) -> str | None:
    try:
        validate.check("project", ctx.project)
    except validate.ValidationError as exc:
        return str(exc)
    return None


def _check_secret_id(secret_id: str) -> str | None:
    try:
        validate.check("secret", secret_id)
    except validate.ValidationError as exc:
        return str(exc)
    # Frozen validate.py allows a leading hyphen. Reject that here so a name
    # cannot be parsed as a gcloud flag.
    if not secret_id[0].isalnum():
        return f"invalid secret name: {secret_id!r}"
    return None


def _check_version(version: str) -> str | None:
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        return f"invalid secret version: {version!r}"
    return None


def _secret_bytes(value: SecretStr) -> tuple[bytes | None, str | None]:
    raw = value.get_secret_value()
    if not isinstance(raw, str) or raw == "":
        return None, "secret value must be a non-empty string"
    if "\x00" in raw:
        return None, "secret value must not contain a NUL byte"
    data = raw.encode("utf-8")
    if len(data) > _MAX_SECRET_BYTES:
        return None, f"secret value exceeds Secret Manager's {_MAX_SECRET_BYTES} byte limit"
    return data, None


def _describe(secret_id: str, ctx: RunContext) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "secrets",
            "describe",
            secret_id,
            _project_flag(ctx),
            "--quiet",
            "--format=json",
        ]
    )


def _fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _decode_access_payload(stdout: str) -> tuple[bytes | None, str | None]:
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        return None, "access response was not valid JSON"
    if not isinstance(payload, dict):
        return None, "access response was not a JSON object"
    blob: Any = payload.get("payload")
    encoded = None
    if isinstance(blob, dict):
        encoded = blob.get("data")
    if encoded is None:
        encoded = payload.get("payload.data")
    if not isinstance(encoded, str) or encoded == "":
        return None, "access response did not include payload data"
    padded = encoded.replace("-", "+").replace("_", "/")
    pad = (-len(padded)) % 4
    if pad:
        padded += "=" * pad
    try:
        return base64.b64decode(padded, validate=True), None
    except (ValueError, TypeError):
        return None, "access payload data was not valid base64"


def _version_name_from_stdout(stdout: str) -> str:
    try:
        payload = json.loads(stdout) if stdout.strip() else {}
    except json.JSONDecodeError:
        return ""
    if isinstance(payload, dict):
        name = payload.get("name")
        if isinstance(name, str):
            return name
    return ""


@action(
    "secret_manager.create_secret",
    params=CreateSecret,
    summary="Create a Secret Manager secret and store the first version from stdin",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_API,
    creates=True,
    docs=_DOCS_CREATE + _DOCS_DESCRIBE,
)
def create_secret(p: CreateSecret, ctx: RunContext) -> ActionResult:
    action_name = "secret_manager.create_secret"
    secret_text = p.value.get_secret_value()
    err = _check_project(ctx) or _check_secret_id(p.secret_id)
    if err:
        return _fail(action_name, p.secret_id, err, secret_text)
    data, err = _secret_bytes(p.value)
    if err:
        return _fail(action_name, p.secret_id, err, secret_text)

    described = _describe(p.secret_id, ctx)
    if described.ok:
        return ActionResult(
            action_name,
            Status.EXISTS_OWNED,
            p.secret_id,
            _NOT_SAVED,
        )
    if not _is_not_found(described):
        return _fail(action_name, p.secret_id, described.stderr or described.stdout, secret_text)

    created = runner.run_gcloud(
        [
            "secrets",
            "create",
            p.secret_id,
            "--data-file=-",
            "--replication-policy=automatic",
            _project_flag(ctx),
            "--quiet",
        ],
        stdin=data.decode("utf-8"),
    )
    if created.ok:
        return ActionResult(action_name, Status.CREATED, p.secret_id)
    if _is_already_exists(created):
        return ActionResult(
            action_name,
            Status.EXISTS_OWNED,
            p.secret_id,
            _NOT_SAVED,
        )
    return _fail(action_name, p.secret_id, created.stderr or created.stdout, secret_text)


@action(
    "secret_manager.add_version",
    params=AddVersion,
    summary="Add a new Secret Manager version from stdin",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_API,
    creates=True,
    docs=_DOCS_ADD,
)
def add_version(p: AddVersion, ctx: RunContext) -> ActionResult:
    action_name = "secret_manager.add_version"
    secret_text = p.value.get_secret_value()
    err = _check_project(ctx) or _check_secret_id(p.secret_id)
    if err:
        return _fail(action_name, p.secret_id, err, secret_text)
    data, err = _secret_bytes(p.value)
    if err:
        return _fail(action_name, p.secret_id, err, secret_text)

    added = runner.run_gcloud(
        [
            "secrets",
            "versions",
            "add",
            p.secret_id,
            "--data-file=-",
            _project_flag(ctx),
            "--quiet",
            "--format=json",
        ],
        stdin=data.decode("utf-8"),
    )
    if added.ok:
        details = {}
        version_name = _version_name_from_stdout(added.stdout)
        if version_name:
            details["version"] = version_name
        return ActionResult(action_name, Status.UPDATED, p.secret_id, details=details)
    if _is_not_found(added):
        return _fail(
            action_name,
            p.secret_id,
            f"secret {p.secret_id!r} does not exist; create it before adding a version",
            secret_text,
        )
    return _fail(action_name, p.secret_id, added.stderr or added.stdout, secret_text)


@action(
    "secret_manager.access_secret",
    params=AccessSecret,
    summary="Access a secret version and return only length and SHA-256 fingerprint",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_API,
    creates=False,
    docs=_DOCS_ACCESS,
)
def access_secret(p: AccessSecret, ctx: RunContext) -> ActionResult:
    action_name = "secret_manager.access_secret"
    err = _check_project(ctx) or _check_secret_id(p.secret_id) or _check_version(p.version)
    if err:
        return _fail(action_name, p.secret_id, err)

    accessed = runner.run_gcloud(
        [
            "secrets",
            "versions",
            "access",
            p.version,
            f"--secret={p.secret_id}",
            _project_flag(ctx),
            "--quiet",
            "--format=json",
        ]
    )
    if not accessed.ok:
        return _fail(action_name, p.secret_id, accessed.stderr or "failed to access secret")

    data, err = _decode_access_payload(accessed.stdout)
    if err or data is None:
        return _fail(action_name, p.secret_id, err or "failed to decode secret payload")

    return ActionResult(
        action_name,
        Status.OK,
        p.secret_id,
        details={
            "length": len(data),
            "fingerprint": _fingerprint(data),
            "version": p.version,
        },
    )


@action(
    "secret_manager.delete_secret",
    params=DeleteSecret,
    summary="Delete a Secret Manager secret and all of its versions",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_API,
    creates=False,
    destructive=True,
    docs=_DOCS_DELETE + _DOCS_DESCRIBE,
)
def delete_secret(p: DeleteSecret, ctx: RunContext) -> ActionResult:
    action_name = "secret_manager.delete_secret"
    err = _check_project(ctx) or _check_secret_id(p.secret_id)
    if err:
        return _fail(action_name, p.secret_id, err)

    described = _describe(p.secret_id, ctx)
    if not described.ok:
        if _is_not_found(described):
            return ActionResult(
                action_name,
                Status.OK,
                p.secret_id,
                "secret already absent",
            )
        return _fail(action_name, p.secret_id, described.stderr or described.stdout)

    deleted = runner.run_gcloud(
        [
            "secrets",
            "delete",
            p.secret_id,
            _project_flag(ctx),
            "--quiet",
        ]
    )
    if deleted.ok:
        return ActionResult(action_name, Status.DELETED, p.secret_id)
    if _is_not_found(deleted):
        return ActionResult(action_name, Status.OK, p.secret_id, "secret already absent")
    return _fail(action_name, p.secret_id, deleted.stderr or deleted.stdout)
