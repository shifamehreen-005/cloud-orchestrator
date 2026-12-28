"""Cloud SQL plugin. Passwords never go on the gcloud command line."""

from __future__ import annotations

import ipaddress
import json
import re
import time
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field, SecretStr

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status, redact
from orchestrator_core.validate import ValidationError

API = "sqladmin.googleapis.com"
STORAGE_API = "storage.googleapis.com"

DEFAULT_DATABASE_VERSION = "POSTGRES_16"
DEFAULT_TIER = "db-f1-micro"
DEFAULT_EDITION = "enterprise"
DEFAULT_STORAGE_GB = "10"
DEFAULT_STORAGE_TYPE = "HDD"
DEFAULT_AVAILABILITY = "zonal"
CREATE_TIMEOUT_S = 3600
OP_POLL_S = 2

_DB_VERSION = re.compile(r"^(MYSQL|POSTGRES|SQLSERVER)_[A-Z0-9_]+$")
_DB_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
_USER_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
_GCS_URI = re.compile(r"gs://([^/]+)/(.+)")
_NOT_FOUND = (
    "does not exist",
    "not found",
    "NOT_FOUND",
    "HTTPError 404",
    "was not found",
    "no instance found",
)
_ALREADY = ("already exists", "ALREADY_EXISTS", "HTTPError 409")

# Tests replace this with a fake. None means build the real Admin API client.
_sqladmin_factory: Optional[Callable[[], Any]] = None


class CreateInstance(BaseModel):
    instance: str
    root_password: SecretStr
    database_version: str = DEFAULT_DATABASE_VERSION


class CreateDatabase(BaseModel):
    instance: str
    database: str


class CreateUser(BaseModel):
    instance: str
    username: str
    password: SecretStr
    host: str = "%"


class SetAuthorizedNetwork(BaseModel):
    instance: str
    network: str = Field(description="IPv4 address or CIDR, never 0.0.0.0/0")


class ImportSql(BaseModel):
    instance: str
    uri: str
    database: str = ""


class DeleteInstance(BaseModel):
    instance: str


def set_sqladmin_factory(factory: Optional[Callable[[], Any]]) -> None:
    """Tests swap in a fake Admin API client factory."""
    global _sqladmin_factory
    _sqladmin_factory = factory


def _sqladmin():
    if _sqladmin_factory is not None:
        return _sqladmin_factory()
    from googleapiclient.discovery import build

    # Signature checked on google-api-python-client 2.171.0:
    # discovery.build(serviceName, version, ..., cache_discovery=True, ...)
    return build("sqladmin", "v1", cache_discovery=False)


def _secret_text(value: SecretStr) -> str:
    return value.get_secret_value()


def _clip(text: str, secrets: tuple[str, ...] = ()) -> str:
    return str(redact((text or "").strip(), secrets))[:500]


def _fail(name: str, resource: str, message: str, secrets: tuple[str, ...] = ()) -> ActionResult:
    return ActionResult(name, Status.FAILED, resource, _clip(message, secrets))


def _project(ctx: RunContext) -> str:
    return validate.check("project", ctx.project)


def _region(ctx: RunContext) -> str:
    region = ctx.region or "us-central1"
    return validate.check("location", region)


def _instance(name: str) -> str:
    # Frozen validate "resource" is a safe subset of Cloud SQL IDs
    # (letter start, lowercase, digits, hyphens, 1-63). Official max is 98.
    return validate.check("resource", name)


def _database_name(name: str) -> str:
    if not isinstance(name, str) or not _DB_NAME.fullmatch(name):
        raise ValidationError(f"invalid Cloud SQL database name: {name!r}")
    return name


def _username(name: str) -> str:
    if not isinstance(name, str) or not _USER_NAME.fullmatch(name):
        raise ValidationError(f"invalid Cloud SQL user name: {name!r}")
    if name.lower().startswith("cloudsql"):
        raise ValidationError(f"Cloud SQL system user names are not allowed: {name!r}")
    return name


def _db_version(value: str) -> str:
    if not isinstance(value, str) or not _DB_VERSION.fullmatch(value):
        raise ValidationError(f"invalid Cloud SQL database version: {value!r}")
    return value


def _password(value: SecretStr) -> str:
    secret = _secret_text(value)
    if not secret or len(secret) < 8:
        raise ValidationError("password must be at least 8 characters")
    if "\x00" in secret or "\n" in secret or "\r" in secret:
        raise ValidationError("password contains a control character")
    return secret


def _gcs_uri(uri: str) -> str:
    if not isinstance(uri, str) or "\x00" in uri or "\n" in uri:
        raise ValidationError(f"invalid Cloud SQL import URI: {uri!r}")
    match = _GCS_URI.fullmatch(uri)
    if not match:
        raise ValidationError(f"import URI must look like gs://bucket/object: {uri!r}")
    bucket, obj = match.group(1), match.group(2)
    validate.check("bucket", bucket)
    if obj.startswith("/") or ".." in obj.split("/"):
        raise ValidationError(f"invalid Cloud SQL import object path: {uri!r}")
    return uri


def _cidr(value: str) -> str:
    raw = (value or "").strip()
    try:
        if "/" in raw:
            net = ipaddress.ip_network(raw, strict=False)
        else:
            addr = ipaddress.ip_address(raw)
            net = ipaddress.ip_network(f"{addr}/{addr.max_prefixlen}", strict=False)
    except ValueError as exc:
        raise ValidationError(f"invalid authorized network: {value!r}") from exc
    if net.version != 4:
        raise ValidationError("Cloud SQL authorized networks support IPv4 only")
    if net.prefixlen == 0 or str(net) in {"0.0.0.0/0"}:
        raise ValidationError("refusing to authorize 0.0.0.0/0")
    return str(net) if "/" in raw else str(net.network_address)


def _gcloud(args: list[str], timeout: float = 600):
    return runner.run_gcloud(args, timeout=timeout)


def _read(args: list[str], timeout: float = 600):
    return _gcloud([*args, "--format=json"], timeout=timeout)


def _not_found(stderr: str) -> bool:
    text = stderr or ""
    return any(token.lower() in text.lower() for token in _NOT_FOUND)


def _already(stderr: str) -> bool:
    text = stderr or ""
    return any(token.lower() in text.lower() for token in _ALREADY)


def _parse_json(stdout: str) -> Any:
    if not (stdout or "").strip():
        return None
    return json.loads(stdout)


def _default_user(database_version: str) -> str:
    if database_version.startswith("POSTGRES"):
        return "postgres"
    if database_version.startswith("SQLSERVER"):
        return "sqlserver"
    return "root"


def _describe_instance(project: str, instance: str):
    return _read(
        [
            "sql",
            "instances",
            "describe",
            instance,
            f"--project={project}",
            "--quiet",
        ]
    )


def _wait_admin_op(service: Any, project: str, op: dict, timeout: float = 600) -> dict:
    status = (op or {}).get("status")
    name = (op or {}).get("name")
    if status == "DONE" or not name:
        if (op or {}).get("error"):
            raise RuntimeError(json.dumps(op.get("error")))
        return op or {}
    deadline = time.time() + timeout
    while time.time() < deadline:
        # operations.get(project=..., operation=...) on sqladmin v1
        current = service.operations().get(project=project, operation=name).execute()
        if current.get("status") == "DONE":
            if current.get("error"):
                raise RuntimeError(json.dumps(current.get("error")))
            return current
        time.sleep(OP_POLL_S)
    raise TimeoutError(f"Cloud SQL operation {name} did not finish")


def _admin_error(exc: Exception) -> str:
    return str(exc)


def _user_exists(users: list[dict], username: str, host: str) -> bool:
    for user in users:
        if user.get("name") != username:
            continue
        user_host = user.get("host") or "%"
        if host in ("", "%") or user_host in ("", "%", host):
            return True
    return False


def _set_user_password(service: Any, project: str, instance: str, username: str, password: str, host: str) -> None:
    body = {"name": username, "password": password}
    if host and host != "%":
        body["host"] = host
    # users.update(project=..., instance=..., name=..., host=..., body=...)
    kwargs: dict[str, Any] = {
        "project": project,
        "instance": instance,
        "name": username,
        "body": body,
    }
    if host:
        kwargs["host"] = host
    op = service.users().update(**kwargs).execute()
    _wait_admin_op(service, project, op)


def _insert_user(service: Any, project: str, instance: str, username: str, password: str, host: str) -> None:
    body = {"name": username, "password": password, "type": "BUILT_IN"}
    if host:
        body["host"] = host
    # users.insert(project=..., instance=..., body=...)
    op = service.users().insert(project=project, instance=instance, body=body).execute()
    _wait_admin_op(service, project, op)


@action(
    "cloud_sql.create_instance",
    params=CreateInstance,
    summary="Create a smallest-tier Cloud SQL instance (paid). Password is set through the Admin API, never argv.",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(API,),
    creates=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/sql/instances/create",
        "https://cloud.google.com/sql/docs/postgres/admin-api/rest/v1/users/update",
        "https://cloud.google.com/sql/docs/postgres/instance-settings",
    ),
)
def create_instance(p: CreateInstance, ctx: RunContext) -> ActionResult:
    name = "cloud_sql.create_instance"
    secrets: tuple[str, ...] = ()
    try:
        project = _project(ctx)
        instance = _instance(p.instance)
        version = _db_version(p.database_version)
        region = _region(ctx)
        password = _password(p.root_password)
        secrets = (password,)
    except ValidationError as exc:
        return _fail(name, getattr(p, "instance", ""), str(exc), secrets)

    described = _describe_instance(project, instance)
    if described.ok:
        return ActionResult(name, Status.EXISTS_OWNED, instance)
    if not _not_found(described.stderr):
        return _fail(name, instance, described.stderr, secrets)

    created = _gcloud(
        [
            "sql",
            "instances",
            "create",
            instance,
            f"--database-version={version}",
            f"--tier={DEFAULT_TIER}",
            f"--edition={DEFAULT_EDITION}",
            f"--region={region}",
            f"--availability-type={DEFAULT_AVAILABILITY}",
            f"--storage-size={DEFAULT_STORAGE_GB}",
            f"--storage-type={DEFAULT_STORAGE_TYPE}",
            "--no-assign-ip",
            "--deletion-protection",
            "--timeout=3600",
            f"--project={project}",
            "--quiet",
        ],
        timeout=CREATE_TIMEOUT_S,
    )
    if not created.ok:
        if _already(created.stderr):
            again = _describe_instance(project, instance)
            if again.ok:
                return ActionResult(name, Status.EXISTS_OWNED, instance)
        return _fail(name, instance, created.stderr, secrets)

    try:
        service = _sqladmin()
        _set_user_password(
            service,
            project,
            instance,
            _default_user(version),
            password,
            "%",
        )
    except Exception as exc:  # Admin API errors must not leak the password
        return _fail(
            name,
            instance,
            f"instance created but default user password was not set: {_admin_error(exc)}",
            secrets,
        )
    return ActionResult(name, Status.CREATED, instance)


@action(
    "cloud_sql.create_database",
    params=CreateDatabase,
    summary="Create a database on an existing Cloud SQL instance (paid instance).",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(API,),
    creates=True,
    docs=("https://cloud.google.com/sdk/gcloud/reference/sql/databases/create",),
)
def create_database(p: CreateDatabase, ctx: RunContext) -> ActionResult:
    name = "cloud_sql.create_database"
    try:
        project = _project(ctx)
        instance = _instance(p.instance)
        database = _database_name(p.database)
    except ValidationError as exc:
        return _fail(name, getattr(p, "database", ""), str(exc))

    described = _read(
        [
            "sql",
            "databases",
            "describe",
            database,
            f"--instance={instance}",
            f"--project={project}",
            "--quiet",
        ]
    )
    if described.ok:
        return ActionResult(name, Status.EXISTS_OWNED, database)
    if not _not_found(described.stderr):
        return _fail(name, database, described.stderr)

    created = _gcloud(
        [
            "sql",
            "databases",
            "create",
            database,
            f"--instance={instance}",
            f"--project={project}",
            "--quiet",
        ]
    )
    if created.ok:
        return ActionResult(name, Status.CREATED, database)
    if _already(created.stderr):
        return ActionResult(name, Status.EXISTS_OWNED, database)
    return _fail(name, database, created.stderr)


@action(
    "cloud_sql.create_user",
    params=CreateUser,
    summary="Create a Cloud SQL user. Password is sent in the Admin API body, never argv.",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(API,),
    creates=True,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/sql/users/list",
        "https://cloud.google.com/sql/docs/postgres/admin-api/rest/v1/users/insert",
    ),
)
def create_user(p: CreateUser, ctx: RunContext) -> ActionResult:
    name = "cloud_sql.create_user"
    secrets: tuple[str, ...] = ()
    try:
        project = _project(ctx)
        instance = _instance(p.instance)
        username = _username(p.username)
        password = _password(p.password)
        secrets = (password,)
        host = p.host or "%"
        if host != "%" and not re.fullmatch(r"[A-Za-z0-9.:/%_-]{1,255}", host):
            raise ValidationError(f"invalid Cloud SQL user host: {host!r}")
    except ValidationError as exc:
        return _fail(name, getattr(p, "username", ""), str(exc), secrets)

    listed = _read(
        [
            "sql",
            "users",
            "list",
            f"--instance={instance}",
            f"--project={project}",
            "--quiet",
        ]
    )
    if not listed.ok:
        return _fail(name, username, listed.stderr, secrets)
    try:
        payload = _parse_json(listed.stdout) or []
        users = payload if isinstance(payload, list) else list(payload.get("items") or [])
    except json.JSONDecodeError:
        return _fail(name, username, "could not parse users list JSON", secrets)
    if _user_exists(users, username, host):
        return ActionResult(name, Status.EXISTS_OWNED, username)

    try:
        service = _sqladmin()
        _insert_user(service, project, instance, username, password, host)
    except Exception as exc:
        err = _admin_error(exc)
        if _already(err):
            return ActionResult(name, Status.EXISTS_OWNED, username)
        return _fail(name, username, err, secrets)
    return ActionResult(name, Status.CREATED, username)


@action(
    "cloud_sql.set_authorized_network",
    params=SetAuthorizedNetwork,
    summary="Add one IPv4 authorized network and enable public IP if needed (paid).",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(API,),
    creates=False,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/sql/instances/patch",
        "https://cloud.google.com/sql/docs/postgres/authorize-networks",
    ),
)
def set_authorized_network(p: SetAuthorizedNetwork, ctx: RunContext) -> ActionResult:
    name = "cloud_sql.set_authorized_network"
    try:
        project = _project(ctx)
        instance = _instance(p.instance)
        network = _cidr(p.network)
    except ValidationError as exc:
        return _fail(name, getattr(p, "instance", ""), str(exc))

    described = _describe_instance(project, instance)
    if not described.ok:
        return _fail(name, instance, described.stderr)
    try:
        info = _parse_json(described.stdout) or {}
    except json.JSONDecodeError:
        return _fail(name, instance, "could not parse instance describe JSON")

    ip_cfg = ((info.get("settings") or {}).get("ipConfiguration") or {})
    existing = []
    for item in ip_cfg.get("authorizedNetworks") or []:
        value = item.get("value") if isinstance(item, dict) else item
        if value:
            existing.append(str(value))
    ipv4_on = bool(ip_cfg.get("ipv4Enabled"))
    already = network in existing or p.network in existing
    if already and ipv4_on:
        return ActionResult(name, Status.EXISTS_OWNED, instance)

    merged = list(existing)
    if network not in merged:
        merged.append(network)
    patch_args = [
        "sql",
        "instances",
        "patch",
        instance,
        f"--authorized-networks={','.join(merged)}",
        f"--project={project}",
        "--quiet",
    ]
    if not ipv4_on:
        patch_args.insert(4, "--assign-ip")
    patched = _gcloud(patch_args, timeout=CREATE_TIMEOUT_S)
    if not patched.ok:
        return _fail(name, instance, patched.stderr)
    return ActionResult(name, Status.UPDATED, instance)


@action(
    "cloud_sql.import_sql",
    params=ImportSql,
    summary="Import a SQL dump from Cloud Storage into a Cloud SQL instance (paid).",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(API, STORAGE_API),
    creates=False,
    docs=("https://cloud.google.com/sdk/gcloud/reference/sql/import/sql",),
)
def import_sql(p: ImportSql, ctx: RunContext) -> ActionResult:
    name = "cloud_sql.import_sql"
    try:
        project = _project(ctx)
        instance = _instance(p.instance)
        uri = _gcs_uri(p.uri)
        database = _database_name(p.database) if p.database else ""
    except ValidationError as exc:
        return _fail(name, getattr(p, "instance", ""), str(exc))

    args = ["sql", "import", "sql", instance, uri]
    if database:
        args.append(f"--database={database}")
    args.extend([f"--project={project}", "--quiet"])
    imported = _gcloud(args, timeout=CREATE_TIMEOUT_S)
    if imported.ok:
        return ActionResult(name, Status.OK, instance)
    return _fail(name, instance, imported.stderr)


@action(
    "cloud_sql.delete_instance",
    params=DeleteInstance,
    summary="Delete a Cloud SQL instance after clearing deletion protection (paid, destructive).",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(API,),
    creates=False,
    destructive=True,
    docs=("https://cloud.google.com/sdk/gcloud/reference/sql/instances/delete",),
)
def delete_instance(p: DeleteInstance, ctx: RunContext) -> ActionResult:
    name = "cloud_sql.delete_instance"
    try:
        project = _project(ctx)
        instance = _instance(p.instance)
    except ValidationError as exc:
        return _fail(name, getattr(p, "instance", ""), str(exc))

    described = _describe_instance(project, instance)
    if not described.ok:
        if _not_found(described.stderr):
            return ActionResult(name, Status.DELETED, instance, "already absent")
        return _fail(name, instance, described.stderr)

    try:
        info = _parse_json(described.stdout) or {}
    except json.JSONDecodeError:
        info = {}
    protected = bool((info.get("settings") or {}).get("deletionProtectionEnabled"))
    if protected:
        cleared = _gcloud(
            [
                "sql",
                "instances",
                "patch",
                instance,
                "--no-deletion-protection",
                f"--project={project}",
                "--quiet",
            ],
            timeout=CREATE_TIMEOUT_S,
        )
        if not cleared.ok:
            return _fail(name, instance, cleared.stderr)

    deleted = _gcloud(
        [
            "sql",
            "instances",
            "delete",
            instance,
            f"--project={project}",
            "--quiet",
        ],
        timeout=CREATE_TIMEOUT_S,
    )
    if deleted.ok:
        return ActionResult(name, Status.DELETED, instance)
    if _not_found(deleted.stderr):
        return ActionResult(name, Status.DELETED, instance, "already absent")
    return _fail(name, instance, deleted.stderr)
