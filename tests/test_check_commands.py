"""The check that finds a gcloud or bq command that does not exist."""

import pytest

from orchestrator_core import runner
from scripts import check_commands
from scripts.check_commands import Installed, Watch, bq_flags

GCLOUD = ('# lists\nTREE = {"commands": {"pubsub": {"commands": {"topics": {"commands": {"create": {"commands": {}, "flags": '
          '{"--labels": "value", "--deletion-protection": "bool"}}}, "flags": {}}}, "flags": {}}}, "flags": {"--project": "value", "--quiet": "bool"}}\n')


@pytest.fixture
def known(tmp_path):
    (tmp_path / "data" / "cli").mkdir(parents=True)
    (tmp_path / "data" / "cli" / "gcloud_completions.py").write_text(GCLOUD, encoding="utf-8")
    (tmp_path / "data" / "cli" / "bq.json").write_text('{"commands": {"mk": {}}, "flags": {"--project_id": {}}}', encoding="utf-8")
    return Installed(tmp_path)


@pytest.mark.parametrize("command, said", [
    ("gcloud pubsub topics create a --labels=b=c --project=p --quiet", ""),
    ("gcloud pubsub topics create a --no-deletion-protection", ""),
    ("gcloud pubsub topic create a", "there is no `gcloud pubsub topic`"),
    ("gcloud monitoring policies create", "there is no `gcloud monitoring`"),
    ("gcloud pubsub topics --quiet", "is a group"),
    ("gcloud pubsub topics create a --label=b", "has no --label"),
    ("bq --project_id=p mk a", ""),
    ("bq --project=p mk a", "has no --project"),
    ("bq --project_id=p make a", "there is no `bq make`"),
    ("helm upgrade x", ""),
])
def test_a_made_up_command_or_flag_is_found(known, command, said):
    problem = known.problem(command.split())
    assert said in problem and bool(problem) is bool(said)


def test_the_flags_of_bq_are_read_from_its_help():
    assert bq_flags("  -d,--[no]dataset: Remove it.\n  --label: A label") == {"-d", "--dataset", "--nodataset", "--label"}


def test_our_own_made_up_command_is_heard_and_a_tests_own_is_not(known, monkeypatch):
    monkeypatch.setattr(check_commands, "newest", lambda: known)
    watch = Watch()
    hear = watch._hearing(lambda *a: runner.RunResult(a[0], 0, "", ""))
    hear(["gcloud", "made", "up"], None, 1, None)
    assert watch.wrong == []
    monkeypatch.setattr(check_commands, "_ours", lambda: True)
    hear(["gcloud", "made", "up"], None, 1, None)
    assert watch.wrong == ["there is no `gcloud made`"] and watch.commands == {("gcloud", "made", "up")}


@pytest.mark.skipif(check_commands.newest() is None, reason="gcloud is not installed")
def test_the_installed_gcloud_is_really_asked():
    real = check_commands.newest()
    assert real.problem(["gcloud", "pubsub", "topics", "create", "a", "--labels=a=b", "--project=p"]) == ""
    assert "there is no" in real.problem(["gcloud", "pubsub", "topics", "invent", "a"])
