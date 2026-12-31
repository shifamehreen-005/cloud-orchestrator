"""python scripts/cleanup.py without a prefix: only what this tool made, and only after a yes."""

import json
from datetime import datetime, timezone

import pytest

from orchestrator_core import ledger, terminal
from orchestrator_core.testing import fake_runner
from scripts import cleanup


@pytest.fixture(autouse=True)
def one_bucket(monkeypatch):
    monkeypatch.setattr(terminal, "own_language", lambda: "en")
    ledger.default_path().unlink(missing_ok=True)
    now = datetime.now(timezone.utc)
    ledger.saved().add(ledger.Piece(
        "id1", "storage.create_bucket", "demo-photos", "demo-project", "us-central1", {"bucket": "demo-photos"}, "free",
        now.timestamp(), now.timestamp()))
    with fake_runner() as fr:
        fr.on("gcloud", "storage", "buckets", "describe", stdout=json.dumps({"creation_time": now.strftime("%Y-%m-%dT%H:%M:%S+0000")}))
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
    one_bucket.on("gcloud", "storage", "buckets", "describe", returncode=1, stderr="not found: 404")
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
    assert cleanup.run_cleanup(["--prefix", "demo", "--project", "demo-proj-1"], prompt=lambda _m: typed) == 0
    out = capsys.readouterr().out
    assert "demo-files" in out and "keep-me" not in out
    assert "may include things this tool did not make" in out
    assert len(deletes(one_bucket)) == removed


def test_there_is_no_way_to_skip_the_question(one_bucket):
    with pytest.raises(SystemExit):
        cleanup.run_cleanup(["--prefix", "demo", "--project", "demo-proj-1", "--yes"], prompt=lambda _m: "demo")
    assert deletes(one_bucket) == []
