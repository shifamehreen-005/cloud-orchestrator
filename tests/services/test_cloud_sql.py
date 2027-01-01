"""Offline tests for the Cloud SQL plugin. No real Google Cloud calls."""

from __future__ import annotations

import json

import pytest
from pydantic import SecretStr

from orchestrator_core.registry import Cost, Maturity, RunContext, all_actions, discover
from orchestrator_core.results import Status
from orchestrator_core.services import cloud_sql
from orchestrator_core.testing import fake_runner

PROJECT = "demo-project"
CTX = RunContext(project=PROJECT, region="us-central1")
PASSWORD = "DummyPass-123"
INSTANCE = "dorm-sql"
NOT_FOUND = "ERROR: (gcloud.sql.instances.describe) HTTPError 404: The Cloud SQL instance does not exist."
DB_NOT_FOUND = "ERROR: (gcloud.sql.databases.describe) HTTPError 404: The Cloud SQL database does not exist."


class _Req:
    def __init__(self, payload=None, error=None):
        self.payload = payload if payload is not None else {}
        self.error = error

    def execute(self):
        if self.error:
            raise self.error
        return self.payload


class FakeSqlAdmin:
    def __init__(self):
        self.users_by_instance: dict[str, list[dict]] = {}
        self.calls: list[tuple] = []
        self.insert_error = None
        self.update_error = None
        self.list_error = None

    def users(self):
        return self

    def operations(self):
        return self

    def list(self, project, instance):
        self.calls.append(("users.list", project, instance))
        return _Req({"items": list(self.users_by_instance.get(instance, []))}, self.list_error)

    def insert(self, project, instance, body):
        self.calls.append(("users.insert", project, instance, dict(body)))
        if self.insert_error:
            return _Req(error=self.insert_error)
        self.users_by_instance.setdefault(instance, []).append(
            {"name": body["name"], "host": body.get("host", "%")}
        )
        return _Req({"name": "op-insert", "status": "DONE"})

    def update(self, project, instance, body, name=None, host=None):
        self.calls.append(("users.update", project, instance, name, host, dict(body)))
        if self.update_error:
            return _Req(error=self.update_error)
        return _Req({"name": "op-update", "status": "DONE"})

    def get(self, project, operation):
        self.calls.append(("operations.get", project, operation))
        return _Req({"name": operation, "status": "DONE"})


@pytest.fixture
def admin():
    fake = FakeSqlAdmin()
    cloud_sql.set_sqladmin_factory(lambda: fake)
    yield fake
    cloud_sql.set_sqladmin_factory(None)


@pytest.fixture(autouse=True)
def _register_plugin():
    discover()


def _assert_no_password(fr, admin_fake=None):
    blob = json.dumps(fr.commands)
    assert PASSWORD not in blob
    assert "--password" not in blob
    assert "--root-password" not in blob
    if admin_fake is not None:
        for call in admin_fake.calls:
            # Password may live in the Admin API body, never in gcloud argv.
            assert call[0] in {"users.list", "users.insert", "users.update", "operations.get"}


def test_actions_registered_paid_offline():
    actions = all_actions()
    names = [
        "cloud_sql.create_instance",
        "cloud_sql.create_database",
        "cloud_sql.create_user",
        "cloud_sql.set_authorized_network",
        "cloud_sql.import_sql",
        "cloud_sql.delete_instance",
    ]
    for name in names:
        assert name in actions
        assert actions[name].cost == Cost.PAID
        assert actions[name].maturity == Maturity.OFFLINE_TESTED
        assert actions[name].maturity != Maturity.STABLE
    assert actions["cloud_sql.delete_instance"].destructive is True


def test_create_instance_success(admin):
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "describe",
            INSTANCE,
            returncode=1,
            stderr=NOT_FOUND,
        )
        result = cloud_sql.create_instance(
            cloud_sql.CreateInstance(instance=INSTANCE, root_password=SecretStr(PASSWORD)),
            CTX,
        )
    assert result.status == Status.CREATED
    assert result.resource == INSTANCE
    assert PASSWORD not in result.message
    assert fr.commands[0] == [
        "gcloud",
        "sql",
        "instances",
        "describe",
        INSTANCE,
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]
    assert fr.commands[1] == [
        "gcloud",
        "sql",
        "instances",
        "create",
        INSTANCE,
        "--database-version=POSTGRES_16",
        "--tier=db-f1-micro",
        "--edition=enterprise",
        "--region=us-central1",
        "--availability-type=zonal",
        "--storage-size=10",
        "--storage-type=HDD",
        "--no-assign-ip",
        "--deletion-protection",
        "--timeout=3600",
        f"--project={PROJECT}",
        "--quiet",
    ]
    assert admin.calls[0][0] == "users.update"
    assert admin.calls[0][3] == "postgres"
    assert admin.calls[0][5]["password"] == PASSWORD
    _assert_no_password(fr, admin)


def test_create_instance_already_exists(admin):
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "describe",
            INSTANCE,
            stdout=json.dumps({"name": INSTANCE}),
        )
        result = cloud_sql.create_instance(
            cloud_sql.CreateInstance(instance=INSTANCE, root_password=SecretStr(PASSWORD)),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert len(fr.commands) == 1
    assert admin.calls == []
    _assert_no_password(fr, admin)


def test_create_instance_failure(admin):
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "describe",
            INSTANCE,
            returncode=1,
            stderr=NOT_FOUND,
        )
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "create",
            INSTANCE,
            returncode=1,
            stderr="ERROR: quota exceeded",
        )
        result = cloud_sql.create_instance(
            cloud_sql.CreateInstance(instance=INSTANCE, root_password=SecretStr(PASSWORD)),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "quota exceeded" in result.message
    _assert_no_password(fr, admin)


def test_create_instance_bad_name(admin):
    with fake_runner(strict=True) as fr:
        result = cloud_sql.create_instance(
            cloud_sql.CreateInstance(instance="Bad_Name", root_password=SecretStr(PASSWORD)),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []
    assert admin.calls == []


def test_create_database_success():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "sql",
            "databases",
            "describe",
            "lostfound",
            returncode=1,
            stderr=DB_NOT_FOUND,
        )
        result = cloud_sql.create_database(
            cloud_sql.CreateDatabase(instance=INSTANCE, database="lostfound"),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands[0] == [
        "gcloud",
        "sql",
        "databases",
        "describe",
        "lostfound",
        f"--instance={INSTANCE}",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]
    assert fr.commands[1] == [
        "gcloud",
        "sql",
        "databases",
        "create",
        "lostfound",
        f"--instance={INSTANCE}",
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_create_database_already_exists():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "databases",
            "describe",
            "lostfound",
            stdout=json.dumps({"name": "lostfound"}),
        )
        result = cloud_sql.create_database(
            cloud_sql.CreateDatabase(instance=INSTANCE, database="lostfound"),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert len(fr.commands) == 1


def test_create_database_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "databases",
            "describe",
            "lostfound",
            returncode=1,
            stderr=DB_NOT_FOUND,
        )
        fr.on(
            "gcloud",
            "sql",
            "databases",
            "create",
            "lostfound",
            returncode=1,
            stderr="ERROR: instance is not running",
        )
        result = cloud_sql.create_database(
            cloud_sql.CreateDatabase(instance=INSTANCE, database="lostfound"),
            CTX,
        )
    assert result.status == Status.FAILED


def test_create_database_bad_name():
    with fake_runner(strict=True) as fr:
        result = cloud_sql.create_database(
            cloud_sql.CreateDatabase(instance=INSTANCE, database="bad-name!"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_user_success(admin):
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "sql",
            "users",
            "list",
            stdout=json.dumps([]),
        )
        fr.on("gcloud", "sql", "instances", "describe", stdout=json.dumps({"databaseVersion": "POSTGRES_16"}))
        result = cloud_sql.create_user(
            cloud_sql.CreateUser(
                instance=INSTANCE, username="appuser", password=SecretStr(PASSWORD)
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands[0] == [
        "gcloud",
        "sql",
        "users",
        "list",
        f"--instance={INSTANCE}",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]
    assert admin.calls[0][0] == "users.insert"
    assert admin.calls[0][3]["password"] == PASSWORD
    assert PASSWORD not in result.message
    _assert_no_password(fr, admin)


def test_create_user_already_exists(admin):
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "users",
            "list",
            stdout=json.dumps([{"name": "appuser", "host": "%"}]),
        )
        result = cloud_sql.create_user(
            cloud_sql.CreateUser(
                instance=INSTANCE, username="appuser", password=SecretStr(PASSWORD)
            ),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert admin.calls == []
    assert len(fr.commands) == 1


def test_create_user_failure(admin):
    admin.insert_error = RuntimeError("insert failed")
    with fake_runner() as fr:
        fr.on("gcloud", "sql", "users", "list", stdout=json.dumps([]))
        fr.on("gcloud", "sql", "instances", "describe", stdout=json.dumps({"databaseVersion": "POSTGRES_16"}))
        result = cloud_sql.create_user(
            cloud_sql.CreateUser(
                instance=INSTANCE, username="appuser", password=SecretStr(PASSWORD)
            ),
            CTX,
        )
    assert result.status == Status.FAILED and "insert failed" in result.message
    assert PASSWORD not in result.message


def test_create_user_bad_name(admin):
    with fake_runner(strict=True) as fr:
        result = cloud_sql.create_user(
            cloud_sql.CreateUser(
                instance=INSTANCE, username="bad-user!", password=SecretStr(PASSWORD)
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []
    assert admin.calls == []


def _reach(ip_config, network="198.51.100.20/32"):
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "describe",
            INSTANCE,
            stdout=json.dumps({"settings": {"ipConfiguration": ip_config}}),
        )
        result = cloud_sql.set_authorized_network(
            cloud_sql.SetAuthorizedNetwork(instance=INSTANCE, network=network), CTX
        )
    return result, fr.commands[1:]


def test_set_authorized_network_success():
    result, changes = _reach({"ipv4Enabled": True, "authorizedNetworks": []})
    assert result.status == Status.UPDATED
    assert changes == [
        [
            "gcloud",
            "sql",
            "instances",
            "patch",
            INSTANCE,
            "--authorized-networks=198.51.100.20/32",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


@pytest.mark.parametrize("there", [[], ["203.0.113.10/32"], ["198.51.100.20/32"]])
def test_set_authorized_network_never_adds_a_public_address(there):
    result, changes = _reach({"ipv4Enabled": False, "authorizedNetworks": [{"value": v} for v in there]})
    assert result.status == Status.FAILED
    assert changes == []
    assert "no public address" in result.message
    assert "Nothing was changed" in result.message


@pytest.mark.parametrize("there", [["0.0.0.0/0"], ["203.0.113.10/32"], ["198.51.100.20/32", "0.0.0.0/0"]])
def test_set_authorized_network_stops_when_others_can_reach_it(there):
    result, changes = _reach({"ipv4Enabled": True, "authorizedNetworks": [{"value": v} for v in there]})
    assert result.status == Status.FAILED
    assert changes == []
    assert [v for v in there if v != "198.51.100.20/32"][0] in result.message
    assert "Nothing was changed" in result.message
    assert ("anyone on the internet" in result.message) is ("0.0.0.0/0" in there)


def test_set_authorized_network_reads_one_address_with_or_without_the_slash():
    result, changes = _reach({"ipv4Enabled": True, "authorizedNetworks": [{"value": "198.51.100.20"}]})
    assert result.status == Status.EXISTS_OWNED
    assert changes == []


def test_set_authorized_network_already_present():
    describe = {
        "settings": {
            "ipConfiguration": {
                "ipv4Enabled": True,
                "authorizedNetworks": [{"value": "198.51.100.20/32"}],
            }
        }
    }
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "describe",
            INSTANCE,
            stdout=json.dumps(describe),
        )
        result = cloud_sql.set_authorized_network(
            cloud_sql.SetAuthorizedNetwork(instance=INSTANCE, network="198.51.100.20/32"),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert len(fr.commands) == 1


def test_set_authorized_network_failure():
    describe = {"settings": {"ipConfiguration": {"ipv4Enabled": True, "authorizedNetworks": []}}}
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "describe",
            INSTANCE,
            stdout=json.dumps(describe),
        )
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "patch",
            INSTANCE,
            returncode=1,
            stderr="ERROR: patch failed",
        )
        result = cloud_sql.set_authorized_network(
            cloud_sql.SetAuthorizedNetwork(instance=INSTANCE, network="198.51.100.20/32"),
            CTX,
        )
    assert result.status == Status.FAILED


def test_set_authorized_network_rejects_world_open():
    with fake_runner(strict=True) as fr:
        result = cloud_sql.set_authorized_network(
            cloud_sql.SetAuthorizedNetwork(instance=INSTANCE, network="0.0.0.0/0"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_set_authorized_network_bad_name():
    with fake_runner(strict=True) as fr:
        result = cloud_sql.set_authorized_network(
            cloud_sql.SetAuthorizedNetwork(instance="NOPE", network="198.51.100.20/32"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_import_sql_success():
    with fake_runner() as fr:
        result = cloud_sql.import_sql(
            cloud_sql.ImportSql(
                instance=INSTANCE,
                uri="gs://dorm-dumps/schema.sql",
                database="lostfound",
            ),
            CTX,
        )
    assert result.status == Status.OK
    assert fr.commands[0] == [
        "gcloud",
        "sql",
        "import",
        "sql",
        INSTANCE,
        "gs://dorm-dumps/schema.sql",
        "--database=lostfound",
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_import_sql_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "import",
            "sql",
            INSTANCE,
            returncode=1,
            stderr="ERROR: import failed",
        )
        result = cloud_sql.import_sql(
            cloud_sql.ImportSql(instance=INSTANCE, uri="gs://dorm-dumps/schema.sql"),
            CTX,
        )
    assert result.status == Status.FAILED


def test_import_sql_bad_uri():
    with fake_runner(strict=True) as fr:
        result = cloud_sql.import_sql(
            cloud_sql.ImportSql(instance=INSTANCE, uri="https://example.com/x.sql"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_import_sql_bad_name():
    with fake_runner(strict=True) as fr:
        result = cloud_sql.import_sql(
            cloud_sql.ImportSql(instance="-bad", uri="gs://dorm-dumps/schema.sql"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_delete_instance_success():
    describe = {"settings": {"deletionProtectionEnabled": True}}
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "describe",
            INSTANCE,
            stdout=json.dumps(describe),
        )
        result = cloud_sql.delete_instance(cloud_sql.DeleteInstance(instance=INSTANCE), CTX)
    assert result.status == Status.DELETED
    assert fr.commands[1] == [
        "gcloud",
        "sql",
        "instances",
        "patch",
        INSTANCE,
        "--no-deletion-protection",
        f"--project={PROJECT}",
        "--quiet",
    ]
    assert fr.commands[2] == [
        "gcloud",
        "sql",
        "instances",
        "delete",
        INSTANCE,
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_delete_instance_already_absent():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "describe",
            INSTANCE,
            returncode=1,
            stderr=NOT_FOUND,
        )
        result = cloud_sql.delete_instance(cloud_sql.DeleteInstance(instance=INSTANCE), CTX)
    assert result.status == Status.DELETED
    assert len(fr.commands) == 1


def test_delete_instance_failure():
    describe = {"settings": {"deletionProtectionEnabled": False}}
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "describe",
            INSTANCE,
            stdout=json.dumps(describe),
        )
        fr.on(
            "gcloud",
            "sql",
            "instances",
            "delete",
            INSTANCE,
            returncode=1,
            stderr="ERROR: delete failed",
        )
        result = cloud_sql.delete_instance(cloud_sql.DeleteInstance(instance=INSTANCE), CTX)
    assert result.status == Status.FAILED


def test_delete_instance_bad_name():
    with fake_runner(strict=True) as fr:
        result = cloud_sql.delete_instance(cloud_sql.DeleteInstance(instance="BAD!"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []
