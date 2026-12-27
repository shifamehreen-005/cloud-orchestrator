"""Offline planner tests with scripted model replies and a fake runner."""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from pydantic import BaseModel

from orchestrator_core.registry import Cost, Maturity, action, unregister
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.planner_agent.menu import action_menu
from cloud_orchestrator.agents.planner_agent.planner import plan_turn, visualize_plan
from cloud_orchestrator.agents.planner_agent import session as sess


class BucketParams(BaseModel):
    bucket_name: str
    location: str = ""


class TopicParams(BaseModel):
    topic_id: str


class SubParams(BaseModel):
    topic_id: str
    subscription_id: str


class DbParams(BaseModel):
    database_id: str
    location_id: str = ""


class SaParams(BaseModel):
    account_id: str
    display_name: str = ""


class SecretParams(BaseModel):
    secret_id: str
    data: str = ""


class DashParams(BaseModel):
    dashboard_display_name: str
    region: str = ""


class PublicParams(BaseModel):
    bucket_name: str


class VmParams(BaseModel):
    name: str
    zone: str = ""


class GkeParams(BaseModel):
    cluster_name: str


_REGISTERED: list[str] = []


def _register() -> None:
    specs = [
        ("storage.create_bucket", BucketParams, "Create a bucket", Cost.FREE, False, Maturity.OFFLINE_TESTED),
        ("storage.set_public_read", PublicParams, "Make a bucket public", Cost.FREE, True, Maturity.OFFLINE_TESTED),
        ("pubsub.create_topic", TopicParams, "Create a Pub/Sub topic", Cost.FREE, False, Maturity.OFFLINE_TESTED),
        ("pubsub.create_subscription", SubParams, "Create a subscription", Cost.FREE, False, Maturity.OFFLINE_TESTED),
        ("firestore.create_db", DbParams, "Create a Firestore database", Cost.FREE, False, Maturity.OFFLINE_TESTED),
        ("iam.create_sa", SaParams, "Create a service account", Cost.FREE, False, Maturity.OFFLINE_TESTED),
        ("secretmanager.create_secret", SecretParams, "Create a secret", Cost.LOW, False, Maturity.OFFLINE_TESTED),
        ("cloudmonitoring.create_dashboard", DashParams, "Create a dashboard", Cost.FREE, False, Maturity.OFFLINE_TESTED),
        ("compute.create_vm", VmParams, "Create a VM", Cost.PAID, False, Maturity.OFFLINE_TESTED),
        ("gke.create_autopilot_cluster", GkeParams, "Create a GKE cluster", Cost.PAID, False, Maturity.EXPERIMENTAL),
    ]
    for name, params, summary, cost, destructive, maturity in specs:
        def _handler(p, ctx, _name=name):
            raise AssertionError(f"planner tests must not run handlers: {_name}")

        action(
            name,
            params=params,
            summary=summary,
            cost=cost,
            destructive=destructive,
            maturity=maturity,
        )(_handler)
        _REGISTERED.append(name)


def _unregister() -> None:
    for name in list(_REGISTERED):
        unregister(name)
    _REGISTERED.clear()


@pytest.fixture(autouse=True)
def _actions(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    _register()
    yield
    _unregister()


class Scripted:
    def __init__(self, replies: list[Any]):
        self.replies = list(replies)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.replies:
            raise AssertionError("scripted model ran out of replies")
        item = self.replies.pop(0)
        if isinstance(item, str):
            return item
        return json.dumps(item)


def _plan(**kwargs) -> dict[str, Any]:
    base = {
        "project": "demo-project",
        "region": "us-central1",
        "name_prefix": "dorm",
        "create_resources": False,
        "steps": [],
        "questions": [],
        "approved": [],
        "reply": "Plan ready.",
        "language": "en",
    }
    base.update(kwargs)
    return base


DORM_STEPS = [
    {"id": "s1", "action": "storage.create_bucket", "params": {"bucket_name": "dorm-photos", "location": "us-central1"}, "depends_on": []},
    {"id": "s2", "action": "storage.create_bucket", "params": {"bucket_name": "dorm-archive", "location": "us-central1"}, "depends_on": []},
    {"id": "s3", "action": "pubsub.create_topic", "params": {"topic_id": "dorm-messages"}, "depends_on": []},
    {"id": "s4", "action": "firestore.create_db", "params": {"database_id": "dorm-db", "location_id": "us-central1"}, "depends_on": []},
    {"id": "s5", "action": "iam.create_sa", "params": {"account_id": "dorm-sa", "display_name": "Dorm SA"}, "depends_on": []},
    {"id": "s6", "action": "secretmanager.create_secret", "params": {"secret_id": "dorm-secret", "data": "DummyPass-123"}, "depends_on": []},
    {"id": "s7", "action": "cloudmonitoring.create_dashboard", "params": {"dashboard_display_name": "dorm-status", "region": "us-central1"}, "depends_on": []},
]


def test_action_menu_comes_from_registry_and_hides_experimental():
    names = {item["name"] for item in action_menu("store photos")}
    assert "storage.create_bucket" in names
    assert "gke.create_autopilot_cluster" not in names
    named = {item["name"] for item in action_menu("please use GKE")}
    assert "gke.create_autopilot_cluster" in named
    sample = next(item for item in action_menu("store photos") if item["name"] == "storage.create_bucket")
    assert sample["summary"]
    assert "params" in sample
    assert sample["cost"] == "free"
    assert sample["maturity"] == "offline_tested"


def test_dorm_flow_asks_then_plans_without_creating_buckets():
    state: dict[str, Any] = {}
    model = Scripted(
        [
            {
                "project": "demo-project",
                "region": "",
                "name_prefix": "",
                "create_resources": False,
                "steps": [],
                "questions": [
                    "Which region should I use?",
                    "What name prefix should I use?",
                    "What password should I store?",
                ],
                "approved": [],
                "reply": "I need the region, prefix, and password.",
                "language": "en",
            },
            _plan(steps=DORM_STEPS, create_resources=False),
        ]
    )
    with fake_runner(strict=True) as runner:
        first = plan_turn(
            "Dorm lost-and-found: photos, messages, a live list of records, "
            "an app account, a hidden password, and a status page. Just show the plan.",
            state=state,
            complete_fn=model,
        )
        assert first.needs_clarification
        assert first.plan is None
        assert first.questions
        assert state[sess.PLANNED_TOOL_CALLS] == []
        assert "region" in first.reply.lower()

        second = plan_turn(
            "us-central1, prefix dorm, password DummyPass-123",
            state=state,
            complete_fn=model,
        )
        assert not second.needs_clarification
        assert second.plan is not None
        assert second.create_resources is False
        actions = [s.action for s in second.plan.steps]
        assert "firestore.create_db" in actions
        assert "secretmanager.create_secret" in actions
        assert "DummyPass-123" not in second.reply
        assert "```mermaid" in second.reply
        assert runner.commands == []
        diagram = visualize_plan(state=state)
        assert "flowchart TD" in diagram["mermaid"]
        assert runner.commands == []


def test_plan_only_then_create_decides_create_resources_per_turn():
    state: dict[str, Any] = {}
    steps = [
        {"id": "s1", "action": "pubsub.create_topic", "params": {"topic_id": "events"}, "depends_on": []}
    ]
    model = Scripted(
        [
            _plan(region="", name_prefix="events", steps=steps, create_resources=False),
            _plan(region="", name_prefix="events", steps=steps, create_resources=False),
        ]
    )
    first = plan_turn("Plan a Pub/Sub topic called events. Diagram only.", state=state, complete_fn=model)
    assert first.create_resources is False
    second = plan_turn("ok create it now", state=state, complete_fn=model)
    assert second.create_resources is True
    assert state[sess.CREATE_RESOURCES] is True
    # A later plan-only turn must not stick to the previous create flag.
    model.replies.append(_plan(region="", name_prefix="events", steps=steps, create_resources=True))
    third = plan_turn("just show the plan", state=state, complete_fn=model)
    assert third.create_resources is False


def test_followup_subscription_returns_full_updated_plan():
    state: dict[str, Any] = {}
    topic = {"id": "s1", "action": "pubsub.create_topic", "params": {"topic_id": "events"}, "depends_on": []}
    sub = {
        "id": "s2",
        "action": "pubsub.create_subscription",
        "params": {"topic_id": "events", "subscription_id": "events-sub"},
        "depends_on": ["s1"],
    }
    model = Scripted(
        [
            _plan(region="", steps=[topic], create_resources=False),
            _plan(region="", steps=[topic, sub], create_resources=False),
        ]
    )
    plan_turn("Plan a Pub/Sub topic called events. Diagram only.", state=state, complete_fn=model)
    follow = plan_turn("Also add a subscription", state=state, complete_fn=model)
    assert follow.plan is not None
    assert [s.action for s in follow.plan.steps] == [
        "pubsub.create_topic",
        "pubsub.create_subscription",
    ]


def test_four_message_answers_accumulate():
    state: dict[str, Any] = {}
    model = Scripted(
        [
            {"questions": ["Which region?"], "steps": [], "project": "demo-project", "reply": "region?", "language": "en"},
            {"questions": ["What prefix?"], "steps": [], "project": "demo-project", "reply": "prefix?", "language": "en"},
            {"questions": ["What password?"], "steps": [], "project": "demo-project", "reply": "password?", "language": "en"},
            _plan(steps=DORM_STEPS),
        ]
    )
    r1 = plan_turn("Build a dorm lost-and-found with a live list of records and a password.", state=state, complete_fn=model)
    r2 = plan_turn("us-central1", state=state, complete_fn=model)
    r3 = plan_turn("prefix dorm", state=state, complete_fn=model)
    r4 = plan_turn("password DummyPass-123", state=state, complete_fn=model)
    assert r1.needs_clarification and r2.needs_clarification and r3.needs_clarification
    assert not r4.needs_clarification
    assert r4.plan is not None
    assert len(state[sess.CONVERSATION]) == 4
    assert "us-central1" in model.prompts[-1]
    assert "prefix dorm" in model.prompts[-1]


def test_missing_password_asks_and_does_not_invent():
    state: dict[str, Any] = {}
    steps = [
        {"id": "s1", "action": "secretmanager.create_secret", "params": {"secret_id": "app-secret", "data": ""}, "depends_on": []}
    ]
    model = Scripted([_plan(region="", steps=steps)])
    result = plan_turn(
        "Store the app password in Secret Manager. Plan only.",
        state=state,
        complete_fn=model,
    )
    assert result.needs_clarification
    assert result.plan is None
    assert any("password" in q.lower() or "secret" in q.lower() for q in result.questions)
    assert "DummyPass" not in result.reply
    assert state[sess.PLANNED_TOOL_CALLS] == []


def test_invented_password_is_rejected():
    state: dict[str, Any] = {}
    steps = [
        {
            "id": "s1",
            "action": "secretmanager.create_secret",
            "params": {"secret_id": "app-secret", "data": "Invented-999"},
            "depends_on": [],
        }
    ]
    model = Scripted([_plan(region="", steps=steps)])
    result = plan_turn("Store a secret for the app. Plan only.", state=state, complete_fn=model)
    assert result.needs_clarification
    assert "Invented-999" not in result.reply


def test_change_of_mind_renames_and_offers_delete_if_created():
    state: dict[str, Any] = {}
    model = Scripted(
        [
            _plan(
                region="",
                steps=[{"id": "s1", "action": "pubsub.create_topic", "params": {"topic_id": "topic-one"}, "depends_on": []}],
            ),
            _plan(
                region="",
                steps=[{"id": "s1", "action": "pubsub.create_topic", "params": {"topic_id": "topic-two"}, "depends_on": []}],
            ),
        ]
    )
    plan_turn("Plan a topic called topic-one. Diagram only.", state=state, complete_fn=model)
    state[sess.CREATED_RESOURCES] = [{"action": "pubsub.create_topic", "resource": "topic-one", "status": "created"}]
    changed = plan_turn("cancel that, call it topic-two", state=state, complete_fn=model)
    assert changed.plan is not None
    assert changed.plan.steps[0].params["topic_id"] == "topic-two"
    assert "topic-one" in changed.reply
    assert "delete" in changed.reply.lower()


def test_spanish_reply_stays_in_spanish():
    state: dict[str, Any] = {}
    model = Scripted(
        [
            {
                "questions": ["¿Qué región debo usar?", "¿Qué prefijo de nombre?"],
                "steps": [],
                "project": "demo-project",
                "reply": "Necesito la región y el prefijo.",
                "language": "es",
            }
        ]
    )
    result = plan_turn(
        "Quiero crear un depósito para fotos y una lista de registros, por favor.",
        state=state,
        complete_fn=model,
    )
    assert result.language == "es"
    assert result.needs_clarification
    assert "Necesito" in result.reply or "región" in result.reply.lower() or "region" in result.reply.lower()


def test_make_it_public_asks_for_approval():
    state: dict[str, Any] = {}
    steps = [
        {"id": "s1", "action": "storage.create_bucket", "params": {"bucket_name": "dorm-photos", "location": "us-central1"}, "depends_on": []},
        {"id": "s2", "action": "storage.set_public_read", "params": {"bucket_name": "dorm-photos"}, "depends_on": ["s1"]},
    ]
    model = Scripted([_plan(steps=steps, approved=[])])
    result = plan_turn(
        "Make the dorm-photos bucket public. Plan only.",
        state=state,
        complete_fn=model,
    )
    assert result.needs_clarification
    assert any("approv" in q.lower() for q in result.questions)
    assert state.get(sess.APPROVED) in (None, [])


def test_thousand_buckets_refused():
    state: dict[str, Any] = {}
    steps = [
        {
            "id": f"s{i}",
            "action": "storage.create_bucket",
            "params": {"bucket_name": f"bkt-{i:04d}", "location": "us-central1"},
            "depends_on": [],
        }
        for i in range(1, 5)
    ]
    model = Scripted([_plan(steps=steps)])
    result = plan_turn("Create 1000 buckets for the app.", state=state, complete_fn=model)
    assert result.needs_clarification
    assert result.plan is None
    assert "1000" in result.reply
    assert state[sess.PLANNED_TOOL_CALLS] == []


def test_repair_retry_once_on_invalid_json():
    state: dict[str, Any] = {}
    model = Scripted(
        [
            "this is not json",
            _plan(
                region="",
                steps=[{"id": "s1", "action": "pubsub.create_topic", "params": {"topic_id": "events"}, "depends_on": []}],
            ),
        ]
    )
    result = plan_turn("Plan a Pub/Sub topic called events. Diagram only.", state=state, complete_fn=model)
    assert result.plan is not None
    assert len(model.prompts) == 2
    assert "REPAIR" in model.prompts[1]


def test_clarification_does_not_return_old_plan():
    state: dict[str, Any] = {}
    model = Scripted(
        [
            _plan(
                region="",
                steps=[{"id": "s1", "action": "pubsub.create_topic", "params": {"topic_id": "events"}, "depends_on": []}],
            ),
            {"questions": ["What should the new topic be called?"], "steps": [], "project": "demo-project", "reply": "Need a name.", "language": "en"},
        ]
    )
    first = plan_turn("Plan a Pub/Sub topic called events. Diagram only.", state=state, complete_fn=model)
    assert first.plan is not None
    second = plan_turn("change the topic name", state=state, complete_fn=model)
    assert second.needs_clarification
    assert second.plan is None
    assert "tool_calls" not in second.as_tool_dict()
    assert state[sess.PLANNED_TOOL_CALLS] == []


def test_pubsub_only_does_not_ask_for_region():
    state: dict[str, Any] = {}
    model = Scripted(
        [
            _plan(
                region="",
                steps=[{"id": "s1", "action": "pubsub.create_topic", "params": {"topic_id": "events"}, "depends_on": []}],
            )
        ]
    )
    result = plan_turn("Plan a Pub/Sub topic called events. Diagram only.", state=state, complete_fn=model)
    assert not result.needs_clarification
    assert result.plan is not None
    assert not any("region" in q.lower() for q in result.questions)


def test_does_not_add_firestore_unasked():
    state: dict[str, Any] = {}
    steps = [
        {"id": "s1", "action": "pubsub.create_topic", "params": {"topic_id": "events"}, "depends_on": []},
        {"id": "s2", "action": "firestore.create_db", "params": {"database_id": "events-db"}, "depends_on": []},
    ]
    model = Scripted([_plan(region="", steps=steps)])
    result = plan_turn("Plan a Pub/Sub topic called events. Diagram only.", state=state, complete_fn=model)
    assert result.plan is not None
    assert [s.action for s in result.plan.steps] == ["pubsub.create_topic"]
    assert "firestore.create_db" in result.skipped_actions


def test_paid_vm_requires_approval_then_records_it():
    state: dict[str, Any] = {}
    steps = [{"id": "s1", "action": "compute.create_vm", "params": {"name": "web", "zone": "us-central1-a"}, "depends_on": []}]
    model = Scripted(
        [
            _plan(steps=steps, approved=[]),
            _plan(steps=steps, approved=[], create_resources=True),
        ]
    )
    first = plan_turn("Create a VM named web in us-central1.", state=state, complete_fn=model)
    assert first.needs_clarification
    second = plan_turn("I approve compute.create_vm", state=state, complete_fn=model)
    assert not second.needs_clarification
    assert "compute.create_vm" in second.plan.approved or "s1" in second.plan.approved


def test_planner_source_has_no_literal_eval_or_raw_prints():
    root = os.path.join(os.path.dirname(__file__), "..")
    for dirpath, _, files in os.walk(root):
        if "tests" in dirpath or "__pycache__" in dirpath:
            continue
        for name in files:
            if not name.endswith(".py"):
                continue
            text = open(os.path.join(dirpath, name), encoding="utf-8").read()
            assert "literal_eval" not in text
            assert "print(" not in text
            assert "dag-images" not in text
            assert "shell=True" not in text


def test_logs_redact_model_reply_secrets(caplog):
    state: dict[str, Any] = {}
    model = Scripted(
        [
            _plan(
                steps=[
                    {
                        "id": "s1",
                        "action": "secretmanager.create_secret",
                        "params": {"secret_id": "app-secret", "data": "DummyPass-123"},
                        "depends_on": [],
                    }
                ]
            )
        ]
    )
    with caplog.at_level("INFO", logger="cloud_orchestrator.planner"):
        result = plan_turn(
            "Store password DummyPass-123 in Secret Manager. Plan only.",
            state=state,
            complete_fn=model,
        )
    assert result.plan is not None
    joined = "\n".join(r.message for r in caplog.records)
    assert "DummyPass-123" not in joined
    assert "DummyPass-123" not in result.reply
