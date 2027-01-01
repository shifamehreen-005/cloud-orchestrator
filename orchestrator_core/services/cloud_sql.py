"""Cloud SQL plugin. Passwords never go on the gcloud command line."""

from __future__ import annotations

import ipaddress
import json
import re
import time
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field, SecretStr

from orchestrator_core import google_code, google_errors, runner, secret_box, validate
from orchestrator_core.pieces import MARK
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status, redact, refused
from orchestrator_core.services._existing import Check, compare, different, parsed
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
    host: str = Field("", description='MySQL only: where this user signs in from, as the user said it: one address, or "%" for any address')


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
    return build("sqladmin", "v1", cache_discovery=False, credentials=google_code.credentials())


NO_LOGIN = (
    "The server was not made. Setting the password needs a Google login that isn't working here. "
    "Run `gcloud auth application-default login`, then try again."
)


def _ready_admin(project: str) -> Any:
    """The client that sets passwords, once Google has really answered it. Raises when it can't be used.

    A login that ran out, or has no project for quota, still loads from its file. Only a call shows it.
    https://cloud.google.com/sql/docs/postgres/admin-api/rest/v1/instances/list
    """
    service = _sqladmin()
    if _sqladmin_factory is None:
        service.instances().list(project=project, maxResults=1).execute()
    return service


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
    if wrong := secret_box.problem("cloud_sql.create_user", secret):  # The same rule for both.
        raise ValidationError(f"password: {wrong}")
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
    return google_errors.not_found(stderr or "")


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


_NOT_SAVED = "Your new password was not saved. The old one still works."


def _networks(info: dict) -> list[str]:
    """The addresses that can reach the server now, always written with a slash."""
    rows = ((info.get("settings") or {}).get("ipConfiguration") or {}).get("authorizedNetworks") or []
    return [_slash(str(row.get("value") or "") if isinstance(row, dict) else str(row)) for row in rows]


def _slash(value: str) -> str:
    try:
        return str(ipaddress.ip_network(value.strip(), strict=False))
    except ValueError:
        return value


def _reach(networks: list[str]) -> str:
    text = ", ".join(networks)
    if any(n.endswith("/0") for n in networks):
        return f"anyone on the internet ({text})"
    return f"a range of internet addresses ({text})" if any(map(_is_wide, networks)) else text


def _is_wide(network: str) -> bool:
    """More than one address, and not only inside a private network."""
    try:
        net = ipaddress.ip_network(network, strict=False)
    except ValueError:
        return False
    return net.num_addresses > 1 and not net.is_private


def _existing_instance(name: str, instance: str, version: str, region: str, stdout: str) -> ActionResult:
    info = parsed(stdout)
    settings = info.get("settings") or {}
    networks = _networks(info)
    if any(map(_is_wide, networks)):
        return different(name, instance, f"{_reach(networks)} can reach this server",
                         "Remove that on its Connections page in Cloud SQL, or use another name.")
    checks: list[Check] = [
        ("its database version", info.get("databaseVersion"), version),
        ("its location", info.get("region"), region),
        ("its machine size", settings.get("tier"), DEFAULT_TIER),
    ]
    public = " It has a public address." if (settings.get("ipConfiguration") or {}).get("ipv4Enabled") else ""
    if networks:
        public += f" Only {', '.join(networks)} can reach this server from the internet."
    return compare(name, instance, checks, f"{_NOT_SAVED} The server already exists.{public}")


def _existing_user(name: str, username: str, rows: list[dict], host: str) -> ActionResult:
    """`rows` are the users with this name. MySQL keeps one for each place they can sign in from."""
    anywhere = " This user can sign in from any address (%)." if any(row.get("host") == "%" for row in rows) else ""
    places = sorted({str(row.get("host") or "%") for row in rows})
    if places != [host]:
        return different(name, username, f"this user can sign in from {_places(places)}, the plan says {_places([host])}",
                         "Use another user name, or ask for it as it is now.")
    kinds = sorted({str(row.get("type") or "BUILT_IN") for row in rows})
    return compare(name, username, [("its sign-in type", ", ".join(kinds), "BUILT_IN")],
                   f"{_NOT_SAVED} The user already exists.{anywhere}")


def _places(hosts: list[str]) -> str:
    return " and ".join("any address (%)" if host == "%" else host for host in hosts)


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


def _label(service: Any, project: str, instance: str, mark: str) -> None:
    """Marks the server, so that clean-up can tell it from a later one with the same name. gcloud can't."""
    # instances.patch(project=..., instance=..., body=...)
    body = {"settings": {"userLabels": {MARK: mark}}}
    _wait_admin_op(service, project, service.instances().patch(project=project, instance=instance, body=body).execute())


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
        "https://cloud.google.com/sql/docs/mysql/admin-api/rest/v1/instances/patch",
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
        return _existing_instance(name, instance, version, region, described.stdout)
    if not _not_found(described.stderr):
        return _fail(name, instance, described.stderr, secrets)

    try:
        service = _ready_admin(project)  # Before the server, because the server costs money.
    except Exception as exc:  # noqa: BLE001 - whatever is wrong, the password could not be set
        why = "The server was not made. Google did not take your code for setting the password." if google_code.visitors_own() else NO_LOGIN
        return _fail(name, instance, f"{why} ({_admin_error(exc)})", secrets)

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
                return _existing_instance(name, instance, version, region, again.stdout)
        return _fail(name, instance, created.stderr, secrets)

    runner.put_mark(lambda mark: _label(service, project, instance, mark))
    try:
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
            f"The server was made, but its password was not set. Remove it and try again, or set the password in Google Cloud. ({_admin_error(exc)})",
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


def _engine(project: str, instance: str) -> str:
    """MYSQL, POSTGRES or SQLSERVER. "" when it can't be read."""
    described = _describe_instance(project, instance)
    return str(parsed(described.stdout).get("databaseVersion") or "").split("_")[0] if described.ok else ""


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
    same_name = [user for user in users if isinstance(user, dict) and user.get("name") == username]
    engine = _engine(project, instance) if host != "%" or not same_name else "MYSQL"
    if not p.host and not same_name and engine in ("", "MYSQL"):
        # "Any address" is a choice, not a default.
        return _fail(name, username, "Where should this user sign in from? " + (
            "This is a MySQL server, and it needs to know." if engine else "I could not check if this server needs to know.")
            + ' Nothing was changed. Tell me one address, or say "any address".')
    if host != "%" and engine != "MYSQL":
        # Only MySQL limits where a user signs in from. The other engines ignore it.
        why = f"{engine} users can't be limited to an address" if engine else "I could not check if this server can limit a user to an address"
        return _fail(name, username, f"{why}, so the limit to {host} would not work. Nothing was changed. "
                     "Limit who can reach the server instead, or ask for a user without the limit.")
    if same_name:
        return _existing_user(name, username, same_name, host)

    asked = False
    try:
        service = _sqladmin()
        asked = True
        runner.starting()
        _insert_user(service, project, instance, username, password, host)
    except Exception as exc:
        err = _admin_error(exc)
        if _already(err):
            return ActionResult(name, Status.EXISTS_OWNED, username, f"{_NOT_SAVED} The user already exists.")
        failed = _fail(name, username, err, secrets)
        if asked and not refused(exc):
            failed.details["left"] = "unsure"
        return failed
    if engine not in ("", "MYSQL"):
        return ActionResult(name, Status.CREATED, username)
    where = _places([host]) + (", as long as it can reach the server" if host == "%" else "")
    return ActionResult(name, Status.CREATED, username, f"This user can sign in from {where}.")


@action(
    "cloud_sql.set_authorized_network",
    params=SetAuthorizedNetwork,
    summary="Let one IPv4 address, and no other, reach a server that already has a public address (paid).",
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

    # The plan says "only this address". --authorized-networks replaces the whole list, so
    # it is sent only when the list is empty. Nothing here opens a server or re-sends a range.
    there = _networks(info)
    if not ((info.get("settings") or {}).get("ipConfiguration") or {}).get("ipv4Enabled"):
        return _fail(
            name,
            instance,
            "This server has no public address, so an address on the internet can't reach it. Nothing was changed. "
            "I can't turn a public address on. Do that on its Connections page in Cloud SQL, then ask me again.",
        )
    if [n for n in there if n != _slash(network)]:
        return different(
            name,
            instance,
            f"the server lets in {_reach(there)}, the plan says only {network}",
            "Remove the others on its Connections page in Cloud SQL, then ask me again.",
        )
    if there:
        return ActionResult(name, Status.EXISTS_OWNED, instance, f"Only {network} can already reach this server.")

    patch_args = [
        "sql",
        "instances",
        "patch",
        instance,
        f"--authorized-networks={network}",
        f"--project={project}",
        "--quiet",
    ]
    patched = _gcloud(patch_args, timeout=CREATE_TIMEOUT_S)
    if not patched.ok:
        return _fail(name, instance, patched.stderr)
    return ActionResult(name, Status.UPDATED, instance, f"Only {network} can reach this server from the internet.")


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
