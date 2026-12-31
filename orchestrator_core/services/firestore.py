"""Firestore plugin. Databases, seed documents, TTL, GCS export, and delete."""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status, redact
from orchestrator_core.services._existing import compare
from orchestrator_core.validate import ValidationError

# Official client is used only for seed_docs: gcloud has no document-write command.
# Tests replace this factory so nothing talks to Google Cloud.
_client_factory: Optional[Callable[[str, str], Any]] = None

_UUID_LIKE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_ID_SEGMENT = re.compile(r"__.*__")
_EXPORT_PREFIX = re.compile(r"[A-Za-z0-9._/-]{1,900}")
_DURATION = re.compile(r"[1-9][0-9]{0,8}[smhd]")
_TTL_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,1499}")
_MAX_DOCS = 100
_MAX_DOC_BYTES = 1_048_576


class CreateDb(BaseModel):
    database: str = "(default)"
    location: str = ""
    type: str = "firestore-native"


class SeedDoc(BaseModel):
    id: str
    data: dict[str, Any] = Field(default_factory=dict)


class SeedDocs(BaseModel):
    database: str = "(default)"
    collection: str
    documents: list[SeedDoc]


class SetTtl(BaseModel):
    database: str = "(default)"
    collection: str
    field: str
    expiration_offset: str = ""


class ExportGcs(BaseModel):
    database: str = "(default)"
    bucket: str
    prefix: str = ""
    collection_ids: list[str] = Field(default_factory=list)


class DeleteDb(BaseModel):
    database: str


def set_client_factory(factory: Optional[Callable[[str, str], Any]]) -> None:
    """Tests swap in a fake Firestore client. None restores the official client."""
    global _client_factory
    _client_factory = factory


def _fail(action_name: str, resource: str, message: str, details: Optional[dict] = None) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, message[:500], details or {})


def _err_text(result: runner.RunResult) -> str:
    return (result.stderr or result.stdout or "").strip()


def _is_not_found(text: str) -> bool:
    upper = text.upper()
    return "NOT_FOUND" in upper or "NOT FOUND" in upper or "DOES NOT EXIST" in upper or "404" in text


def _is_already_exists(text: str) -> bool:
    upper = text.upper()
    return "ALREADY_EXISTS" in upper or "ALREADY EXISTS" in upper


def _check_project(project: str) -> str:
    return validate.check("project", project)


def _check_database(database: str) -> str:
    validate.check("firestore_db", database)
    if database != "(default)" and _UUID_LIKE.fullmatch(database):
        raise ValidationError(f"invalid firestore_db name: {database!r}")
    return database


def _check_segment(kind: str, value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValidationError(f"invalid {kind} name: {value!r}")
    if "/" in value or value in (".", "..") or _ID_SEGMENT.fullmatch(value):
        raise ValidationError(f"invalid {kind} name: {value!r}")
    if len(value.encode("utf-8")) > 1500:
        raise ValidationError(f"invalid {kind} name: {value!r}")
    if any(ord(ch) < 32 or ch == "\x7f" for ch in value):
        raise ValidationError(f"invalid {kind} name: {value!r}")
    if value.startswith("-"):
        raise ValidationError(f"invalid {kind} name: {value!r}")
    return value


def _check_ttl_field(field: str) -> str:
    if not isinstance(field, str) or not _TTL_FIELD.fullmatch(field) or _ID_SEGMENT.fullmatch(field):
        raise ValidationError(f"invalid ttl field name: {field!r}")
    return field


def _check_export_prefix(prefix: str) -> str:
    if prefix == "":
        return prefix
    if not _EXPORT_PREFIX.fullmatch(prefix) or ".." in prefix or prefix.startswith("/") or prefix.startswith("-"):
        raise ValidationError(f"invalid export prefix: {prefix!r}")
    return prefix


def _location_for(p_location: str, ctx: RunContext) -> str:
    location = p_location or ctx.region
    return validate.check("location", location)


def _describe_args(database: str, project: str) -> list[str]:
    return [
        "firestore",
        "databases",
        "describe",
        f"--database={database}",
        f"--project={project}",
        "--format=json",
        "--quiet",
    ]


def _parse_json(text: str) -> Any:
    if not text or not text.strip():
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _db_location(payload: Any) -> str:
    if isinstance(payload, dict):
        return str(payload.get("locationId") or payload.get("location") or "")
    return ""


def _ttl_field_names(payload: Any, collection: str) -> set[str]:
    names: set[str] = set()
    rows = payload if isinstance(payload, list) else []
    needle = f"/collectionGroups/{collection}/fields/"
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "")
        if needle in name:
            names.add(name.rsplit("/", 1)[-1])
        elif name and "/" not in name:
            names.add(name)
        field = row.get("field")
        if isinstance(field, str) and field:
            names.add(field.rsplit("/", 1)[-1])
    return names


def _ttl_wait(payload: Any, field: str) -> str:
    for row in payload if isinstance(payload, list) else []:
        if isinstance(row, dict) and str(row.get("name") or "").rsplit("/", 1)[-1] == field:
            return str((row.get("ttlConfig") or {}).get("expirationOffset") or "no wait")
    return "no wait"


def _seconds(wait: str) -> int:
    return int(wait[:-1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[wait[-1]] if _DURATION.fullmatch(wait) else 0


def _other_ttl_fields(payload: Any, collection: str, field: str) -> set[str]:
    return {name for name in _ttl_field_names(payload, collection) if name != field}


def _official_client(project: str, database: str) -> Any:
    try:
        from google.cloud import firestore
    except ImportError as exc:
        raise RuntimeError(
            "google-cloud-firestore is not installed; install requirements.txt"
        ) from exc
    return firestore.Client(project=project, database=database)


def _get_client(project: str, database: str) -> Any:
    factory = _client_factory or _official_client
    return factory(project, database)


def _materialize(value: Any) -> Any:
    if hasattr(value, "get_secret_value"):
        return value.get_secret_value()
    if isinstance(value, dict):
        return {k: _materialize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_materialize(v) for v in value]
    return value


def _public_ids(doc_ids: list[str]) -> list[str]:
    return list(doc_ids)


def _secret_strings(obj: Any) -> tuple[str, ...]:
    found: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower() in {"value", "password", "secret", "secret_value", "api_key", "token", "root_password"}:
                raw = value.get_secret_value() if hasattr(value, "get_secret_value") else value
                if isinstance(raw, str) and raw:
                    found.append(raw)
            else:
                found.extend(_secret_strings(value))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_secret_strings(item))
    elif hasattr(obj, "get_secret_value"):
        raw = obj.get_secret_value()
        if isinstance(raw, str) and raw:
            found.append(raw)
    return tuple(found)


def _existing_db(action_name: str, database: str, location: str, kind: str, payload: Any) -> ActionResult:
    kinds = {"FIRESTORE_NATIVE": "firestore-native", "DATASTORE_MODE": "datastore-mode"}
    now = kinds.get(str((payload or {}).get("type") or "")) if isinstance(payload, dict) else None
    checks = [("its location", _db_location(payload) or None, location), ("its kind", now, kind)]
    return compare(action_name, database, checks, "The database already exists in this project.")


@action(
    "firestore.create_db",
    params=CreateDb,
    summary="Create a Firestore Native database; (default) and multi-region IDs such as nam5 are allowed",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("firestore.googleapis.com",),
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/firestore/databases/create",
        "https://cloud.google.com/firestore/docs/manage-databases",
        "https://cloud.google.com/firestore/docs/locations",
    ),
)
def create_db(p: CreateDb, ctx: RunContext) -> ActionResult:
    action_name = "firestore.create_db"
    try:
        project = _check_project(ctx.project)
        database = _check_database(p.database)
        location = _location_for(p.location, ctx)
        if p.type not in ("firestore-native", "datastore-mode"):
            raise ValidationError(f"invalid firestore type: {p.type!r}")
    except ValidationError as exc:
        return _fail(action_name, p.database, str(exc))

    described = runner.run_gcloud(_describe_args(database, project))
    if described.ok:
        return _existing_db(action_name, database, location, p.type, _parse_json(described.stdout))

    describe_err = _err_text(described)
    if not _is_not_found(describe_err):
        return _fail(action_name, database, describe_err or "could not describe Firestore database")

    created = runner.run_gcloud(
        [
            "firestore",
            "databases",
            "create",
            f"--database={database}",
            f"--location={location}",
            f"--type={p.type}",
            f"--project={project}",
            "--quiet",
        ]
    )
    if created.ok:
        return ActionResult(action_name, Status.CREATED, database, f"created in {location}")
    create_err = _err_text(created)
    if _is_already_exists(create_err):
        again = runner.run_gcloud(_describe_args(database, project))
        if again.ok:
            return _existing_db(action_name, database, location, p.type, _parse_json(again.stdout))
        return _fail(action_name, database, _err_text(again) or create_err)
    return _fail(action_name, database, create_err or "create failed")


@action(
    "firestore.seed_docs",
    params=SeedDocs,
    summary="Write documents with explicit IDs into a Firestore collection (idempotent set)",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("firestore.googleapis.com",),
    docs=(
        "https://cloud.google.com/python/docs/reference/firestore/latest/google.cloud.firestore_v1.client.Client",
        "https://cloud.google.com/firestore/docs/manage-data/add-data",
        "https://firebase.google.com/docs/firestore/quotas",
    ),
)
def seed_docs(p: SeedDocs, ctx: RunContext) -> ActionResult:
    action_name = "firestore.seed_docs"
    try:
        project = _check_project(ctx.project)
        database = _check_database(p.database)
        collection = _check_segment("collection", p.collection)
        if not p.documents:
            raise ValidationError("documents must contain at least one item")
        if len(p.documents) > _MAX_DOCS:
            raise ValidationError(f"documents cannot exceed {_MAX_DOCS} items")
        seen: set[str] = set()
        prepared: list[tuple[str, dict[str, Any]]] = []
        for doc in p.documents:
            doc_id = _check_segment("document", doc.id)
            if doc_id in seen:
                raise ValidationError(f"duplicate document id: {doc_id!r}")
            seen.add(doc_id)
            data = _materialize(doc.data)
            if not isinstance(data, dict):
                raise ValidationError("document data must be an object")
            blob = json.dumps(data, default=str)
            if len(blob.encode("utf-8")) > _MAX_DOC_BYTES:
                raise ValidationError(f"document {doc_id!r} exceeds 1 MiB")
            prepared.append((doc_id, data))
    except ValidationError as exc:
        return _fail(action_name, p.collection, str(exc))

    described = runner.run_gcloud(_describe_args(database, project))
    if not described.ok:
        err = _err_text(described)
        if _is_not_found(err):
            return _fail(action_name, database, f"Firestore database {database} does not exist in {project}")
        return _fail(action_name, database, err or "could not describe Firestore database")

    try:
        client = _get_client(project, database)
    except RuntimeError as exc:
        return ActionResult(action_name, Status.NOT_SUPPORTED, database, str(exc)[:500])

    created_ids: list[str] = []
    updated_ids: list[str] = []
    unchanged_ids: list[str] = []
    try:
        col = client.collection(collection)
        for doc_id, data in prepared:
            ref = col.document(doc_id)
            snap = ref.get()
            exists = bool(getattr(snap, "exists", False))
            current = snap.to_dict() if exists and hasattr(snap, "to_dict") else None
            if exists and current == data:
                unchanged_ids.append(doc_id)
                continue
            ref.set(data)
            if exists:
                updated_ids.append(doc_id)
            else:
                created_ids.append(doc_id)
    except Exception as exc:  # noqa: BLE001 — handler must not crash the worker
        secrets = tuple(s for _, data in prepared for s in _secret_strings(data))
        safe = redact(str(exc), secrets)
        return _fail(action_name, collection, str(safe))

    details = {
        "database": database,
        "collection": collection,
        "created_ids": _public_ids(created_ids),
        "updated_ids": _public_ids(updated_ids),
        "unchanged_ids": _public_ids(unchanged_ids),
    }
    resource = f"{database}/{collection}"
    if created_ids:
        replaced = f"; replaced what was in: {', '.join(updated_ids)}"[:400] if updated_ids else ""
        return ActionResult(action_name, Status.CREATED, resource, f"documents written{replaced}", details)
    if updated_ids:
        return ActionResult(action_name, Status.UPDATED, resource, f"replaced what was in: {', '.join(updated_ids)}"[:500], details)
    return ActionResult(action_name, Status.EXISTS_OWNED, resource, "documents already present", details)


@action(
    "firestore.set_ttl",
    params=SetTtl,
    summary="Enable a TTL policy on one collection-group field",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("firestore.googleapis.com",),
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/firestore/fields/ttls/update",
        "https://cloud.google.com/firestore/docs/ttl",
    ),
)
def set_ttl(p: SetTtl, ctx: RunContext) -> ActionResult:
    action_name = "firestore.set_ttl"
    try:
        project = _check_project(ctx.project)
        database = _check_database(p.database)
        collection = _check_segment("collection", p.collection)
        field = _check_ttl_field(p.field)
        if p.expiration_offset and not _DURATION.fullmatch(p.expiration_offset):
            raise ValidationError(f"invalid expiration_offset: {p.expiration_offset!r}")
    except ValidationError as exc:
        return _fail(action_name, p.field, str(exc))

    described = runner.run_gcloud(_describe_args(database, project))
    if not described.ok:
        err = _err_text(described)
        if _is_not_found(err):
            return _fail(action_name, database, f"Firestore database {database} does not exist in {project}")
        return _fail(action_name, database, err or "could not describe Firestore database")

    listed = runner.run_gcloud(
        [
            "firestore",
            "fields",
            "ttls",
            "list",
            f"--collection-group={collection}",
            f"--database={database}",
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )
    if not listed.ok:
        return _fail(action_name, field, _err_text(listed) or "could not list TTL policies")

    payload = _parse_json(listed.stdout) or []
    if field in _ttl_field_names(payload, collection):
        # Without a wait in the answer, Google deletes a record as soon as the time in the field has passed.
        now = _ttl_wait(payload, field)
        wanted = p.expiration_offset or "no wait"
        checks = [("the wait before it deletes", wanted if _seconds(now) == _seconds(wanted) else now, wanted)]
        return compare(
            action_name, f"{database}/{collection}/{field}", checks, "TTL policy already enabled on this field.",
            "Turn it off on the database's Time-to-live page first, or ask for no wait.",
        )
    others = _other_ttl_fields(payload, collection, field)
    if others:
        other = sorted(others)[0]
        return _fail(
            action_name,
            field,
            f"collection {collection} already has TTL on field {other}; only one TTL field is allowed",
        )

    update_args = [
        "firestore",
        "fields",
        "ttls",
        "update",
        field,
        f"--collection-group={collection}",
        f"--database={database}",
        "--enable-ttl",
        f"--project={project}",
        "--quiet",
    ]
    if p.expiration_offset:
        update_args.insert(-2, f"--expiration-offset={p.expiration_offset}")
    # TTL enablement can take 10+ minutes (official TTL docs).
    updated = runner.run_gcloud(update_args, timeout=900)
    resource = f"{database}/{collection}/{field}"
    if updated.ok:
        return ActionResult(action_name, Status.UPDATED, resource, "TTL policy enabled")
    err = _err_text(updated)
    if _is_already_exists(err):
        return ActionResult(action_name, Status.EXISTS_OWNED, resource, "TTL policy already enabled")
    return _fail(action_name, resource, err or "TTL update failed")


@action(
    "firestore.export_gcs",
    params=ExportGcs,
    summary="Export Firestore documents to a Cloud Storage bucket",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("firestore.googleapis.com", "storage.googleapis.com"),
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/firestore/export",
        "https://cloud.google.com/firestore/docs/manage-data/export-import",
    ),
)
def export_gcs(p: ExportGcs, ctx: RunContext) -> ActionResult:
    action_name = "firestore.export_gcs"
    try:
        project = _check_project(ctx.project)
        database = _check_database(p.database)
        bucket = validate.check("bucket", p.bucket)
        prefix = _check_export_prefix(p.prefix)
        if len(p.collection_ids) > 100:
            raise ValidationError("collection_ids cannot exceed 100 items")
        collections = [_check_segment("collection", item) for item in p.collection_ids]
    except ValidationError as exc:
        return _fail(action_name, p.bucket, str(exc))

    described = runner.run_gcloud(_describe_args(database, project))
    if not described.ok:
        err = _err_text(described)
        if _is_not_found(err):
            return _fail(action_name, database, f"Firestore database {database} does not exist in {project}")
        return _fail(action_name, database, err or "could not describe Firestore database")

    uri = f"gs://{bucket}/{prefix}" if prefix else f"gs://{bucket}"
    args = [
        "firestore",
        "export",
        uri,
        f"--database={database}",
        f"--project={project}",
        "--quiet",
    ]
    if collections:
        args.insert(3, f"--collection-ids={','.join(collections)}")
    # Wait for completion so a zero exit means the export finished. Do not pass --async.
    exported = runner.run_gcloud(args, timeout=1800)
    if exported.ok:
        return ActionResult(action_name, Status.CREATED, uri, "export finished")
    return _fail(action_name, uri, _err_text(exported) or "export failed")


@action(
    "firestore.delete_db",
    params=DeleteDb,
    summary="Delete a Firestore database, including (default) when delete protection is off",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("firestore.googleapis.com",),
    creates=False,
    destructive=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/firestore/databases/delete",
        "https://cloud.google.com/firestore/docs/manage-databases",
    ),
)
def delete_db(p: DeleteDb, ctx: RunContext) -> ActionResult:
    action_name = "firestore.delete_db"
    try:
        project = _check_project(ctx.project)
        database = _check_database(p.database)
    except ValidationError as exc:
        return _fail(action_name, p.database, str(exc))

    described = runner.run_gcloud(_describe_args(database, project))
    if not described.ok:
        err = _err_text(described)
        if _is_not_found(err):
            return ActionResult(action_name, Status.DELETED, database, "database already absent")
        return _fail(action_name, database, err or "could not describe Firestore database")

    deleted = runner.run_gcloud(
        [
            "firestore",
            "databases",
            "delete",
            f"--database={database}",
            f"--project={project}",
            "--quiet",
        ]
    )
    if deleted.ok:
        # gcloud returns before the delete is done, so look again.
        after = runner.run_gcloud(_describe_args(database, project))
        if not after.ok and _is_not_found(_err_text(after)):
            return ActionResult(action_name, Status.DELETED, database, "database deleted")
        return ActionResult(
            action_name, Status.UPDATED, database, "Asked Google to delete the database. This is not finished yet."
        )
    err = _err_text(deleted)
    if _is_not_found(err):
        return ActionResult(action_name, Status.DELETED, database, "database already absent")
    return _fail(action_name, database, err or "delete failed")
