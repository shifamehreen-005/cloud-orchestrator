"""Offline tests for the read-only guard. Uses fake_runner; never calls real GCP."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from orchestrator_core import registry
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.testing import fake_runner

# Load guard modules by file so importing them does not run
# cloud_orchestrator.agents.__init__, which currently constructs a Gemini client.
_GUARD_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _GUARD_DIR.parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _load(mod_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(mod_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


_load("guard_agent_report", _GUARD_DIR / "report.py")
# check.py uses a relative import of ..report; load it as a package-like module.
import types

_pkg = types.ModuleType("guard_agent")
_pkg.__path__ = [str(_GUARD_DIR)]
_pkg.__package__ = "guard_agent"
sys.modules["guard_agent"] = _pkg
sys.modules["guard_agent.report"] = sys.modules["guard_agent_report"]
_tools_pkg = types.ModuleType("guard_agent.tools")
_tools_pkg.__path__ = [str(_GUARD_DIR / "tools")]
_tools_pkg.__package__ = "guard_agent.tools"
sys.modules["guard_agent.tools"] = _tools_pkg
_check = _load("guard_agent.tools.check", _GUARD_DIR / "tools" / "check.py")

check_budget = _check.check_budget
check_plan = _check.check_plan
check_quota = _check.check_quota
enable_service_api = _check.enable_service_api
fetch_budget_list = _check.fetch_budget_list


PROJECT = "demo-project"
BILLING = "ABC123-DEF456-789ABC"
PREFIX_ENV = ("ALLOWED_PROJECTS", "NAME_PREFIX", "GOOGLE_CLOUD_PROJECT")


class _CreateBucket(BaseModel):
    bucket: str


class _CreateVm(BaseModel):
    name: str
    zone: str = "us-central1-a"
    machine_type: str = "e2-micro"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in PREFIX_ENV:
        monkeypatch.delenv(key, raising=False)
    yield
    # Do not unregister real plugin actions. After integration those names
    # belong to orchestrator_core.services, and discover() will not re-import
    # an already imported module.


def _register_demo_actions():
    if registry.get("storage.create_bucket") is None:

        @action(
            "storage.create_bucket",
            params=_CreateBucket,
            summary="Create a bucket",
            cost=Cost.FREE,
            maturity=Maturity.OFFLINE_TESTED,
            apis=("storage.googleapis.com",),
        )
        def create_bucket(p: _CreateBucket, ctx: RunContext) -> ActionResult:
            return ActionResult("storage.create_bucket", Status.OK, p.bucket)

    if registry.get("compute.create_vm") is None:

        @action(
            "compute.create_vm",
            params=_CreateVm,
            summary="Create a VM",
            cost=Cost.PAID,
            maturity=Maturity.OFFLINE_TESTED,
            apis=("compute.googleapis.com",),
        )
        def create_vm(p: _CreateVm, ctx: RunContext) -> ActionResult:
            return ActionResult("compute.create_vm", Status.OK, p.name)


def _plan(**overrides):
    body = {
        "project": PROJECT,
        "region": "us-central1",
        "create_resources": True,
        "steps": [
            {
                "id": "b1",
                "action": "storage.create_bucket",
                "params": {"bucket": "demo-lost-found"},
            }
        ],
    }
    body.update(overrides)
    return body


def _happy_rules(fr, *, billing=True, budgets=None, enabled=None, region_quotas=None, project_quotas=None):
    fr.on(
        "gcloud",
        "auth",
        "list",
        stdout=json.dumps([{"account": "user@example.com", "status": "ACTIVE"}]),
    )
    fr.on(
        "gcloud",
        "projects",
        "describe",
        stdout=json.dumps(
            {
                "projectId": PROJECT,
                "projectNumber": "123456789012",
                "lifecycleState": "ACTIVE",
            }
        ),
    )
    fr.on(
        "gcloud",
        "billing",
        "projects",
        "describe",
        stdout=json.dumps(
            {
                "projectId": PROJECT,
                "billingEnabled": billing,
                "billingAccountName": f"billingAccounts/{BILLING}" if billing else "",
            }
        ),
    )
    if budgets is None:
        budgets = [
            {
                "displayName": "demo-budget",
                "amount": {"specifiedAmount": {"units": "10"}},
                "budgetFilter": {"projects": [f"projects/{PROJECT}"]},
            }
        ]
    fr.on("gcloud", "billing", "budgets", "list", stdout=json.dumps(budgets))
    if enabled is None:
        enabled = [
            {"config": {"name": "storage.googleapis.com"}},
            {"config": {"name": "compute.googleapis.com"}},
        ]
    fr.on("gcloud", "services", "list", stdout=json.dumps(enabled))
    if region_quotas is None:
        region_quotas = [
            {"metric": "CPUS", "limit": 24, "usage": 2},
            {"metric": "INSTANCES", "limit": 24, "usage": 1},
            {"metric": "N2_CPUS", "limit": 8, "usage": 0},
        ]
    fr.on(
        "gcloud",
        "compute",
        "regions",
        "describe",
        stdout=json.dumps({"name": "us-central1", "quotas": region_quotas}),
    )
    if project_quotas is None:
        project_quotas = [
            {"metric": "NETWORKS", "limit": 5, "usage": 1},
            {"metric": "SUBNETWORKS", "limit": 10, "usage": 1},
            {"metric": "FIREWALLS", "limit": 20, "usage": 1},
            {"metric": "CPUS_ALL_REGIONS", "limit": 32, "usage": 2},
        ]
    fr.on(
        "gcloud",
        "compute",
        "project-info",
        "describe",
        stdout=json.dumps({"quotas": project_quotas}),
    )
    fr.on(
        "gcloud",
        "compute",
        "machine-types",
        "describe",
        stdout=json.dumps({"name": "e2-micro", "guestCpus": 2}),
    )
    return fr


def _assert_read_only(fr):
    for cmd in fr.commands:
        joined = " ".join(cmd)
        assert "services enable" not in joined
        assert "budgets create" not in joined
        assert cmd[0] == "gcloud"
        assert "--quiet" in cmd


def test_pass_when_project_billing_and_budget_are_readable():
    _register_demo_actions()
    with fake_runner(strict=True) as fr:
        _happy_rules(fr)
        report = check_plan(_plan())
    assert report["status"] == "WARN"  # spend unknown on Budget API
    assert report["project"] == PROJECT
    assert "storage.googleapis.com" not in report["apis_to_enable"]
    assert any("spend is not in the Budget API" in r for r in report["reasons"])
    _assert_read_only(fr)


def test_block_when_not_logged_in():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "auth", "list", stdout="[]")
        report = check_plan(_plan())
    assert report["status"] == "BLOCK"
    assert any("No Google Cloud login" in r for r in report["reasons"])
    _assert_read_only(fr)


def test_block_when_auth_list_fails_with_login_error():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "auth",
            "list",
            returncode=1,
            stderr="ERROR: You do not currently have an active account selected.",
        )
        report = check_plan(_plan())
    assert report["status"] == "BLOCK"
    assert any("login" in r.lower() for r in report["reasons"])


def test_block_when_project_missing():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "auth",
            "list",
            stdout=json.dumps([{"account": "user@example.com", "status": "ACTIVE"}]),
        )
        fr.on(
            "gcloud",
            "projects",
            "describe",
            returncode=1,
            stderr="ERROR: Project [demo-project] not found.",
        )
        report = check_plan(_plan())
    assert report["status"] == "BLOCK"
    assert any("does not exist" in r for r in report["reasons"])
    _assert_read_only(fr)


def test_block_when_no_permission():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "auth",
            "list",
            stdout=json.dumps([{"account": "user@example.com", "status": "ACTIVE"}]),
        )
        fr.on(
            "gcloud",
            "projects",
            "describe",
            returncode=1,
            stderr="ERROR: caller does not have permission to access project",
        )
        report = check_plan(_plan())
    assert report["status"] == "BLOCK"
    assert any("No permission" in r for r in report["reasons"])


def test_block_when_billing_off():
    _register_demo_actions()
    with fake_runner(strict=True) as fr:
        _happy_rules(fr, billing=False)
        report = check_plan(_plan())
    assert report["status"] == "BLOCK"
    assert any("Billing is not enabled" in r for r in report["reasons"])
    _assert_read_only(fr)


def test_allowed_projects_blocks_other_project(monkeypatch):
    monkeypatch.setenv("ALLOWED_PROJECTS", "other-project")
    with fake_runner(strict=True) as fr:
        _happy_rules(fr)
        report = check_plan(_plan())
    assert report["status"] == "BLOCK"
    assert any("ALLOWED_PROJECTS" in r for r in report["reasons"])


def test_name_prefix_blocks_unprefixed_resource(monkeypatch):
    monkeypatch.setenv("NAME_PREFIX", "eval-")
    with fake_runner(strict=True) as fr:
        _happy_rules(fr)
        report = check_plan(_plan())
    assert report["status"] == "BLOCK"
    assert any("NAME_PREFIX" in r for r in report["reasons"])


def test_name_prefix_allows_prefixed_resource(monkeypatch):
    _register_demo_actions()
    monkeypatch.setenv("NAME_PREFIX", "demo-")
    with fake_runner(strict=True) as fr:
        _happy_rules(fr)
        report = check_plan(_plan())
    assert report["status"] != "BLOCK" or not any("NAME_PREFIX" in r for r in report["reasons"])
    assert not any("does not start with NAME_PREFIX" in r for r in report["reasons"])


def test_invalid_project_name_blocks_without_cloud_calls():
    with fake_runner(strict=True) as fr:
        report = check_plan(_plan(project="NO"))
    assert report["status"] == "BLOCK"
    assert fr.commands == []


def test_apis_to_enable_lists_missing_apis_and_never_enables():
    _register_demo_actions()
    with fake_runner(strict=True) as fr:
        _happy_rules(fr, enabled=[{"config": {"name": "compute.googleapis.com"}}])
        report = check_plan(_plan())
    assert "storage.googleapis.com" in report["apis_to_enable"]
    _assert_read_only(fr)
    assert all(cmd[1:3] != ["services", "enable"] for cmd in fr.commands)


def test_paid_vm_step_is_listed_with_cost_note():
    _register_demo_actions()
    plan = _plan(
        steps=[
            {
                "id": "vm1",
                "action": "compute.create_vm",
                "params": {"name": "demo-vm", "zone": "us-central1-a", "machine_type": "e2-micro"},
            }
        ]
    )
    with fake_runner(strict=True) as fr:
        _happy_rules(fr)
        report = check_plan(plan)
    assert report["paid_steps"]
    assert report["paid_steps"][0]["action"] == "compute.create_vm"
    assert "e2-micro" in report["paid_steps"][0]["note"]
    assert report["status"] in {"WARN", "BLOCK"}
    cpu = [q for q in report["quota"] if q.get("metric") == "CPUS" and q.get("location") == "us-central1"]
    assert cpu and cpu[0]["status"] == "ok"
    _assert_read_only(fr)


def test_quota_blocks_when_cpus_exceed_remaining():
    _register_demo_actions()
    plan = _plan(
        steps=[
            {
                "id": "vm1",
                "action": "compute.create_vm",
                "params": {"name": "demo-vm", "zone": "us-central1-a"},
            }
        ]
    )
    with fake_runner(strict=True) as fr:
        _happy_rules(
            fr,
            region_quotas=[
                {"metric": "CPUS", "limit": 2, "usage": 2},
                {"metric": "INSTANCES", "limit": 8, "usage": 1},
            ],
        )
        report = check_plan(plan)
    assert report["status"] == "BLOCK"
    assert any(q.get("metric") == "CPUS" and q.get("status") == "block" for q in report["quota"])


def test_unmapped_service_quota_is_unknown_not_warn():
    if registry.get("pubsub.create_topic") is None:

        class _Topic(BaseModel):
            topic: str

        @action(
            "pubsub.create_topic",
            params=_Topic,
            summary="Create a topic",
            apis=("pubsub.googleapis.com",),
        )
        def create_topic(p: _Topic, ctx: RunContext) -> ActionResult:
            return ActionResult("pubsub.create_topic", Status.OK, p.topic)

    plan = _plan(
        steps=[{"id": "t1", "action": "pubsub.create_topic", "params": {"topic": "demo-events"}}]
    )
    with fake_runner(strict=True) as fr:
        _happy_rules(fr, enabled=[{"config": {"name": "pubsub.googleapis.com"}}])
        report = check_plan(plan)
    unknown = [q for q in report["quota"] if q.get("status") == "unknown"]
    assert unknown
    assert all(q.get("status") != "warn" for q in unknown)
    # unknown quota must not by itself turn PASS into WARN
    assert not any("fake" in (q.get("reason") or "").lower() for q in unknown)


def test_budget_exceeded_blocks_when_spend_is_present():
    _register_demo_actions()
    budgets = [
        {
            "displayName": "demo-budget",
            "amount": {"specifiedAmount": {"units": "10"}},
            "amountSpent": {"units": "12"},
            "budgetFilter": {"projects": [f"projects/{PROJECT}"]},
        }
    ]
    with fake_runner(strict=True) as fr:
        _happy_rules(fr, budgets=budgets)
        report = check_plan(_plan())
    assert report["status"] == "BLOCK"
    assert any("exceeded" in r for r in report["reasons"])
    _assert_read_only(fr)


def test_missing_budget_warns_and_does_not_create():
    _register_demo_actions()
    with fake_runner(strict=True) as fr:
        _happy_rules(fr, budgets=[])
        report = check_plan(_plan())
    assert report["status"] == "WARN"
    assert any("does not create budgets" in r for r in report["reasons"])
    assert all("budgets create" not in " ".join(cmd) for cmd in fr.commands)


def test_check_budget_is_read_only():
    with fake_runner(strict=True) as fr:
        _happy_rules(fr)
        report = check_budget(PROJECT, BILLING)
    assert report["status"] in {"PASS", "WARN", "BLOCK"}
    _assert_read_only(fr)


def test_fetch_budget_list_read_only():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "billing",
            "budgets",
            "list",
            stdout=json.dumps(
                [{"displayName": "demo-budget", "amount": {"specifiedAmount": {"units": "5"}}}]
            ),
        )
        result = fetch_budget_list(BILLING, PROJECT)
    assert result["status"] == "PASS"
    assert "demo-budget" in result["budgets"]
    _assert_read_only(fr)


def test_check_quota_unknown_for_unmapped_metric():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "regions",
            "describe",
            stdout=json.dumps({"quotas": [{"metric": "CPUS", "limit": 8, "usage": 1}]}),
        )
        result = check_quota(
            PROJECT,
            {"pubsub.googleapis.com": {"global": {"topics": 1}}},
        )
    assert result["quota"][0]["status"] == "unknown"
    assert result["status"] == "PASS"


def test_enable_service_api_refuses():
    result = enable_service_api(PROJECT, "compute.googleapis.com")
    assert result["status"] == "BLOCK"
    assert "read-only" in result["message"]


def test_secrets_are_redacted_from_report():
    _register_demo_actions()
    plan = _plan(
        steps=[
            {
                "id": "b1",
                "action": "storage.create_bucket",
                "params": {"bucket": "demo-lost-found", "password": "DummyPass-123"},
            }
        ]
    )
    with fake_runner(strict=True) as fr:
        _happy_rules(fr)
        report = check_plan(plan)
    blob = json.dumps(report)
    assert "DummyPass-123" not in blob


def test_exact_project_describe_command():
    _register_demo_actions()
    with fake_runner(strict=True) as fr:
        _happy_rules(fr)
        check_plan(_plan())
    assert [
        "gcloud",
        "projects",
        "describe",
        PROJECT,
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ] in fr.commands
    assert [
        "gcloud",
        "billing",
        "projects",
        "describe",
        PROJECT,
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ] in fr.commands
    assert [
        "gcloud",
        "billing",
        "budgets",
        "list",
        f"--billing-account={BILLING}",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ] in fr.commands


def test_guard_agent_source_has_no_enable_tool():
    source = (_GUARD_DIR / "guard.py").read_text()
    assert "enable_service_api" not in source
    assert "check_plan" in source
    assert "read-only" in source.lower() or "read-only" in source
