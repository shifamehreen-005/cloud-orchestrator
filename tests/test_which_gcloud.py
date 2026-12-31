"""Which gcloud and bq are used when a computer has more than one, or one that does not start."""

import json
import os
import sys

import pytest

from cloud_orchestrator.agents.guard_agent.tools.check import check_plan
from orchestrator_core import ledger, runner
from orchestrator_core.registry import RunContext, get
from orchestrator_core.testing import fake_runner
from scripts import cleanup

SCRIPTS = {"gcloud": "lib/gcloud.py", "bq": "bin/bootstrapping/bq.py"}


def install(root, version, broken=()):
    """A small Cloud SDK. Its tools say which one they are, or crash."""
    (root / "bin" / "bootstrapping").mkdir(parents=True)
    (root / "lib").mkdir()
    (root / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    for name, script in SCRIPTS.items():
        code = "raise PermissionError('no')\n" if name in broken else f"print('{name} {version}')\n"
        (root / script).write_text(code, encoding="utf-8")
        (root / "bin" / f"{name}.cmd").write_text("@echo off\r\n", encoding="utf-8")
        launcher = root / "bin" / name
        launcher.write_text(f'#!/bin/sh\nexec "$CLOUDSDK_PYTHON" "{(root / script).as_posix()}" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    return str(root / "bin")


@pytest.fixture
def on_path(monkeypatch):
    monkeypatch.setenv("CLOUDSDK_PYTHON", sys.executable)

    def use(*folders):
        monkeypatch.setenv("PATH", os.pathsep.join(folders))
    return use


def says(name):
    return runner.run([name, "version"], timeout=60).stdout.strip()


def test_the_newest_one_that_starts_is_used(tmp_path, on_path):
    on_path(install(tmp_path / "old", "526.0.1"), install(tmp_path / "new", "566.0.0"))
    assert (says("gcloud"), says("bq")) == ("gcloud 566.0.0", "bq 566.0.0")
    assert "2 copies of gcloud" in runner.tool_choice("gcloud") and "566.0.0" in runner.tool_choice("gcloud") and str(tmp_path / "new") in runner.tool_choice("gcloud")


def test_one_that_crashes_is_passed_over(tmp_path, on_path):
    on_path(install(tmp_path / "old", "526.0.1"), install(tmp_path / "new", "566.0.0", broken=["bq"]))
    assert (says("gcloud"), says("bq")) == ("gcloud 566.0.0", "bq 526.0.1")
    assert runner.tool_problem("bq") == ""


def test_the_same_folder_twice_is_one_install_and_nothing_is_said(tmp_path, on_path):
    folder = install(tmp_path / "one", "566.0.0")
    on_path(folder, folder, str(tmp_path / "not-there"), "")
    assert says("gcloud") == "gcloud 566.0.0" and runner.tool_choice("gcloud") == "" and runner.tool_problem("gcloud") == ""


@pytest.mark.parametrize("copies", [1, 2])
def test_when_none_starts_it_says_so_in_plain_words(tmp_path, on_path, copies):
    on_path(*(install(tmp_path / f"n{i}", f"{500 + i}.0.0", broken=["bq"]) for i in range(copies)))
    said = runner.tool_problem("bq")
    assert "doesn't start" in said or "starts" in said
    assert "https://cloud.google.com/sdk/docs/install" in said and "Traceback" not in said
    if copies == 2:
        with pytest.raises(FileNotFoundError, match="starts"):
            runner.run(["bq", "version"], timeout=60)


def test_when_there_is_none_at_all(tmp_path, on_path):
    on_path(str(tmp_path))
    assert "not on this computer" in runner.tool_problem("gcloud")
    with pytest.raises(FileNotFoundError):
        runner.run(["gcloud", "version"])


def test_a_pretend_google_has_no_installs():
    with fake_runner():
        assert runner.tool("gcloud") is None and runner.tool_problem("gcloud") == "" == runner.tool_choice("gcloud")


# --- said before the yes ---


def plan(*actions):
    return {"project": "demo-project", "region": "us-central1", "create_resources": True,
            "steps": [{"id": f"s{i}", "action": a, "params": p, "depends_on": []} for i, (a, p) in enumerate(actions)]}


DATASET = ("bigquery.create_dataset", {"dataset": "demo_data"})
TOPIC = ("pubsub.create_topic", {"topic": "demo-found"})
ALERT = ("monitoring.create_alert", {"display_name": "Demo alert", "topic": "demo-found"})
NO_ALERT = ("monitoring.delete_alert", {"policy": "12"})


@pytest.fixture
def tools(monkeypatch):
    """What is installed, by name. The rest of Google is a fake that is all fine."""
    have = {}
    monkeypatch.setattr(runner, "tool", have.get)
    with fake_runner() as fr:
        fr.on("gcloud", "auth", "list", stdout='[{"account": "me@example.com"}]')
        fr.on("gcloud", "projects", "describe", stdout='{"lifecycleState": "ACTIVE", "projectNumber": "1"}')
        fr.on("gcloud", "billing", "projects", stdout='{"billingEnabled": true, "billingAccountName": "billingAccounts/012345-678901-ABCDEF"}')
        have["fr"] = fr
        yield have


def test_the_plan_is_stopped_when_gcloud_does_not_start(tools):
    tools["gcloud"] = runner.Tool("gcloud", "", "", 1)
    report = check_plan(plan(TOPIC))
    assert report["status"] == "BLOCK" and len(report["reasons"]) == 1 and "gcloud" in report["reasons"][0]
    assert tools["fr"].commands == []


def test_a_broken_bq_only_stops_a_plan_that_needs_it(tools):
    tools["gcloud"], tools["bq"] = runner.Tool("gcloud", "/a", "566.0.0", 1), runner.Tool("bq", "", "", 1)
    assert check_plan(plan(TOPIC))["status"] != "BLOCK"
    report = check_plan(plan(TOPIC, DATASET))
    assert report["status"] == "BLOCK" and "bq" in report["reasons"][0]


def test_which_one_is_used_is_not_said_in_every_plan(tools):
    """The terminal says it once, at the start (test_start.py)."""
    tools["gcloud"], tools["bq"] = (runner.Tool(name, f"/new/bin/{name}", "566.0.0", 2) for name in ("gcloud", "bq"))
    assert not any("copies" in r for r in check_plan(plan(TOPIC, DATASET))["reasons"])


@pytest.mark.parametrize("step", [ALERT, NO_ALERT])
def test_alerts_with_an_old_gcloud_are_stopped_before_the_yes(tools, step):
    tools["gcloud"] = runner.Tool("gcloud", "/a", "526.0.1", 1)
    report = check_plan(plan(TOPIC, step))
    assert report["status"] == "BLOCK" and len(report["reasons"]) == 1
    assert "549" in report["reasons"][0] and "526.0.1" in report["reasons"][0] and "gcloud components update" in report["reasons"][0]
    for version in ("549.0.0", "566.0.0", ""):  # "" is one that does not say.
        tools["gcloud"] = runner.Tool("gcloud", "/a", version, 1)
        assert check_plan(plan(TOPIC, step))["status"] != "BLOCK"


def test_an_old_gcloud_cannot_keep_records_for_a_while_and_says_so_before_the_yes(tools):
    """--expiration-offset came in gcloud 566. The same step without a wait is fine."""
    tools["gcloud"] = runner.Tool("gcloud", "/a", "549.0.0", 1)
    ttl = {"collection": "items", "field": "ends"}
    report = check_plan(plan(("firestore.set_ttl", {**ttl, "expiration_offset": "7d"})))
    assert report["status"] == "BLOCK" and "566" in report["reasons"][0] and "549.0.0" in report["reasons"][0]
    assert check_plan(plan(("firestore.set_ttl", ttl)))["status"] != "BLOCK"


UNKNOWN_COMMAND = "ERROR: (gcloud.monitoring) Invalid choice: 'policies'.\nMaybe you meant:\n  gcloud alpha monitoring policies"


@pytest.mark.parametrize("name, params", [ALERT, NO_ALERT])
def test_an_old_gcloud_is_not_supported_and_never_a_success(name, params):
    with fake_runner() as fr:
        fr.on("gcloud", "monitoring", "policies", returncode=2, stderr=UNKNOWN_COMMAND)
        action = get(name)
        result = action.handler(action.params(**params), RunContext("demo-project", "us-central1", approved=frozenset({name})))
    assert result.status.value == "not_supported" and "549" in result.message


def test_clean_up_by_prefix_is_no_error_only_because_alerts_cannot_be_listed(capsys):
    with fake_runner() as fr:
        fr.on("gcloud", stdout="[]").on("bq", stdout="[]")
        fr.on("gcloud", "monitoring", "policies", returncode=2, stderr=UNKNOWN_COMMAND)
        assert cleanup.run_cleanup(["--prefix", "demo", "--project", "demo-proj-1", "--list-only"], prompt=lambda _m: "") == 0
    out = capsys.readouterr().out
    assert "monitoring policies" in out and "549" in out and "No resources matched" not in out


def test_clean_up_says_it_before_the_question(monkeypatch, capsys):
    ledger.saved().add(ledger.Piece("1", "pubsub.create_topic", "demo-found", "demo-project", "us-central1", {"topic": "demo-found"}, "free", 1.0, 2.0, proof={"mark": "a"}))
    monkeypatch.setattr(runner, "tool", lambda name: runner.Tool(name, "", "", 1))
    with fake_runner() as fr:
        assert cleanup.run_cleanup([], prompt=lambda _m: pytest.fail("asked")) == 1
        assert fr.commands == []
    assert "gcloud" in capsys.readouterr().out and len(ledger.saved().pieces) == 1


def test_a_start_that_fails_once_is_tried_again(monkeypatch):
    """A computer that is short of memory can refuse a start for a moment. The answer is kept, so it must not be wrong."""
    monkeypatch.setattr("time.sleep", lambda _s: None)
    tries = []

    def start(_exe, args, *_rest):
        tries.append(args)
        if len(tries) == 1:
            raise OSError("not enough memory")
        return runner.RunResult(args, 0, "", "")

    monkeypatch.setattr(runner, "_run_exe", start)
    assert runner._starts("bq", "x") is True and len(tries) == 2
    monkeypatch.setattr(runner, "_run_exe", lambda _exe, args, *_rest: tries.append(args) or runner.RunResult(args, 1, "", "no"))
    assert runner._starts("bq", "x") is False and len(tries) == 4
