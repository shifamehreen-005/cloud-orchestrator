"""What goes on the list of pieces this session made, and what never does."""

import json
import time

import pytest

from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan
from orchestrator_core import ledger
from orchestrator_core.services import cloud_sql
from orchestrator_core.testing import fake_runner

PROJECT = "demo-project"
PASSWORD = "DummyPass-123"


def step(id, action, **params):
    return {"id": id, "action": action, "params": params, "depends_on": []}


def build(*steps, book=None, cloud=None, typed=None, **plan):
    book = book if book is not None else ledger.Ledger()
    with fake_runner() as fr, ledger.using(book):
        (cloud or (lambda _fr: None))(fr)
        plan = {"project": PROJECT, "region": "us-central1", "create_resources": True, "steps": list(steps), **plan}
        summary = execute_plan(plan, approved=[s["id"] for s in steps], typed=typed or {})
    return book, summary


def names(book):
    return [(p.action, p.name) for p in book.pieces]


BUCKET = step("s1", "storage.create_bucket", bucket="demo-photos")
TOPIC = step("s2", "pubsub.create_topic", topic="demo-found")


def test_a_piece_we_made_is_listed_with_what_is_needed_to_find_it_again():
    before = time.time()
    book, _ = build(BUCKET, TOPIC)
    assert names(book) == [("storage.create_bucket", "demo-photos"), ("pubsub.create_topic", "demo-found")]
    piece = book.pieces[0]
    assert (piece.project, piece.region, piece.where, piece.cost) == (PROJECT, "us-central1", {"bucket": "demo-photos"}, "free")
    assert before <= piece.started <= piece.made <= time.time()


def bucket_is_there(fr):
    fr.on("gcloud", "storage", "buckets", "create", returncode=1, stderr="HTTPError 409: already own this bucket")
    fr.on("gcloud", "storage", "buckets", "list", stdout=json.dumps([{"name": "demo-photos"}]))
    fr.on("gcloud", "storage", "buckets", "describe", stdout=json.dumps({"name": "demo-photos", "location": "US-CENTRAL1"}))


def bucket_fails(fr):
    fr.on("gcloud", "storage", "buckets", "create", returncode=1, stderr="PERMISSION_DENIED")


@pytest.mark.parametrize("cloud", [bucket_is_there, bucket_fails])
def test_already_there_and_failed_are_never_listed(cloud):
    book, _ = build(BUCKET, cloud=cloud)
    assert book.pieces == []


def test_dry_run_and_skipped_are_never_listed(monkeypatch):
    book, _ = build(BUCKET, create_resources=False)
    assert book.pieces == []
    blocked = {**TOPIC, "depends_on": ["s1"]}
    assert build(BUCKET, blocked, cloud=bucket_fails)[0].pieces == []
    monkeypatch.setenv("DRY_RUN", "1")
    assert build(BUCKET)[0].pieces == []


def test_a_change_to_something_is_not_a_new_piece():
    book, _ = build(step("s1", "storage.set_lifecycle_rule", bucket="demo-photos", expire_after_days=3),
                    step("s2", "pubsub.publish", topic="demo-found", message="hi"))
    assert book.pieces == []


def test_a_delete_in_the_chat_takes_the_piece_off_the_list():
    book, _ = build(BUCKET, TOPIC)
    build(step("s1", "storage.delete_bucket", bucket="demo-photos"), book=book)
    assert names(book) == [("pubsub.create_topic", "demo-found")]


def test_a_delete_that_fails_leaves_the_piece_on_the_list():
    book, _ = build(BUCKET)
    build(step("s1", "storage.delete_bucket", bucket="demo-photos"), book=book,
          cloud=lambda fr: fr.on("gcloud", "storage", returncode=1, stderr="409 not empty"))
    assert len(book.pieces) == 1


SERVER = step("s1", "cloud_sql.create_instance", instance="demo-sql", database_version="MYSQL_8_0")
DATABASE = {**step("s2", "cloud_sql.create_database", instance="demo-sql", database="demo_shop"), "depends_on": ["s1"]}


def no_sql_yet(fr):
    fr.on("gcloud", "sql", "instances", "describe", returncode=1, stderr="HTTPError 404: The Cloud SQL instance does not exist.")
    fr.on("gcloud", "sql", "databases", "describe", returncode=1, stderr="HTTPError 404: not found")


@pytest.fixture
def sql_admin():
    class Done:
        def __getattr__(self, _name):
            return lambda *a, **k: self

        def execute(self):
            return {"status": "DONE", "name": "op"}

    cloud_sql.set_sqladmin_factory(Done)
    yield
    cloud_sql.set_sqladmin_factory(None)


def test_deleting_a_server_takes_its_databases_off_too(sql_admin):
    book, _ = build(SERVER, DATABASE, cloud=no_sql_yet, typed={"s1": {"root_password": PASSWORD}})
    assert names(book) == [("cloud_sql.create_instance", "demo-sql"), ("cloud_sql.create_database", "demo_shop")]
    build(step("s1", "cloud_sql.delete_instance", instance="demo-sql"), book=book)
    assert book.pieces == []


def test_a_server_whose_password_was_not_set_is_running_so_it_is_listed():
    class broken:
        def __getattr__(self, _name):
            return lambda *a, **k: self

        def execute(self):
            raise RuntimeError("no")

    cloud_sql.set_sqladmin_factory(broken)
    try:
        book, summary = build(SERVER, cloud=no_sql_yet, typed={"s1": {"root_password": PASSWORD}})
    finally:
        cloud_sql.set_sqladmin_factory(None)
    assert summary["results"][0]["status"] == "failed"
    assert names(book) == [("cloud_sql.create_instance", "demo-sql")]


# --- the saved file ---


def test_the_file_holds_names_and_no_secret(tmp_path, sql_admin):
    path = tmp_path / "deep" / "pieces.json"
    secret = step("s3", "secret_manager.create_secret", secret_id="demo-key")
    book, _ = build(SERVER, secret, book=ledger.Ledger(path),
                    cloud=lambda fr: (no_sql_yet(fr), fr.on("gcloud", "secrets", "describe", returncode=1, stderr="NOT_FOUND")),
                    typed={"s1": {"root_password": PASSWORD}, "s3": {"value": "PLANTED-value-9"}})
    assert len(book.pieces) == 2
    text = path.read_text(encoding="utf-8")
    assert "demo-sql" in text and "demo-key" in text
    assert PASSWORD not in text and "PLANTED" not in text and "password" not in text.lower()


def test_a_later_day_finds_the_pieces_and_two_sessions_share_the_file(tmp_path):
    path = tmp_path / "pieces.json"
    build(BUCKET, book=ledger.Ledger(path))
    second, _ = build(TOPIC, book=ledger.Ledger(path))
    assert names(second) == [("pubsub.create_topic", "demo-found")]  # Only its own.
    saved = ledger.saved(path)
    assert names(saved) == [("storage.create_bucket", "demo-photos"), ("pubsub.create_topic", "demo-found")]
    saved.drop([saved.pieces[0].id])
    assert names(ledger.saved(path)) == [("pubsub.create_topic", "demo-found")]


def test_a_broken_file_is_set_aside_and_never_stops_a_build(tmp_path):
    path = tmp_path / "pieces.json"
    path.write_text("{ not json", encoding="utf-8")
    with pytest.raises(ledger.Unreadable):
        ledger.saved(path)
    build(BUCKET, book=ledger.Ledger(path))
    assert len(ledger.saved(path).pieces) == 1
    assert [p for p in tmp_path.iterdir() if "broken" in p.name]  # Kept, so its names are not lost.


def test_a_file_that_cannot_be_written_never_stops_a_build(tmp_path):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    book, summary = build(BUCKET, book=ledger.Ledger(tmp_path / "file" / "pieces.json"))
    assert summary["success"] and len(book.pieces) == 1


def test_online_nothing_is_saved(monkeypatch):
    monkeypatch.setenv("PUBLIC", "1")
    assert ledger.default_path() is None


def test_the_real_file_is_ignored_by_git():
    ignored = (ledger.REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ledger.FOLDER + "/" in ignored
    assert ledger.FOLDER + "/" in (ledger.REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()


def test_the_list_mark_changes_with_the_list():
    book, _ = build(BUCKET, TOPIC)
    both = ledger.list_hash(book.pieces)
    assert both == ledger.list_hash(reversed(book.pieces))
    assert both != ledger.list_hash(book.pieces[:1])
    again, _ = build(BUCKET, TOPIC)
    assert both != ledger.list_hash(again.pieces)  # The same names, made at another time.
