"""A step can fail after Google made the piece. It costs money, so nobody may say that nothing was built."""

import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan
from orchestrator_core import built, clean_up, ledger, runner
from orchestrator_core.services import cloud_sql
from orchestrator_core.testing import fake_runner
from test_web_ui import scripted_server, yes_to

PASSWORD = "DummyPass-123"
SERVER = {"id": "s1", "action": "cloud_sql.create_instance", "params": {"instance": "demo-sql"}, "depends_on": []}
NOT_THERE = "HTTPError 404: The Cloud SQL instance does not exist."
MAKE = ["gcloud", "sql", "instances", "create"]
LOOK = ["gcloud", "sql", "instances", "describe"]


def stamp(minutes=0):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Google:
    """Has no server until ours is asked for. `ends` is how our create command ends."""

    def __init__(self, fr, ends="ok", made=True, first=NOT_THERE):
        self.fr, self.ends, self.made, self.first = fr, ends, made, first
        self.there = None
        Admin.google = self

    def __call__(self, args, stdin, timeout, env):
        answer = self.fr(args, stdin, timeout, env)
        if args[:4] == MAKE:
            if self.made:
                self.there = {"name": "demo-sql", "createTime": stamp()}
            if self.ends == "timeout":
                raise subprocess.TimeoutExpired(args, timeout)
            return answer if self.ends == "ok" else runner.RunResult(args, 1, "", self.ends)
        if args[:4] == LOOK:
            return runner.RunResult(args, 0, json.dumps(self.there), "") if self.there else runner.RunResult(args, 1, "", self.first)
        if args[:4] == ["gcloud", "sql", "instances", "delete"]:
            self.there = None
        return answer


class Admin:
    """Google's Admin API. It labels a server, and it refuses the password."""

    asked = google = None

    def __getattr__(self, name):
        def call(**more):
            self.asked = name
            if name == "patch":
                Admin.google.there["settings"] = more["body"]["settings"]
            return self
        return call

    def execute(self):
        if self.asked == "update":
            raise RuntimeError("the password was refused")
        return {"status": "DONE"}


@pytest.fixture(autouse=True)
def admin():
    cloud_sql.set_sqladmin_factory(Admin)
    yield
    cloud_sql.set_sqladmin_factory(None)


def run(google, step=SERVER, typed=None):
    runner.set_backend(google)
    book = ledger.Ledger()
    plan = {"project": "demo-project", "region": "us-central1", "create_resources": True, "steps": [step]}
    with ledger.using(book):
        summary = execute_plan(plan, approved=["s1"], typed=typed or {"s1": {"root_password": PASSWORD}})
    return book, summary["results"][0]


def deletes(fr):
    return [c for c in fr.commands if "delete" in c]


@pytest.mark.parametrize("ends, left, ours", [
    ("ok", "partly", True),  # Made and marked, and then the password was refused.
    # gcloud can't mark a server while it makes it. So when the create is cut off, nothing proves it is ours.
    ("timeout", "unsure", False),
    ("ERROR: Operation is taking longer than expected. The connection timed out.", "unsure", False),
    ("ERROR: (gcloud.sql.instances.create) [INTERNAL_ERROR] Failed to create subnetwork.", "unsure", False),
])
def test_a_paid_server_that_exists_is_listed_said_and_only_removed_when_it_is_ours(ends, left, ours):
    with fake_runner() as fr:
        book, result = run(Google(fr, ends))
        assert result["status"] == "failed" and built.outcome(result) == left and result["resource"] == "demo-sql"
        [row] = clean_up.standing(book)
        assert (row["name"], row["cost"], row["can_remove"], row["left"]) == ("demo-sql", "paid", ours, left)
        assert ("Partly set up" if left == "partly" else "Not sure") in row["note"]
        line = built.line(built.after([], [result]))
        assert "nothing yet" not in line and "demo-sql" in line and "cost money" in line
        assert ("partly set up" if left == "partly" else "not sure") in line
        assert "nada todavía" not in (es := built.line(built.after([], [result]), "es")) and "costar dinero" in es
        assert ("Check this one yourself" in row["note"] and "cost money" in row["warning"]) is not ours
        assert [r.outcome for r in clean_up.clean_up(book, [row["id"]])] == ["removed" if ours else "by_hand"]
        assert len(deletes(fr)) == int(ours) and len(book.pieces) == int(not ours)


def test_a_create_google_refused_is_not_listed():
    with fake_runner() as fr:
        book, result = run(Google(fr, "ERROR: (gcloud.sql.instances.create) HTTPError 403: not allowed.", made=False))
    assert book.pieces == [] and built.outcome(result) == ""
    assert "nothing yet" in built.line(built.after([], [result]))


def test_a_server_that_was_there_before_is_never_ours():
    with fake_runner() as fr:
        google = Google(fr, "timeout")
        google.there = {"name": "demo-sql", "createTime": stamp(-9999)}
        assert run(google)[0].pieces == []
        # Our look before could not tell, so the create may have met someone else's server.
        google = Google(fr, "timeout", made=False)
        book, _ = run(google)
        google.there = {"name": "demo-sql", "createTime": stamp(-9999)}
        assert [r.outcome for r in clean_up.clean_up(book, [book.pieces[0].id])] == ["by_hand"]
    assert deletes(fr) == []


def test_without_proof_it_was_not_there_before_it_is_left_alone():
    """The bucket command does not look first. A bucket made a minute earlier could be the user's own."""
    step = {"id": "s1", "action": "storage.create_bucket", "params": {"bucket": "demo-photos"}, "depends_on": []}
    with fake_runner() as fr:
        fr.on("gcloud", "storage", "buckets", "describe", stdout=json.dumps({"name": "demo-photos", "creation_time": stamp()}))

        def google(args, stdin, timeout, env):
            if args[:4] == ["gcloud", "storage", "buckets", "create"]:
                raise subprocess.TimeoutExpired(args, timeout)
            return fr(args, stdin, timeout, env)

        book, result = run(google, step)
        assert built.outcome(result) == "unsure"
        [done] = clean_up.clean_up(book, [book.pieces[0].id])
        assert done.outcome == "by_hand" and "can't prove that I made it" in done.message
        fr.on("gcloud", "storage", "buckets", "describe", returncode=1, stderr="ERROR: (gcloud.storage.buckets.describe) gs://demo-photos not found: 404.")
        assert [r.outcome for r in clean_up.clean_up(book, [book.pieces[0].id])] == ["gone"]
    assert deletes(fr) == [] and book.pieces == []


def test_an_endpoint_whose_model_did_not_load_can_be_removed():
    step = {"id": "s1", "action": "vertex.deploy_endpoint", "depends_on": [], "params": {
        "endpoint": "demo-end", "model_display_name": "demo-model", "artifact_uri": "gs://demo-files/model"}}
    with fake_runner() as fr:
        fr.on("gcloud", "ai", "models", "list", stdout="[]")
        fr.on("gcloud", "ai", "endpoints", "list", stdout="[]")
        fr.on("gcloud", "ai", "models", "upload", stdout=json.dumps({"name": "projects/1/locations/us-central1/models/77"}))
        fr.on("gcloud", "ai", "endpoints", "create", stdout=json.dumps({"name": "projects/1/locations/us-central1/endpoints/88"}))

        def google(args, stdin, timeout, env):
            if "deploy-model" in args:
                raise subprocess.TimeoutExpired(args, timeout)
            return fr(args, stdin, timeout, env)

        book, result = run(google, step)
    assert built.outcome(result) == "partly"
    assert [(p.action, p.left, p.where.get("endpoint", p.where.get("model"))) for p in book.pieces] == [
        ("vertex.upload_model", "partly", "77"), ("vertex.deploy_endpoint", "partly", "88"), ("vertex.deploy_model", "unsure", "88")]


def test_a_job_that_may_have_started_is_not_forgotten():
    from orchestrator_core.services import vertex

    class Client:
        class BatchPredictionJob:
            list = staticmethod(lambda **k: [])

            @staticmethod
            def create(**_k):
                raise RuntimeError("503 the service is unavailable")

        init = staticmethod(lambda **k: None)

    step = {"id": "s1", "action": "vertex.batch_predict", "depends_on": [], "params": {
        "job_name": "demo-job", "model": "77", "input_uri": "gs://demo-files/in.jsonl", "output_uri": "gs://demo-files/out"}}
    vertex._batch_factory = Client
    try:
        with fake_runner() as fr:
            fr.on("gcloud", "ai", "models", "describe", stdout=json.dumps({"name": "projects/1/locations/us-central1/models/77"}))
            fr.on("gcloud", "ai", "models", "list", stdout=json.dumps([{"name": "projects/1/locations/us-central1/models/77", "displayName": "77"}]))
            book, result = run(fr, step)
    finally:
        vertex._batch_factory = None
    assert built.outcome(result) == "unsure", result
    assert clean_up.standing(book)[0]["can_remove"] is False


# --- the Google login the password needs ---


def test_no_server_is_made_without_the_login_its_password_needs():
    def no_login():
        raise RuntimeError("Your default credentials were not found.")

    cloud_sql.set_sqladmin_factory(no_login)
    with fake_runner() as fr:
        book, result = run(Google(fr))
    assert not [c for c in fr.commands if c[:4] == MAKE] and book.pieces == []
    assert result["status"] == "failed"
    assert "gcloud auth application-default login" in result["message"] and "The server was not made" in result["message"]


def test_the_login_is_really_used_before_it_counts(monkeypatch):
    """A login that Google no longer accepts still loads from the file, so one real read is made."""
    import google.auth
    import googleapiclient.discovery

    asked = []

    class Service:
        def __getattr__(self, name):
            asked.append(name)
            return lambda **k: self

    monkeypatch.setattr(google.auth, "default", lambda **k: (object(), "demo-project"))
    monkeypatch.setattr(googleapiclient.discovery, "build", lambda *a, **k: Service())
    cloud_sql.set_sqladmin_factory(None)
    cloud_sql._ready_admin("demo-project")
    assert asked == ["instances", "list", "execute"]


# --- in the chat and on the page ---


def test_the_chat_and_the_page_both_say_it_is_there(monkeypatch):
    with fake_runner() as fr:
        _happy_cloud(fr)
        google = Google(fr)
        runner.set_backend(google)
        with TestClient(scripted_server(monkeypatch, [{"kind": "plan", "steps": [SERVER]}])) as page:
            runner.set_backend(google)
            shown = page.post("/api/chat", json={"message": "a database server"}).json()
            snap = page.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"root_password": PASSWORD}}}).json()
            assert "partly set up" in snap["reply"].lower()
            assert [(p["name"], p["left"]) for p in snap["standing"]] == [("demo-sql", "partly")]
            assert [r["outcome"] for r in snap["results"]] == ["partly"]
            asked = page.post("/api/chat", json={"message": "what did you build?"}).json()["reply"]
            assert "nothing yet" not in asked and "demo-sql" in asked and "cost money" in asked
            now = page.get("/api/snapshot").json()
            answer = page.post("/api/cleanup", json={"ids": [now["standing"][0]["id"]], "confirm": True, "list_hash": now["standing_hash"]}).json()
            assert [r["outcome"] for r in answer["results"]] == ["removed"] and answer["standing"] == []
            assert "Removed: `demo-sql`" in page.post("/api/chat", json={"message": "what did you build?"}).json()["reply"]
