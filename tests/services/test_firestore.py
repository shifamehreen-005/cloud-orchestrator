from __future__ import annotations

import json

import pytest

from orchestrator_core import runner
from orchestrator_core.runner import RunResult
from orchestrator_core.registry import Cost, Maturity, RunContext, discover, get
from orchestrator_core.results import Status
from orchestrator_core.services import firestore as fs
from orchestrator_core.testing import fake_runner

PROJECT = "demo-proj1"
CTX = RunContext(project=PROJECT, region="us-central1")


@pytest.fixture(autouse=True)
def _register_plugin():
    discover()
    fs.set_client_factory(None)
    yield
    fs.set_client_factory(None)


class _Snap:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return None if self._data is None else dict(self._data)


class _Doc:
    def __init__(self, store, path):
        self.store = store
        self.path = path

    def get(self):
        return _Snap(self.store.get(self.path))

    def set(self, data, merge=False):
        if merge:
            current = dict(self.store.get(self.path) or {})
            current.update(data)
            self.store[self.path] = current
        else:
            self.store[self.path] = dict(data)


class _Col:
    def __init__(self, store, name):
        self.store = store
        self.name = name

    def document(self, doc_id):
        return _Doc(self.store, f"{self.name}/{doc_id}")


class FakeFirestoreClient:
    def __init__(self, project, database, store=None, fail=False):
        self.project = project
        self.database = database
        self.store = store if store is not None else {}
        self.fail = fail

    def collection(self, name):
        if self.fail:
            raise RuntimeError("permission denied writing documents")
        return _Col(self.store, name)


def _describe_ok(location="us-central1"):
    return json.dumps({"name": f"projects/{PROJECT}/databases/app-db", "locationId": location})


def _not_found():
    return "ERROR: (gcloud.firestore.databases.describe) NOT_FOUND: Database not found"


def test_actions_registered_offline_tested():
    for name in (
        "firestore.create_db",
        "firestore.seed_docs",
        "firestore.set_ttl",
        "firestore.export_gcs",
        "firestore.delete_db",
    ):
        act = get(name)
        assert act is not None
        assert act.maturity == Maturity.OFFLINE_TESTED
        assert act.maturity != Maturity.STABLE
    assert get("firestore.delete_db").destructive is True
    assert get("firestore.create_db").cost == Cost.LOW


def test_create_db_success_exact_commands_and_nam5_default_id():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", returncode=1, stderr=_not_found())
        fr.on("gcloud", "firestore", "databases", "create", returncode=0)
        result = fs.create_db(fs.CreateDb(database="(default)", location="nam5"), CTX)
    assert result.status == Status.CREATED
    assert result.resource == "(default)"
    assert fr.commands == [
        [
            "gcloud",
            "firestore",
            "databases",
            "describe",
            "--database=(default)",
            f"--project={PROJECT}",
            "--format=json",
            "--quiet",
        ],
        [
            "gcloud",
            "firestore",
            "databases",
            "create",
            "--database=(default)",
            "--location=nam5",
            "--type=firestore-native",
            f"--project={PROJECT}",
            "--quiet",
        ],
    ]


def test_create_db_already_exists_owned():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "firestore",
            "databases",
            "describe",
            stdout=_describe_ok("us-central1"),
        )
        result = fs.create_db(fs.CreateDb(database="app-db"), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert len(fr.commands) == 1
    assert fr.commands[0][3] == "describe"


def test_create_db_already_exists_after_race():
    with fake_runner(strict=True) as fr:
        calls = {"n": 0}

        def describe_then_race(args, stdin, timeout, env):
            fr.calls.append({"args": list(args), "stdin": stdin, "env": env})
            if args[3] == "describe":
                calls["n"] += 1
                if calls["n"] == 1:
                    return RunResult(list(args), 1, "", _not_found())
                return RunResult(list(args), 0, _describe_ok(), "")
            return RunResult(list(args), 1, "", "ALREADY_EXISTS: database already exists")


        runner.set_backend(describe_then_race)
        result = fs.create_db(fs.CreateDb(database="app-db"), CTX)
    assert result.status == Status.EXISTS_OWNED


def test_create_db_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", returncode=1, stderr=_not_found())
        fr.on(
            "gcloud",
            "firestore",
            "databases",
            "create",
            returncode=1,
            stderr="PERMISSION_DENIED: missing datastore.databases.create",
        )
        result = fs.create_db(fs.CreateDb(database="app-db"), CTX)
    assert result.status == Status.FAILED
    assert "PERMISSION_DENIED" in result.message


def test_create_db_bad_name_rejected_without_gcloud():
    with fake_runner(strict=True) as fr:
        result = fs.create_db(fs.CreateDb(database="--hack"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_db_uuid_like_rejected():
    with fake_runner(strict=True) as fr:
        result = fs.create_db(fs.CreateDb(database="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_db_omitted_location_means_the_location_of_the_plan():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok("nam5"))
        result = fs.create_db(fs.CreateDb(database="app-db"), CTX)
    assert result.status == Status.FAILED
    assert "nam5" in result.message
    assert len(fr.commands) == 1


def test_create_db_location_mismatch_is_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok("eur3"))
        result = fs.create_db(fs.CreateDb(database="app-db", location="nam5"), CTX)
    assert result.status == Status.FAILED
    assert "eur3" in result.message


def test_seed_docs_success_and_describe_command():
    store = {}
    fs.set_client_factory(lambda project, database: FakeFirestoreClient(project, database, store))
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        result = fs.seed_docs(
            fs.SeedDocs(
                database="app-db",
                collection="items",
                documents=[fs.SeedDoc(id="lost-1", data={"title": "keys"})],
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    assert result.details["created_ids"] == ["lost-1"]
    assert "keys" not in json.dumps(result.details)
    assert fr.commands == [
        [
            "gcloud",
            "firestore",
            "databases",
            "describe",
            "--database=app-db",
            f"--project={PROJECT}",
            "--format=json",
            "--quiet",
        ]
    ]
    assert store["items/lost-1"] == {"title": "keys"}


def test_seed_docs_already_exists_owned():
    store = {"items/lost-1": {"title": "keys"}}
    fs.set_client_factory(lambda project, database: FakeFirestoreClient(project, database, store))
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        result = fs.seed_docs(
            fs.SeedDocs(
                database="app-db",
                collection="items",
                documents=[fs.SeedDoc(id="lost-1", data={"title": "keys"})],
            ),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED


def test_seed_docs_updates_changed_document():
    store = {"items/lost-1": {"title": "old"}}
    fs.set_client_factory(lambda project, database: FakeFirestoreClient(project, database, store))
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        result = fs.seed_docs(
            fs.SeedDocs(
                database="app-db",
                collection="items",
                documents=[fs.SeedDoc(id="lost-1", data={"title": "new"})],
            ),
            CTX,
        )
    assert result.status == Status.UPDATED
    assert store["items/lost-1"]["title"] == "new"


def test_seed_docs_failure():
    fs.set_client_factory(lambda project, database: FakeFirestoreClient(project, database, fail=True))
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        result = fs.seed_docs(
            fs.SeedDocs(
                database="app-db",
                collection="items",
                documents=[fs.SeedDoc(id="lost-1", data={"title": "keys"})],
            ),
            CTX,
        )
    assert result.status == Status.FAILED


def test_seed_docs_missing_database():
    fs.set_client_factory(lambda project, database: FakeFirestoreClient(project, database, {}))
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", returncode=1, stderr=_not_found())
        result = fs.seed_docs(
            fs.SeedDocs(
                database="app-db",
                collection="items",
                documents=[fs.SeedDoc(id="lost-1", data={"title": "keys"})],
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "does not exist" in result.message


def test_seed_docs_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = fs.seed_docs(
            fs.SeedDocs(
                database="app-db",
                collection="../etc",
                documents=[fs.SeedDoc(id="lost-1", data={"title": "keys"})],
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_seed_docs_redacts_secret_fields_from_errors():
    class Boom(FakeFirestoreClient):
        def collection(self, name):
            raise RuntimeError("password=DummyPass-123 leaked")

    fs.set_client_factory(lambda project, database: Boom(project, database))
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        result = fs.seed_docs(
            fs.SeedDocs(
                database="app-db",
                collection="items",
                documents=[fs.SeedDoc(id="lost-1", data={"password": "DummyPass-123"})],
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "DummyPass-123" not in result.message
    assert "DummyPass-123" not in json.dumps(result.details)
    assert result.details == {}


def test_set_ttl_success_exact_commands():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on("gcloud", "firestore", "fields", "ttls", "list", stdout="[]")
        fr.on("gcloud", "firestore", "fields", "ttls", "update", returncode=0)
        result = fs.set_ttl(
            fs.SetTtl(database="app-db", collection="items", field="expiresAt", expiration_offset="7d"),
            CTX,
        )
    assert result.status == Status.UPDATED
    assert fr.commands[0][1:4] == ["firestore", "databases", "describe"]
    assert fr.commands[1] == [
        "gcloud",
        "firestore",
        "fields",
        "ttls",
        "list",
        "--collection-group=items",
        "--database=app-db",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[2] == [
        "gcloud",
        "firestore",
        "fields",
        "ttls",
        "update",
        "expiresAt",
        "--collection-group=items",
        "--database=app-db",
        "--enable-ttl",
        "--expiration-offset=7d",
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_set_ttl_says_when_gcloud_is_too_old_for_a_wait():
    """Google's docs list --expiration-offset. gcloud 526 does not know it yet and stops before doing anything."""
    old = "ERROR: (gcloud.firestore.fields.ttls.update) unrecognized arguments: --expiration-offset=7d"
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on("gcloud", "firestore", "fields", "ttls", "list", stdout="[]")
        fr.on("gcloud", "firestore", "fields", "ttls", "update", returncode=2, stderr=old)
        result = fs.set_ttl(
            fs.SetTtl(database="app-db", collection="items", field="expiresAt", expiration_offset="7d"), CTX
        )
    assert result.status == Status.NOT_SUPPORTED
    assert "too old" in result.message and "Nothing was changed" in result.message


@pytest.mark.parametrize("name", ["db_pass", "client_secret", "contraseña", "stripe_key"])
def test_seed_docs_hides_every_name_the_shared_rules_call_a_secret(name):
    class Broken:
        def collection(self, _name):
            raise RuntimeError("could not write DummyPass-123")

    fs.set_client_factory(lambda project, database: Broken())
    try:
        with fake_runner(strict=True) as fr:
            fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
            result = fs.seed_docs(
                fs.SeedDocs(
                    database="app-db", collection="items",
                    documents=[fs.SeedDoc(id="a", data={"deep": [{name: "DummyPass-123"}]})],
                ),
                CTX,
            )
    finally:
        fs.set_client_factory(None)
    assert result.status == Status.FAILED
    assert "could not write" in result.message and "DummyPass-123" not in result.message


def test_set_ttl_already_exists_owned():
    listed = json.dumps(
        [{"name": f"projects/{PROJECT}/databases/app-db/collectionGroups/items/fields/expiresAt"}]
    )
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on("gcloud", "firestore", "fields", "ttls", "list", stdout=listed)
        result = fs.set_ttl(fs.SetTtl(database="app-db", collection="items", field="expiresAt"), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert all(cmd[4] != "update" for cmd in fr.commands)


def test_set_ttl_other_field_already_set():
    listed = json.dumps(
        [{"name": f"projects/{PROJECT}/databases/app-db/collectionGroups/items/fields/otherTtl"}]
    )
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on("gcloud", "firestore", "fields", "ttls", "list", stdout=listed)
        result = fs.set_ttl(fs.SetTtl(database="app-db", collection="items", field="expiresAt"), CTX)
    assert result.status == Status.FAILED
    assert "only one TTL field" in result.message


def test_set_ttl_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on("gcloud", "firestore", "fields", "ttls", "list", stdout="[]")
        fr.on(
            "gcloud",
            "firestore",
            "fields",
            "ttls",
            "update",
            returncode=1,
            stderr="PERMISSION_DENIED: datastore.indexes.update",
        )
        result = fs.set_ttl(fs.SetTtl(database="app-db", collection="items", field="expiresAt"), CTX)
    assert result.status == Status.FAILED


def test_set_ttl_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = fs.set_ttl(fs.SetTtl(database="app-db", collection="items", field="--enable-ttl"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_export_gcs_success_exact_commands():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on("gcloud", "firestore", "export", returncode=0)
        result = fs.export_gcs(
            fs.ExportGcs(database="app-db", bucket="demo-proj1-exports", prefix="nightly", collection_ids=["items"]),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands[1] == [
        "gcloud",
        "firestore",
        "export",
        "gs://demo-proj1-exports/nightly",
        "--collection-ids=items",
        "--database=app-db",
        f"--project={PROJECT}",
        "--quiet",
    ]
    assert "--async" not in fr.commands[1]


def test_export_gcs_rerun_starts_another_export():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on("gcloud", "firestore", "export", returncode=0)
        first = fs.export_gcs(fs.ExportGcs(database="app-db", bucket="demo-proj1-exports"), CTX)
        second = fs.export_gcs(fs.ExportGcs(database="app-db", bucket="demo-proj1-exports"), CTX)
    assert first.status == Status.CREATED
    assert second.status == Status.CREATED
    assert sum(1 for cmd in fr.commands if cmd[2] == "export") == 2


def test_export_gcs_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on("gcloud", "firestore", "export", returncode=1, stderr="Bucket does not exist")
        result = fs.export_gcs(fs.ExportGcs(database="app-db", bucket="demo-proj1-exports"), CTX)
    assert result.status == Status.FAILED


def test_export_gcs_bad_bucket_rejected():
    with fake_runner(strict=True) as fr:
        result = fs.export_gcs(fs.ExportGcs(database="app-db", bucket="Bad_Bucket"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_delete_db_success_exact_commands():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on("gcloud", "firestore", "databases", "delete", returncode=0)

        def gone_after_delete(args, stdin, timeout, env):
            if args[3] == "delete":
                fr.on("gcloud", "firestore", "databases", "describe", returncode=1, stderr=_not_found())
            return fr(args, stdin, timeout, env)

        runner.set_backend(gone_after_delete)
        result = fs.delete_db(fs.DeleteDb(database="app-db"), CTX)
    assert result.status == Status.DELETED
    assert fr.commands[1] == [
        "gcloud",
        "firestore",
        "databases",
        "delete",
        "--database=app-db",
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_delete_db_already_absent():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", returncode=1, stderr=_not_found())
        result = fs.delete_db(fs.DeleteDb(database="(default)"), CTX)
    assert result.status == Status.DELETED
    assert len(fr.commands) == 1


def test_delete_db_failure_protection():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout=_describe_ok())
        fr.on(
            "gcloud",
            "firestore",
            "databases",
            "delete",
            returncode=1,
            stderr="FAILED_PRECONDITION: delete protection is enabled",
        )
        result = fs.delete_db(fs.DeleteDb(database="app-db"), CTX)
    assert result.status == Status.FAILED
    assert "delete protection" in result.message


def test_delete_db_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = fs.delete_db(fs.DeleteDb(database="APP_DB"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []
