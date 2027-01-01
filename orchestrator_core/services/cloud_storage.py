"""Cloud Storage plugin. Actions register with the frozen orchestrator_core registry."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
from typing import Any

from pydantic import BaseModel, Field

from orchestrator_core import google_errors, runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import compare, different, parsed
from orchestrator_core.validate import ValidationError

_APIS = ("storage.googleapis.com",)
_OBJECT_NAME_MAX_BYTES = 1024
_BUCKET_MAX_LEN = 63
_CONFLICT_MARKERS = ("HTTPError 409", " 409:", "Error 409", "Conflict")


class CreateBucket(BaseModel):
    bucket: str
    location: str | None = None


class UploadBlob(BaseModel):
    bucket: str
    source: str
    destination: str | None = None


class SetLifecycleRule(BaseModel):
    bucket: str
    expire_after_days: int | None = Field(default=None, ge=1)
    num_newer_versions: int | None = Field(default=None, ge=1)


class SetPublicRead(BaseModel):
    bucket: str


class DeleteBucket(BaseModel):
    bucket: str


class DeleteFile(BaseModel):
    bucket: str
    file: str


def _fail(action_name: str, resource: str, message: str, **details: Any) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, message[:500], details)


def _stderr(result: runner.RunResult) -> str:
    return (result.stderr or result.stdout or "").strip()


def _has_marker(text: str, markers: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(m.lower() in lowered for m in markers)


def _is_conflict(result: runner.RunResult) -> bool:
    return (not result.ok) and _has_marker(_stderr(result), _CONFLICT_MARKERS)


def _is_not_found(result: runner.RunResult) -> bool:
    return google_errors.not_found(result)


def _check_project(ctx: RunContext) -> str:
    return validate.check("project", ctx.project)


def _check_bucket(name: str) -> str:
    checked = validate.check("bucket", name)
    if "google" in checked.lower() or "g00gle" in checked.lower():
        raise ValidationError(f"invalid bucket name: {name!r}")
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", checked):
        raise ValidationError(f"invalid bucket name: {name!r}")
    return checked


def _check_location(location: str) -> str:
    return validate.check("location", location.lower())


def _check_object_name(name: str) -> str:
    if not isinstance(name, str) or not name:
        raise ValidationError(f"invalid object name: {name!r}")
    if name.startswith("-"):
        raise ValidationError(f"invalid object name: {name!r}")
    if name in (".", ".."):
        raise ValidationError(f"invalid object name: {name!r}")
    if name.startswith(".well-known/acme-challenge/"):
        raise ValidationError(f"invalid object name: {name!r}")
    if any(ch in name for ch in ("\x00", "\n", "\r")):
        raise ValidationError(f"invalid object name: {name!r}")
    encoded = name.encode("utf-8")
    if len(encoded) < 1 or len(encoded) > _OBJECT_NAME_MAX_BYTES:
        raise ValidationError(f"invalid object name: {name!r}")
    parts = name.split("/")
    if any(part in (".", "..") for part in parts):
        raise ValidationError(f"invalid object name: {name!r}")
    return name


def _check_source_path(path: str) -> str:
    if not isinstance(path, str) or not path:
        raise ValidationError(f"invalid source path: {path!r}")
    if path.startswith("-"):
        raise ValidationError(f"invalid source path: {path!r}")
    if any(ch in path for ch in ("\x00", "\n", "\r")):
        raise ValidationError(f"invalid source path: {path!r}")
    if not os.path.isfile(path):
        raise ValidationError(f"source file not found: {path!r}")
    return path


def _md5(path: str) -> str:
    """The checksum Cloud Storage keeps for a file. https://cloud.google.com/storage/docs/data-validation"""
    digest = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return base64.b64encode(digest.digest()).decode()


def _write(args: list[str], ctx: RunContext, stdin: str | None = None) -> runner.RunResult:
    return runner.run_gcloud([*args, f"--project={ctx.project}", "--quiet"], stdin=stdin)


def _read(args: list[str], ctx: RunContext) -> runner.RunResult:
    return runner.run_gcloud(
        [*args, f"--project={ctx.project}", "--quiet", "--format=json"]
    )


def _parse_json(stdout: str) -> Any:
    text = (stdout or "").strip()
    if not text:
        return None
    return json.loads(text)


def _bucket_names_from_list(stdout: str) -> set[str] | None:
    try:
        data = _parse_json(stdout)
    except json.JSONDecodeError:
        return None
    if data is None:
        return set()
    if isinstance(data, dict):
        data = data.get("items") or data.get("buckets") or [data]
    if not isinstance(data, list):
        return None
    names: set[str] = set()
    for item in data:
        if isinstance(item, str):
            names.add(item.removeprefix("gs://").rstrip("/").split("/")[-1])
        elif isinstance(item, dict):
            raw = item.get("name") or item.get("id") or item.get("storage_url") or ""
            names.add(str(raw).removeprefix("gs://").rstrip("/").split("/")[-1])
    return names


def _bucket_row(stdout: str, bucket: str) -> dict[str, Any]:
    rows = _parse_json(stdout)
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and str(row.get("name") or "").removeprefix("gs://").rstrip("/") == bucket:
            return row
    return {}


def _list_owned_bucket(bucket: str, ctx: RunContext) -> tuple[bool | None, runner.RunResult]:
    listed = _read(
        ["storage", "buckets", "list", f"--filter=name={bucket}"],
        ctx,
    )
    if not listed.ok:
        return None, listed
    names = _bucket_names_from_list(listed.stdout)
    if names is None:
        return None, listed
    return bucket in names, listed


def is_in_project(bucket: str, ctx: RunContext) -> bool:
    """True when Google lists it in this project."""
    return _list_owned_bucket(_check_bucket(bucket), ctx)[0] is True


def _suggest_bucket_name(bucket: str, ctx: RunContext) -> str:
    suffix = secrets.token_hex(2)
    prefix = (ctx.name_prefix or "").strip().lower().strip("-")
    base = f"{prefix}-{bucket}" if prefix else bucket
    budget = _BUCKET_MAX_LEN - 1 - len(suffix)
    base = base[:budget].rstrip("-._")
    if not base or not base[0].isalnum():
        base = f"b{base}"[:budget]
    suggestion = f"{base}-{suffix}"
    try:
        return _check_bucket(suggestion)
    except ValidationError:
        return f"bucket-{suffix}"


def _lifecycle_payload(p: SetLifecycleRule) -> dict[str, Any]:
    rules: list[dict[str, Any]] = []
    if p.expire_after_days is not None:
        rules.append(
            {
                "action": {"type": "Delete"},
                "condition": {"age": p.expire_after_days},
            }
        )
    if p.num_newer_versions is not None:
        rules.append(
            {
                "action": {"type": "Delete"},
                "condition": {"numNewerVersions": p.num_newer_versions, "isLive": False},
            }
        )
    return {"rule": rules}


def _rule_kind(rule: Any) -> str:
    """"age" or "versions" for a rule this action writes, "other" for any rule someone else made."""
    if not isinstance(rule, dict) or (rule.get("action") or {}).get("type") != "Delete":
        return "other"
    return {("age",): "age", ("isLive", "numNewerVersions"): "versions"}.get(tuple(sorted(rule.get("condition") or {})), "other")


def _lifecycle_rules(describe_json: Any) -> list[Any]:
    if not isinstance(describe_json, dict):
        return []
    current = (
        describe_json.get("lifecycle_config")
        or describe_json.get("lifecycle")
        or describe_json.get("lifecycleConfig")
    )
    if not isinstance(current, dict):
        return []
    return current.get("rule") or current.get("rules") or []


def _public_access_prevention(describe_json: Any) -> str:
    if not isinstance(describe_json, dict):
        return ""
    value = (
        describe_json.get("public_access_prevention")
        or describe_json.get("publicAccessPrevention")
        or ""
    )
    if not value:
        iam = describe_json.get("iamConfiguration") or describe_json.get("iam_configuration") or {}
        if isinstance(iam, dict):
            value = iam.get("publicAccessPrevention") or iam.get("public_access_prevention") or ""
    return str(value).lower()


def _iam_has_public_read(policy_json: Any) -> bool:
    if not isinstance(policy_json, dict):
        return False
    for binding in policy_json.get("bindings") or []:
        if not isinstance(binding, dict):
            continue
        if binding.get("role") != "roles/storage.objectViewer":
            continue
        members = binding.get("members") or []
        if "allUsers" in members:
            return True
    return False


@action(
    "storage.create_bucket",
    params=CreateBucket,
    summary="Create a Cloud Storage bucket with uniform access and public-access prevention",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/storage/buckets/create",
        "https://cloud.google.com/storage/docs/naming-buckets",
        "https://cloud.google.com/storage/docs/uniform-bucket-level-access",
        "https://cloud.google.com/storage/docs/public-access-prevention",
    ),
)
def create_bucket(p: CreateBucket, ctx: RunContext) -> ActionResult:
    action_name = "storage.create_bucket"
    _check_project(ctx)
    bucket = _check_bucket(p.bucket)
    location = _check_location(p.location or ctx.region)
    created = _write(
        [
            "storage",
            "buckets",
            "create",
            f"gs://{bucket}",
            f"--location={location}",
            "--uniform-bucket-level-access",
            "--public-access-prevention",
        ],
        ctx,
    )
    if created.ok:
        return ActionResult(action_name, Status.CREATED, bucket)
    if not _is_conflict(created):
        return _fail(action_name, bucket, _stderr(created) or "bucket create failed")

    owned, listed = _list_owned_bucket(bucket, ctx)
    if owned is None:
        return _fail(
            action_name,
            bucket,
            _stderr(listed) or "could not list buckets to verify ownership after HTTP 409",
        )
    if owned:
        info = _bucket_row(listed.stdout, bucket)
        blocked = info.get("public_access_prevention")
        note = " Public access is not blocked on it." if blocked and blocked != "enforced" else ""
        place = str(info.get("location") or "").lower() or None
        return compare(action_name, bucket, [("its location", place, location)], "The bucket already exists." + note)
    suggestion = _suggest_bucket_name(bucket, ctx)
    return _fail(
        action_name,
        bucket,
        "FAILED: name owned by another project",
        suggested_name=suggestion,
    )


@action(
    "storage.upload_blob",
    params=UploadBlob,
    summary="Upload a local file to a Cloud Storage bucket",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/storage/cp",
        "https://cloud.google.com/sdk/gcloud/reference/storage/objects/describe",
        "https://cloud.google.com/storage/docs/naming-objects",
    ),
)
def upload_blob(p: UploadBlob, ctx: RunContext) -> ActionResult:
    action_name = "storage.upload_blob"
    _check_project(ctx)
    bucket = _check_bucket(p.bucket)
    source = _check_source_path(p.source)
    destination = _check_object_name(p.destination or os.path.basename(source))
    object_url = f"gs://{bucket}/{destination}"
    described = _read(["storage", "objects", "describe", object_url], ctx)
    if described.ok:
        info = parsed(described.stdout)
        there = info.get("md5_hash") or info.get("md5Hash")
        if there and there != _md5(source):
            return different(action_name, object_url, "the file in the bucket is not the same as yours",
                             "Upload it under another name, or delete the old one first.")
        note = "It is the same file." if there else "I could not check if it is the same as yours."
        return ActionResult(action_name, Status.EXISTS_OWNED, object_url, f"A file with this name already exists. {note} Upload skipped.")
    if not _is_not_found(described):
        return _fail(action_name, object_url, _stderr(described) or "object describe failed")
    uploaded = _write(["storage", "cp", source, object_url], ctx)
    if uploaded.ok:
        return ActionResult(action_name, Status.CREATED, object_url)
    return _fail(action_name, object_url, _stderr(uploaded) or "upload failed")


@action(
    "storage.set_lifecycle_rule",
    params=SetLifecycleRule,
    summary="Set lifecycle rules that delete aged objects or extra noncurrent versions",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/storage/buckets/update",
        "https://cloud.google.com/sdk/gcloud/reference/storage/buckets/describe",
        "https://cloud.google.com/storage/docs/lifecycle",
    ),
)
def set_lifecycle_rule(p: SetLifecycleRule, ctx: RunContext) -> ActionResult:
    action_name = "storage.set_lifecycle_rule"
    _check_project(ctx)
    bucket = _check_bucket(p.bucket)
    if p.expire_after_days is None and p.num_newer_versions is None:
        return _fail(
            action_name,
            bucket,
            "set expire_after_days and/or num_newer_versions; refusing to apply an empty lifecycle",
        )
    desired = _lifecycle_payload(p)
    before: list[Any] = []
    described = _read(["storage", "buckets", "describe", f"gs://{bucket}"], ctx)
    if described.ok:
        try:
            current = _parse_json(described.stdout)
        except json.JSONDecodeError:
            return _fail(action_name, bucket, "I could not read the rules this bucket already has. Nothing was changed.")
        before = _lifecycle_rules(current)
        if before == desired["rule"]:
            return ActionResult(
                action_name,
                Status.EXISTS_OWNED,
                bucket,
                "lifecycle rules already match",
            )
        # The update replaces the whole list, so it must not drop a rule the plan does not mention.
        planned = {_rule_kind(rule) for rule in desired["rule"]}
        if extra := [rule for rule in before if _rule_kind(rule) not in planned]:
            return different(action_name, bucket, f"it has other rules that this would remove: {json.dumps(extra)[:250]}",
                             "Remove them on the bucket's Lifecycle page and ask again, or use another bucket.")
    elif not described.ok and _is_not_found(described):
        return _fail(action_name, bucket, _stderr(described) or "bucket not found")
    elif not described.ok:
        return _fail(action_name, bucket, _stderr(described) or "bucket describe failed")

    fd, path = tempfile.mkstemp(prefix="gcs-lifecycle-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(desired, handle)
        updated = _write(
            [
                "storage",
                "buckets",
                "update",
                f"gs://{bucket}",
                f"--lifecycle-file={path}",
            ],
            ctx,
        )
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if updated.ok:
        was = f"Replaced the old rule: {json.dumps(before)}"[:500] if before else ""
        return ActionResult(action_name, Status.UPDATED, bucket, was)
    return _fail(action_name, bucket, _stderr(updated) or "lifecycle update failed")


@action(
    "storage.set_public_read",
    params=SetPublicRead,
    summary="Make bucket objects publicly readable (requires approval)",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    destructive=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/storage/buckets/update",
        "https://cloud.google.com/sdk/gcloud/reference/storage/buckets/add-iam-policy-binding",
        "https://cloud.google.com/sdk/gcloud/reference/storage/buckets/get-iam-policy",
        "https://cloud.google.com/storage/docs/access-control/making-data-public",
        "https://cloud.google.com/storage/docs/public-access-prevention",
    ),
)
def set_public_read(p: SetPublicRead, ctx: RunContext) -> ActionResult:
    action_name = "storage.set_public_read"
    _check_project(ctx)
    bucket = _check_bucket(p.bucket)
    described = _read(["storage", "buckets", "describe", f"gs://{bucket}"], ctx)
    if not described.ok:
        return _fail(action_name, bucket, _stderr(described) or "bucket describe failed")
    try:
        meta = _parse_json(described.stdout) or {}
    except json.JSONDecodeError:
        meta = {}
    policy = _read(["storage", "buckets", "get-iam-policy", f"gs://{bucket}"], ctx)
    if not policy.ok:
        return _fail(action_name, bucket, _stderr(policy) or "could not read bucket IAM policy")
    try:
        policy_json = _parse_json(policy.stdout) or {}
    except json.JSONDecodeError:
        policy_json = {}
    pap = _public_access_prevention(meta)
    if pap != "enforced" and _iam_has_public_read(policy_json):
        return ActionResult(
            action_name,
            Status.EXISTS_OWNED,
            bucket,
            "bucket objects are already publicly readable",
        )

    if pap == "enforced":
        opened = _write(
            [
                "storage",
                "buckets",
                "update",
                f"gs://{bucket}",
                "--no-public-access-prevention",
            ],
            ctx,
        )
        if not opened.ok:
            return _fail(
                action_name,
                bucket,
                _stderr(opened) or "could not disable public access prevention",
            )

    bound = _write(
        [
            "storage",
            "buckets",
            "add-iam-policy-binding",
            f"gs://{bucket}",
            "--member=allUsers",
            "--role=roles/storage.objectViewer",
        ],
        ctx,
    )
    if bound.ok:
        return ActionResult(action_name, Status.UPDATED, bucket)
    return _fail(action_name, bucket, _stderr(bound) or "could not grant public read")


@action(
    "storage.delete_bucket",
    params=DeleteBucket,
    summary="Delete an empty Cloud Storage bucket (requires approval)",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    destructive=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/storage/buckets/delete",
        "https://cloud.google.com/storage/docs/deleting-buckets",
    ),
)
def delete_bucket(p: DeleteBucket, ctx: RunContext) -> ActionResult:
    action_name = "storage.delete_bucket"
    _check_project(ctx)
    bucket = _check_bucket(p.bucket)
    deleted = _write(["storage", "buckets", "delete", f"gs://{bucket}"], ctx)
    if deleted.ok:
        return ActionResult(action_name, Status.DELETED, bucket)
    if _is_not_found(deleted):
        return ActionResult(
            action_name,
            Status.DELETED,
            bucket,
            "bucket already absent",
        )
    return _fail(action_name, bucket, _stderr(deleted) or "bucket delete failed")


@action(
    "storage.delete_file",
    params=DeleteFile,
    summary="Delete one file from a Cloud Storage bucket (requires approval)",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    destructive=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/storage/rm",
        "https://cloud.google.com/storage/docs/wildcards",
    ),
)
def delete_file(p: DeleteFile, ctx: RunContext) -> ActionResult:
    action_name = "storage.delete_file"
    _check_project(ctx)
    bucket, name = _check_bucket(p.bucket), _check_object_name(p.file)
    if any(ch in name for ch in "*?[]") or name.endswith("/"):
        raise ValidationError(f"this name could mean more than one file: {name!r}")
    url = f"gs://{bucket}/{name}"
    deleted = _write(["storage", "rm", url], ctx)
    if deleted.ok:
        return ActionResult(action_name, Status.DELETED, url)
    if _is_not_found(deleted):
        return ActionResult(action_name, Status.DELETED, url, "file already absent")
    return _fail(action_name, url, _stderr(deleted) or "file delete failed")
