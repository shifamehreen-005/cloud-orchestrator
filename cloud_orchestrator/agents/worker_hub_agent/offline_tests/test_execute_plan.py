"""Offline tests for the worker core. Fake actions live in this file."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

_REPO_ROOT = Path(__file__).resolve().parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from orchestrator_core.plan import PlanStep
from orchestrator_core.registry import Cost, Maturity, RunContext, action, get, unregister
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.testing import fake_runner

# Load execute_plan by path so pytest does not import cloud_orchestrator.agents,
# whose __init__ constructs a Gemini client.
_EXECUTE_PATH = Path(__file__).resolve().parent.parent / "execute_plan.py"
_SPEC = importlib.util.spec_from_file_location("worker_hub_execute_plan", _EXECUTE_PATH)
assert _SPEC and _SPEC.loader
_EXECUTE = importlib.util.module_from_spec(_SPEC)
sys.modules["worker_hub_execute_plan"] = _EXECUTE
_SPEC.loader.exec_module(_EXECUTE)

execute_plan = _EXECUTE.execute_plan
format_worker_reply = _EXECUTE.format_worker_reply
topo_sort = _EXECUTE.topo_sort

PROJECT = "demo-project"
CALLS: list[str] = []


class NameParams(BaseModel):
    name: str


class SecretParams(BaseModel):
    name: str
    password: str


def _register_fakes() -> None:
    CALLS.clear()

    @action(
        "fake.create",
        params=NameParams,
        summary="Create a fake resource",
        cost=Cost.FREE,
        maturity=Maturity.OFFLINE_TESTED,
        apis=("example.googleapis.com",),
        creates=True,
    )
    def create(p: NameParams, ctx: RunContext) -> ActionResult:
        CALLS.append(f"create:{p.name}:{ctx.project}")
        return ActionResult("fake.create", Status.CREATED, p.name)

    @action(
        "fake.read",
        params=NameParams,
        summary="Read a fake resource",
        cost=Cost.FREE,
        maturity=Maturity.OFFLINE_TESTED,
        apis=("example.googleapis.com",),
        creates=False,
    )
    def read(p: NameParams, ctx: RunContext) -> ActionResult:
        CALLS.append(f"read:{p.name}")
        return ActionResult("fake.read", Status.OK, p.name)

    @action(
        "fake.paid",
        params=NameParams,
        summary="Paid fake",
        cost=Cost.PAID,
        maturity=Maturity.OFFLINE_TESTED,
        apis=("paid.googleapis.com",),
        creates=True,
    )
    def paid(p: NameParams, ctx: RunContext) -> ActionResult:
        CALLS.append(f"paid:{p.name}")
        return ActionResult("fake.paid", Status.CREATED, p.name)

    @action(
        "fake.destroy",
        params=NameParams,
        summary="Destructive fake",
        cost=Cost.FREE,
        maturity=Maturity.OFFLINE_TESTED,
        destructive=True,
        creates=False,
    )
    def destroy(p: NameParams, ctx: RunContext) -> ActionResult:
        CALLS.append(f"destroy:{p.name}")
        return ActionResult("fake.destroy", Status.DELETED, p.name)

    @action(
        "fake.secret",
        params=SecretParams,
        summary="Secret fake",
        cost=Cost.FREE,
        maturity=Maturity.OFFLINE_TESTED,
        creates=True,
        apis=(),
    )
    def secret(p: SecretParams, ctx: RunContext) -> ActionResult:
        CALLS.append(f"secret:{p.name}")
        return ActionResult(
            "fake.secret",
            Status.CREATED,
            p.name,
            message=f"stored {p.password}",
            details={"password": p.password, "value": p.password},
        )

    @action(
        "fake.boom",
        params=NameParams,
        summary="Raises",
        cost=Cost.FREE,
        maturity=Maturity.OFFLINE_TESTED,
        creates=True,
    )
    def boom(p: NameParams, ctx: RunContext) -> ActionResult:
        raise RuntimeError(f"explode password=DummyPass-123 name={p.name}")

    @action(
        "fake.low",
        params=NameParams,
        summary="Low cost",
        cost=Cost.LOW,
        maturity=Maturity.OFFLINE_TESTED,
        creates=True,
    )
    def low(p: NameParams, ctx: RunContext) -> ActionResult:
        CALLS.append(f"low:{p.name}")
        return ActionResult("fake.low", Status.CREATED, p.name)


def _unregister_fakes() -> None:
    for name in (
        "fake.create",
        "fake.read",
        "fake.paid",
        "fake.destroy",
        "fake.secret",
        "fake.boom",
        "fake.low",
    ):
        unregister(name)


@pytest.fixture(autouse=True)
def _clean_registry(monkeypatch):
    monkeypatch.delenv("NAME_PREFIX", raising=False)
    monkeypatch.delenv("ALLOWED_PROJECTS", raising=False)
    monkeypatch.delenv("DRY_RUN", raising=False)
    _unregister_fakes()
    _register_fakes()
    with fake_runner() as fr:
        yield fr
    _unregister_fakes()
    CALLS.clear()


def _plan(**overrides: Any) -> dict[str, Any]:
    body = {
        "project": PROJECT,
        "region": "us-central1",
        "name_prefix": "demo",
        "create_resources": True,
        "steps": [
            {"id": "s1", "action": "fake.create", "params": {"name": "alpha"}, "depends_on": []}
        ],
        "questions": [],
        "approved": [],
    }
    body.update(overrides)
    return body


def test_unknown_action_is_not_supported():
    with fake_runner(strict=True) as fr:
        summary = execute_plan(
            _plan(steps=[{"id": "s1", "action": "nope.missing", "params": {}, "depends_on": []}])
        )
    assert summary["results"][0]["status"] == Status.NOT_SUPPORTED.value
    assert summary["success"] is False
    assert summary["counts"]["not_supported"] == 1
    assert fr.commands == []
    assert CALLS == []


def test_bad_params_failed_with_pydantic_message():
    summary = execute_plan(
        _plan(steps=[{"id": "s1", "action": "fake.create", "params": {}, "depends_on": []}])
    )
    assert summary["results"][0]["status"] == Status.FAILED.value
    assert "name" in summary["results"][0]["message"].lower() or "Field required" in summary["results"][0]["message"]
    assert summary["success"] is False
    assert CALLS == []


def test_depends_on_order_not_list_order():
    steps = [
        {
            "id": "second",
            "action": "fake.read",
            "params": {"name": "b"},
            "depends_on": ["first"],
        },
        {
            "id": "first",
            "action": "fake.create",
            "params": {"name": "a"},
            "depends_on": [],
        },
    ]
    with fake_runner() as fr:
        summary = execute_plan(_plan(steps=steps))
    assert [item["action"] for item in summary["results"]] == ["fake.create", "fake.read"]
    assert CALLS == [f"create:a:{PROJECT}", "read:b"]
    assert summary["success"] is True
    assert fr.commands == [
        ["gcloud", "services", "list", "--enabled", f"--project={PROJECT}", "--quiet", "--format=value(config.name)"],
        ["gcloud", "services", "enable", "example.googleapis.com", f"--project={PROJECT}", "--quiet"],
    ]


def test_cycle_fails_without_running():
    steps = [
        {"id": "a", "action": "fake.create", "params": {"name": "a"}, "depends_on": ["b"]},
        {"id": "b", "action": "fake.create", "params": {"name": "b"}, "depends_on": ["a"]},
    ]
    with fake_runner(strict=True) as fr:
        summary = execute_plan(_plan(steps=steps))
    assert summary["success"] is False
    assert all(item["status"] == Status.FAILED.value for item in summary["results"])
    assert "cycle" in summary["note"]
    assert CALLS == []
    assert fr.commands == []


def test_paid_without_approval_needs_approval():
    with fake_runner(strict=True) as fr:
        summary = execute_plan(
            _plan(steps=[{"id": "vm1", "action": "fake.paid", "params": {"name": "box"}, "depends_on": []}])
        )
    assert summary["results"][0]["status"] == Status.NEEDS_APPROVAL.value
    assert summary["success"] is False
    assert CALLS == []
    assert fr.commands == []


def test_paid_approved_by_step_id_runs():
    with fake_runner() as fr:
        summary = execute_plan(
            _plan(
                steps=[{"id": "vm1", "action": "fake.paid", "params": {"name": "box"}, "depends_on": []}],
                approved=["vm1"],
            )
        )
    assert summary["results"][0]["status"] == Status.CREATED.value
    assert CALLS == ["paid:box"]
    assert ["gcloud", "services", "enable", "paid.googleapis.com", f"--project={PROJECT}", "--quiet"] in fr.commands


def test_paid_approved_by_action_name_runs():
    summary = execute_plan(
        _plan(
            steps=[{"id": "vm1", "action": "fake.paid", "params": {"name": "box"}, "depends_on": []}],
            approved=["fake.paid"],
        )
    )
    assert summary["results"][0]["status"] == Status.CREATED.value
    assert CALLS == ["paid:box"]


def test_destructive_needs_approval():
    summary = execute_plan(
        _plan(steps=[{"id": "d1", "action": "fake.destroy", "params": {"name": "alpha"}, "depends_on": []}])
    )
    assert summary["results"][0]["status"] == Status.NEEDS_APPROVAL.value
    assert CALLS == []


def test_dry_run_when_create_resources_false():
    with fake_runner(strict=True) as fr:
        summary = execute_plan(_plan(create_resources=False))
    assert summary["dry_run"] is True
    assert summary["executed"] is False
    assert summary["results"][0]["status"] == Status.OK.value
    assert "dry run" in summary["results"][0]["message"]
    assert CALLS == []
    assert fr.commands == []


def test_ctx_dry_run_runs_nothing():
    ctx = RunContext(project=PROJECT, dry_run=True)
    with fake_runner(strict=True) as fr:
        summary = execute_plan(_plan(), ctx)
    assert summary["executed"] is False
    assert CALLS == []
    assert fr.commands == []


def test_enable_apis_once_only_when_creating():
    steps = [
        {"id": "s1", "action": "fake.create", "params": {"name": "a"}, "depends_on": []},
        {"id": "s2", "action": "fake.create", "params": {"name": "b"}, "depends_on": ["s1"]},
    ]
    with fake_runner() as fr:
        execute_plan(_plan(steps=steps))
    enable_calls = [cmd for cmd in fr.commands if cmd[:3] == ["gcloud", "services", "enable"]]
    assert enable_calls == [
        ["gcloud", "services", "enable", "example.googleapis.com", f"--project={PROJECT}", "--quiet"]
    ]


def test_read_only_does_not_enable_apis():
    with fake_runner(strict=True) as fr:
        summary = execute_plan(
            _plan(steps=[{"id": "r1", "action": "fake.read", "params": {"name": "a"}, "depends_on": []}])
        )
    assert summary["success"] is True
    assert fr.commands == []
    assert CALLS == ["read:a"]


def test_the_same_plan_runs_again():
    with fake_runner() as fr:
        first = execute_plan(_plan())
        second = execute_plan(_plan())
    assert first["success"] is True
    assert second["executed"] is True
    assert CALLS == [f"create:alpha:{PROJECT}"] * 2
    # A services list and an enable for each run.
    assert len(fr.commands) == 4


def test_same_hash_after_dry_run_then_create_runs():
    dry = execute_plan(_plan(create_resources=False))
    assert dry["executed"] is False
    with fake_runner():
        live = execute_plan(_plan(create_resources=True))
    assert live["executed"] is True
    assert live["results"][0]["status"] == Status.CREATED.value
    assert CALLS == [f"create:alpha:{PROJECT}"]


def test_a_changed_plan_runs_every_step():
    first_steps = [
        {"id": "s1", "action": "fake.create", "params": {"name": "alpha"}, "depends_on": []},
        {"id": "s2", "action": "fake.read", "params": {"name": "keep"}, "depends_on": ["s1"]},
    ]
    with fake_runner():
        execute_plan(_plan(steps=first_steps))
    CALLS.clear()
    second_steps = [
        {"id": "s1", "action": "fake.create", "params": {"name": "beta"}, "depends_on": []},
        {"id": "s2", "action": "fake.read", "params": {"name": "keep"}, "depends_on": ["s1"]},
    ]
    with fake_runner():
        summary = execute_plan(_plan(steps=second_steps))
    assert CALLS == [f"create:beta:{PROJECT}", "read:keep"]
    assert summary["results"][0]["resource"] == "beta"


def test_an_unchanged_step_runs_again_too():
    first_steps = [
        {"id": "s1", "action": "fake.create", "params": {"name": "alpha"}, "depends_on": []},
        {"id": "s2", "action": "fake.read", "params": {"name": "keep"}, "depends_on": []},
    ]
    with fake_runner():
        execute_plan(_plan(steps=first_steps))
    CALLS.clear()
    second_steps = [
        {"id": "s1", "action": "fake.create", "params": {"name": "beta"}, "depends_on": []},
        {"id": "s2", "action": "fake.read", "params": {"name": "keep"}, "depends_on": []},
    ]
    with fake_runner():
        execute_plan(_plan(steps=second_steps))
    assert CALLS == [f"create:beta:{PROJECT}", "read:keep"]


def test_handler_exception_is_failed_and_redacted():
    os.environ.pop("NAME_PREFIX", None)
    summary = execute_plan(
        _plan(
            steps=[
                {
                    "id": "s1",
                    "action": "fake.secret",
                    "params": {"name": "db", "password": "DummyPass-123"},
                    "depends_on": [],
                },
                {
                    "id": "s2",
                    "action": "fake.boom",
                    "params": {"name": "x"},
                    "depends_on": ["s1"],
                },
            ]
        )
    )
    boom = summary["results"][1]
    assert boom["status"] == Status.FAILED.value
    assert "DummyPass-123" not in boom["message"]
    assert "***" in boom["message"] or "explode" in boom["message"]
    assert summary["success"] is False


def test_secrets_redacted_from_results_and_reply():
    summary = execute_plan(
        _plan(
            steps=[
                {
                    "id": "s1",
                    "action": "fake.secret",
                    "params": {"name": "db", "password": "DummyPass-123"},
                    "depends_on": [],
                }
            ]
        )
    )
    blob = str(summary)
    assert "DummyPass-123" not in blob
    assert summary["results"][0]["details"]["password"] == "***"
    reply = format_worker_reply(summary, secrets=("DummyPass-123",))
    assert "DummyPass-123" not in reply
    assert "will proceed" not in reply.lower()


def test_success_false_when_any_step_not_ok():
    summary = execute_plan(
        _plan(
            steps=[
                {"id": "s1", "action": "fake.create", "params": {"name": "a"}, "depends_on": []},
                {"id": "s2", "action": "missing.action", "params": {}, "depends_on": []},
            ]
        )
    )
    assert summary["counts"]["created"] == 1
    assert summary["counts"]["not_supported"] == 1
    assert summary["success"] is False


def test_low_cost_does_not_need_approval():
    summary = execute_plan(
        _plan(steps=[{"id": "s1", "action": "fake.low", "params": {"name": "a"}, "depends_on": []}])
    )
    assert summary["results"][0]["status"] == Status.CREATED.value


def test_invalid_project_fails_closed():
    summary = execute_plan(_plan(project="NOPE"))
    assert summary["success"] is False
    assert "invalid project" in summary["error"]
    assert CALLS == []


def test_missing_dependency_fails():
    summary = execute_plan(
        _plan(steps=[{"id": "s1", "action": "fake.create", "params": {"name": "a"}, "depends_on": ["nope"]}])
    )
    assert summary["success"] is False
    assert "unknown step" in summary["note"]
    assert CALLS == []


def test_failed_dependency_blocks_child():
    summary = execute_plan(
        _plan(
            steps=[
                {"id": "s1", "action": "fake.create", "params": {}, "depends_on": []},
                {"id": "s2", "action": "fake.read", "params": {"name": "b"}, "depends_on": ["s1"]},
            ]
        )
    )
    assert summary["results"][0]["status"] == Status.FAILED.value
    assert summary["results"][1]["status"] == Status.FAILED.value
    assert "blocked by dependency" in summary["results"][1]["message"]
    assert CALLS == []


def test_unanswered_questions_do_not_run():
    with fake_runner(strict=True) as fr:
        summary = execute_plan(_plan(questions=["Which region?"]))
    assert summary["success"] is False
    assert "unanswered questions" in summary["error"]
    assert fr.commands == []
    assert CALLS == []


def test_enable_api_failure_does_not_run_handlers():
    with fake_runner() as fr:
        fr.on("gcloud", "services", "enable", returncode=1, stderr="permission denied")
        summary = execute_plan(_plan())
    assert summary["success"] is False
    assert summary["results"][0]["status"] == Status.FAILED.value
    assert CALLS == []


def test_reply_on_dry_run_does_not_claim_execution():
    summary = execute_plan(_plan(create_resources=False))
    reply = format_worker_reply(summary)
    assert "No Google Cloud commands were executed" in reply
    assert "will proceed" not in reply.lower()
    assert "The worker ran the plan." not in reply


def test_topo_sort_stable_ready_order():
    steps = [
        PlanStep(id="a", action="fake.create", params={"name": "a"}),
        PlanStep(id="b", action="fake.create", params={"name": "b"}),
        PlanStep(id="c", action="fake.read", params={"name": "c"}, depends_on=["a"]),
    ]
    ordered = topo_sort(steps)
    assert [s.id for s in ordered] == ["a", "b", "c"]


def test_fake_actions_cleaned_up():
    assert get("fake.create") is not None
    _unregister_fakes()
    assert get("fake.create") is None
    _register_fakes()


def test_plan_json_string_is_accepted():
    import json

    summary = execute_plan(json.dumps(_plan()))
    assert summary["results"][0]["status"] == Status.CREATED.value
    assert CALLS == [f"create:alpha:{PROJECT}"]


def test_allowed_projects_rejects_other_project(monkeypatch):
    monkeypatch.setenv("ALLOWED_PROJECTS", "other-project")
    summary = execute_plan(_plan())
    assert summary["success"] is False
    assert "ALLOWED_PROJECTS" in summary["error"]
    assert CALLS == []


def test_dry_run_env_runs_nothing(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "true")
    summary = execute_plan(_plan())
    assert summary["dry_run"] is True
    assert summary["executed"] is False
    assert CALLS == []


def test_ctx_approved_allows_paid_step():
    ctx = RunContext(project=PROJECT, approved=frozenset({"vm1"}))
    summary = execute_plan(
        _plan(steps=[{"id": "vm1", "action": "fake.paid", "params": {"name": "box"}, "depends_on": []}]),
        ctx,
    )
    assert summary["results"][0]["status"] == Status.CREATED.value


def test_agent_instructions_are_honest():
    text = (Path(__file__).resolve().parent.parent / "hub.py").read_text()
    assert "Never repeat secret values" in text
    assert "will proceed" in text
    # A tool that takes a plan from the model would bypass planner and guard.
    assert "execute_plan_tool" not in text
    assert "create_dashboard" not in text
    assert "run_psql_query" not in text


# --- a step that uses what another step makes ---

SA = {"id": "sa", "action": "iam.create_sa", "params": {"account_id": "app-sa"}}
GRANT = {
    "id": "grant",
    "action": "iam.grant_role",
    "params": {"member": f"serviceAccount:app-sa@{PROJECT}.iam.gserviceaccount.com", "role": "roles/viewer"},
}
FIRST = {"id": "first", "action": "pubsub.create_topic", "params": {"topic": "first"}}
BUCKET = {"id": "bucket", "action": "storage.create_bucket", "params": {"bucket": "demo-a"}}
TOPIC = {"id": "topic", "action": "pubsub.create_topic", "params": {"topic": "events"}}
DATASET = {"id": "ds", "action": "bigquery.create_dataset", "params": {"dataset": "sales"}}

USES = {
    "grant": (SA, GRANT),
    "resource grant": (BUCKET, {"id": "b", "action": "iam.grant_resource_role", "params": {
        "resource_type": "bucket", "resource": "demo-a", "member": "user:ana@example.com", "role": "roles/viewer"}}),
    "subscription": (TOPIC, {"id": "b", "action": "pubsub.create_subscription", "params": {"subscription": "s-a", "topic": "events"}}),
    "sink": (BUCKET, {"id": "b", "action": "logging.create_sink", "params": {"sink": "s", "dest_type": "storage", "dest_id": "demo-a"}}),
    "dashboard": (BUCKET, {"id": "b", "action": "monitoring.create_dashboard", "params": {"display_name": "d", "bucket": "demo-a"}}),
    "file address": (DATASET, {"id": "b", "action": "bigquery.export_table_gcs", "params": {
        "dataset": "sales", "table": "t", "gcs_uri": "gs://demo-a/x.csv"}}),
    "bucket in an address": (BUCKET, {"id": "b", "action": "bigquery.export_table_gcs", "params": {
        "dataset": "sales", "table": "t", "gcs_uri": "gs://demo-a/x.csv"}}),
    "app setting": (BUCKET, {"id": "b", "action": "cloud_run.deploy_service", "params": {"service": "web", "env": {"PHOTOS": "demo-a"}}}),
}


@pytest.fixture
def _real_actions():
    from orchestrator_core.registry import discover

    discover()


def _failing(*steps, fail):
    with fake_runner() as fr:
        fr.on("gcloud", "projects", "get-iam-policy", stdout="{}")
        fr.on(*fail, returncode=1, stderr="permission denied")
        out = execute_plan(_plan(steps=[{"depends_on": [], **s} for s in steps]), approved=[s["id"] for s in steps])
    return {r["action"]: r for r in out["results"]}, fr.commands


@pytest.mark.parametrize("case", USES)
def test_a_step_does_not_run_when_what_it_uses_failed(case, _real_actions):
    maker, user = USES[case]
    group = {"iam.create_sa": ("gcloud", "iam"), "storage.create_bucket": ("gcloud", "storage", "buckets", "create"),
             "pubsub.create_topic": ("gcloud", "pubsub", "topics", "create"), "bigquery.create_dataset": ("bq",)}[maker["action"]]
    results, commands = _failing(maker, user, fail=group)
    assert results[maker["action"]]["status"] == "failed"
    assert results[user["action"]]["status"] == "failed"
    assert f"blocked by dependency '{maker['id']}'" in results[user["action"]]["message"]


def test_a_grant_waits_for_the_account_even_when_another_step_moved_it_back(_real_actions):
    results, commands = _failing(FIRST, {**SA, "depends_on": ["first"]}, GRANT, fail=("gcloud", "iam"))
    assert not any("add-iam-policy-binding" in c for c in commands)
    assert "blocked by dependency 'sa'" in results["iam.grant_role"]["message"]


def test_the_same_name_for_something_else_is_not_a_dependency(_real_actions):
    topic = {"id": "t", "action": "pubsub.create_topic", "params": {"topic": "demo-a"}}
    results, _commands = _failing(BUCKET, topic, fail=("gcloud", "storage"))
    assert results["pubsub.create_topic"]["status"] == "created"


def test_delete_then_create_keeps_its_order(_real_actions):
    delete = {"id": "d", "action": "storage.delete_bucket", "params": {"bucket": "demo-a"}}
    _results, commands = _failing(delete, BUCKET, fail=("nothing",))
    assert [c[3] for c in commands if c[:3] == ["gcloud", "storage", "buckets"]] == ["delete", "describe", "create", "update"]  # Looks that the name is free, and marks it as ours.
