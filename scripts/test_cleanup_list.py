"""python scripts/cleanup.py without a prefix: only what this tool made, and only after a yes."""

import json

import pytest

from orchestrator_core import ledger, terminal
from orchestrator_core.testing import fake_runner
from scripts import cleanup


@pytest.fixture(autouse=True)
def one_bucket(monkeypatch):
    monkeypatch.setattr(terminal, "own_language", lambda: "en")
    ledger.default_path().unlink(missing_ok=True)
    ledger.saved().add(ledger.Piece(
        "id1", "storage.create_bucket", "demo-photos", "demo-project", "us-central1", {"bucket": "demo-photos"}, "free",
        1.0, 2.0, proof={"mark": "ab12"}))
    with fake_runner() as fr:
        fr.on("gcloud", "storage", "buckets", "describe", stdout=json.dumps({"labels": {"cloud-orchestrator-id": "ab12"}}))
        yield fr
    ledger.default_path().unlink(missing_ok=True)


def deletes(fr):
    return [c for c in fr.commands if {"delete", "rm"} & set(c)]


@pytest.mark.parametrize("answer", ["", "no", "y", "demo-photos"])
def test_without_a_yes_nothing_is_removed(one_bucket, capsys, answer):
    assert cleanup.run_cleanup([], prompt=lambda _m: answer) == 0
    out = capsys.readouterr().out
    assert "demo-photos" in out and "Nothing was removed." in out
    assert one_bucket.commands == [] and len(ledger.saved().pieces) == 1


def test_no_answer_at_all_is_a_no(one_bucket):
    def closed(_message):
        raise EOFError

    assert cleanup.run_cleanup([], prompt=closed) == 0 and deletes(one_bucket) == []


def test_a_yes_removes_the_list_and_reports_each_piece(one_bucket, capsys):
    assert cleanup.run_cleanup([], prompt=lambda _m: "yes") == 1  # The fake cloud still shows it, so it is not called gone.
    out = capsys.readouterr().out
    assert len(deletes(one_bucket)) == 1 and "gs://demo-photos" in deletes(one_bucket)[0]
    assert "Asked Google to remove it" in out and "https://console.cloud.google.com/" in out
    one_bucket.on("gcloud", "storage", "buckets", "describe", returncode=1, stderr="ERROR: (gcloud.storage.buckets.describe) gs://demo-photos not found: 404.")
    assert cleanup.run_cleanup([], prompt=lambda _m: "yes") == 0
    assert ledger.saved().pieces == []
    assert cleanup.run_cleanup([], prompt=lambda _m: "yes") == 0
    assert "nothing to remove" in capsys.readouterr().out.lower()


def test_only_listing_asks_nothing(one_bucket, capsys):
    assert cleanup.run_cleanup(["--list-only"], prompt=lambda _m: pytest.fail("asked")) == 0
    assert "demo-photos" in capsys.readouterr().out and one_bucket.commands == []


def test_a_damaged_list_is_said(capsys):
    ledger.default_path().write_text("{", encoding="utf-8")
    assert cleanup.run_cleanup([], prompt=lambda _m: "yes") == 1
    assert "couldn't read" in capsys.readouterr().out


# --- the old way, by prefix ---


@pytest.mark.parametrize("typed, removed", [("demo", 1), ("yes", 0), ("y", 0), ("dem", 0), ("", 0)])
def test_a_prefix_shows_the_list_warns_and_must_be_typed_again(one_bucket, capsys, typed, removed):
    one_bucket.on("gcloud", "storage", "buckets", "list", stdout=json.dumps([{"name": "demo-files"}, {"name": "keep-me"}]))
    assert cleanup.run_cleanup(["--prefix", "demo", "--project", "demo-proj-1"], prompt=lambda _m: typed) == removed  # The fake cloud still lists it.
    out = capsys.readouterr().out
    assert "demo-files" in out and "keep-me" not in out
    assert "may include things this tool did not make" in out
    assert len(deletes(one_bucket)) == removed


def test_there_is_no_way_to_skip_the_question(one_bucket):
    with pytest.raises(SystemExit):
        cleanup.run_cleanup(["--prefix", "demo", "--project", "demo-proj-1", "--yes"], prompt=lambda _m: "demo")
    assert deletes(one_bucket) == []


# --- what could not be listed, and what is only asked for ---

SIGNED_OUT = "ERROR: (gcloud.x.list) You do not currently have an active account selected."
DENIED = "ERROR: (gcloud.sql.instances.list) PERMISSION_DENIED: The caller does not have permission"
OFF = "ERROR: (gcloud.dataproc.batches.list) PERMISSION_DENIED: Cloud Dataproc API has not been used in project demo-proj-1 before or it is disabled."
BY_PREFIX = ["--prefix", "demo", "--project", "demo-proj-1"]


def lists(fr, **more):
    """Every listing works and is empty, unless it is said here."""
    fr.on("gcloud", stdout="[]").on("bq", stdout="[]")


def test_signed_out_is_said_and_never_called_empty(one_bucket, capsys):
    one_bucket.on("gcloud", returncode=1, stderr=SIGNED_OUT).on("bq", returncode=1, stdout=SIGNED_OUT)
    assert cleanup.run_cleanup(BY_PREFIX, prompt=lambda _m: "demo") == 1
    out = capsys.readouterr().out
    assert "signed out" in out and "gcloud auth login" in out and "No resources matched" not in out


@pytest.mark.parametrize("group, said", [(("sql", "instances"), DENIED), (("secrets",), "ERROR: gcloud crashed (SSLError): EOF"), (("run", "services"), None)])
def test_one_listing_that_failed_is_named(one_bucket, capsys, group, said):
    lists(one_bucket)
    one_bucket.on("gcloud", *group, "list", returncode=1 if said else 0, stderr=said or "", stdout="" if said else "not json")
    assert cleanup.run_cleanup([*BY_PREFIX, "--list-only"], prompt=lambda _m: "") == 1
    out = capsys.readouterr().out
    assert " ".join(group) in out and "couldn't" in out and "No resources matched" not in out


def test_a_service_that_is_off_is_named_and_is_no_error(one_bucket, capsys):
    lists(one_bucket)
    one_bucket.on("gcloud", "dataproc", "batches", "list", returncode=1, stderr=OFF)
    assert cleanup.run_cleanup([*BY_PREFIX, "--list-only"], prompt=lambda _m: "") == 0
    out = capsys.readouterr().out
    assert "dataproc batches" in out and "turned off" in out and "No resources matched" not in out


def test_only_when_every_listing_worked_nothing_matched(one_bucket, capsys):
    lists(one_bucket)
    assert cleanup.run_cleanup(BY_PREFIX, prompt=lambda _m: "") == 0
    assert "No resources matched that prefix." in capsys.readouterr().out


def test_removed_is_only_said_after_another_look(one_bucket, capsys):
    from orchestrator_core import runner

    lists(one_bucket)
    one_bucket.on("gcloud", "storage", "buckets", "list", stdout='[{"name": "demo-files"}]')
    one_bucket.on("gcloud", "dataflow", "jobs", "list", stdout='[{"name": "demo-job", "id": "j1"}]')

    def google(args, *rest):
        if args[:3] == ["gcloud", "storage", "rm"]:
            one_bucket.on("gcloud", "storage", "buckets", "list", stdout="[]")
        return one_bucket(args, *rest)

    runner.set_backend(google)
    assert cleanup.run_cleanup(BY_PREFIX, prompt=lambda _m: "demo") == 1
    out = capsys.readouterr().out
    assert "deleted bucket demo-files" in out
    assert "deleted dataflow_job" not in out and "asked Google to remove dataflow_job demo-job" in out


def test_when_the_second_look_fails_it_does_not_say_deleted(one_bucket, capsys):
    from orchestrator_core import runner

    lists(one_bucket)
    one_bucket.on("gcloud", "storage", "buckets", "list", stdout='[{"name": "demo-files"}]')

    def google(args, *rest):
        if args[:3] == ["gcloud", "storage", "rm"]:
            one_bucket.on("gcloud", "storage", "buckets", "list", returncode=1, stderr=DENIED)
        return one_bucket(args, *rest)

    runner.set_backend(google)
    assert cleanup.run_cleanup(BY_PREFIX, prompt=lambda _m: "demo") == 1
    out = capsys.readouterr().out
    assert "deleted bucket" not in out and "couldn't check" in out


# --- pieces nobody is sure of ---


@pytest.mark.parametrize("word, left", [("gone", 0), ("yes", 1), ("", 1), ("no", 1)])
def test_it_asks_about_a_piece_nobody_can_see_and_only_gone_takes_it_off(one_bucket, capsys, word, left):
    ledger.saved().drop(["id1"])
    ledger.saved().add(ledger.Piece("id2", "cloud_sql.create_instance", "demo-sql", "demo-project", "us-central1",
                                    {"instance": "demo-sql"}, "paid", 1.0, 2.0, left="unsure"))
    one_bucket.on("gcloud", "sql", "instances", "describe", returncode=1, stderr="ERROR: (gcloud.x) HTTPError 404: it does not exist")
    answers = iter(["yes", word])
    assert cleanup.run_cleanup([], prompt=lambda _m: next(answers)) == left
    out = capsys.readouterr().out
    assert "Not sure" in out and "cost money" in out and "https://console.cloud.google.com/" in out
    assert len(ledger.saved().pieces) == left and deletes(one_bucket) == []
