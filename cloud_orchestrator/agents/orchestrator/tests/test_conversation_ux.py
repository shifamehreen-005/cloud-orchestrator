"""Scripted Gemini dorm and multi-turn flows. User-visible text stays single-voice."""

from __future__ import annotations

import json
from typing import Any

from orchestrator_core.events import subscribe
from orchestrator_core.registry import discover
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.orchestrator.conversation import run_turn
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.worker_hub_agent.execute_plan import reset_execution_state

PROJECT = "demo-project"
PREFIX = "dorm"
PASSWORD = "DummyPass-123"
REGION = "us-central1"

DORM_FIRST = (
    "I run a dorm lost-and-found. Please set up the Google Cloud backend in "
    f"project {PROJECT} so students can upload photos of found items, keep a "
    "record of each item, notify whoever is listening for new finds, give "
    "the app its own account, store the database password safely, and give "
    "me a page to see if it is working."
)
DORM_ANSWERS = (
    f"Project {PROJECT}, region {REGION}, prefix {PREFIX}, password {PASSWORD}. "
    "Yes, create them."
)

DORM_STEPS = [
    {"id": "s1", "action": "storage.create_bucket", "params": {"bucket": f"{PREFIX}-photos", "location": REGION}, "depends_on": []},
    {"id": "s2", "action": "pubsub.create_topic", "params": {"topic": f"{PREFIX}-found"}, "depends_on": []},
    {"id": "s3", "action": "pubsub.create_subscription", "params": {"subscription": f"{PREFIX}-found-sub", "topic": f"{PREFIX}-found"}, "depends_on": ["s2"]},
    {"id": "s4", "action": "firestore.create_db", "params": {"database": f"{PREFIX}-items", "location": REGION}, "depends_on": []},
    {"id": "s5", "action": "iam.create_sa", "params": {"account_id": f"{PREFIX}-app", "display_name": "Dorm app"}, "depends_on": []},
    {
        "id": "s6",
        "action": "iam.grant_role",
        "params": {
            "member": f"serviceAccount:{PREFIX}-app@{PROJECT}.iam.gserviceaccount.com",
            "role": "roles/datastore.user",
        },
        "depends_on": ["s5"],
    },
    {"id": "s7", "action": "secret_manager.create_secret", "params": {"secret_id": f"{PREFIX}-db-password", "value": PASSWORD}, "depends_on": []},
    {
        "id": "s8",
        "action": "monitoring.create_dashboard",
        "params": {
            "display_name": f"{PREFIX}-status",
            "bucket": f"{PREFIX}-photos",
            "topic": f"{PREFIX}-found",
            "firestore_database": f"{PREFIX}-items",
        },
        "depends_on": ["s1", "s2", "s4"],
    },
]


class Scripted:
    def __init__(self, replies: list[Any]):
        self.replies = list(replies)

    def __call__(self, prompt: str) -> str:
        if not self.replies:
            raise AssertionError("scripted model ran out of replies")
        item = self.replies.pop(0)
        if isinstance(item, str):
            return item
        return json.dumps(item)


def _happy_cloud(fr) -> None:
    fr.on("gcloud", "auth", "list", stdout=json.dumps([{"account": "user@example.com", "status": "ACTIVE"}]))
    fr.on(
        "gcloud",
        "projects",
        "describe",
        stdout=json.dumps({"projectId": PROJECT, "projectNumber": "123456789012", "lifecycleState": "ACTIVE"}),
    )
    fr.on(
        "gcloud",
        "billing",
        "projects",
        "describe",
        stdout=json.dumps(
            {
                "projectId": PROJECT,
                "billingEnabled": True,
                "billingAccountName": "billingAccounts/ABC123-DEF456-789ABC",
            }
        ),
    )
    fr.on("gcloud", "billing", "budgets", "list", stdout="[]")
    fr.on("gcloud", "services", "list", stdout="[]")
    fr.on("gcloud", "firestore", "databases", "describe", returncode=1, stderr="NOT_FOUND: database does not exist")
    fr.on("gcloud", "iam", "service-accounts", "list", stdout="[]")
    fr.on("gcloud", "projects", "get-iam-policy", stdout="{}")
    fr.on("gcloud", "secrets", "describe", returncode=1, stderr="NOT_FOUND: secret was not found")
    fr.on("gcloud", "monitoring", "dashboards", "list", stdout="[]")
    fr.on(
        "gcloud",
        "pubsub",
        "topics",
        "describe",
        stdout=json.dumps({"name": f"projects/{PROJECT}/topics/{PREFIX}-found"}),
    )


def _assert_user_voice(text: str) -> None:
    lowered = text.lower()
    assert PASSWORD not in text
    assert "planner_agent" not in lowered
    assert "guard_agent" not in lowered
    assert "worker_hub" not in lowered
    assert "needs_clarification" not in lowered
    assert '{"' not in text
    assert "tool_calls" not in lowered
    # Helper role names must not appear as chat speakers.
    for banned in ("planner:", "guard:", "worker:", "the planner", "the guard", "the worker"):
        assert banned not in lowered


def test_adk_agent_tool_is_available():
    from google.adk.tools.agent_tool import AgentTool

    assert AgentTool is not None
    try:
        from google.adk.tools import AgentTool as Short  # noqa: F401
        short_ok = True
    except ImportError:
        short_ok = False
    # google-adk 2.17.1 exports AgentTool. This repo does not use it: the
    # nested session cannot resume a confirmation pause, and helpers share state.
    assert short_ok is True


def test_dorm_flow_asks_then_builds_results_card(monkeypatch):
    discover()
    reset_execution_state()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", PROJECT)
    monkeypatch.delenv("NAME_PREFIX", raising=False)
    monkeypatch.delenv("ALLOWED_PROJECTS", raising=False)
    monkeypatch.delenv("DRY_RUN", raising=False)

    events = []
    unsubscribe = subscribe(events.append)
    model = Scripted(
        [
            {
                "project": PROJECT,
                "region": "",
                "name_prefix": "",
                "create_resources": False,
                "steps": [],
                "questions": [
                    "Which region should I use?",
                    "What name prefix should I use?",
                    "What password should I store?",
                    "Which extra unused question should be dropped?",
                ],
                "approved": [],
                "reply": "I need the region, prefix, and password.",
                "language": "en",
            },
            {
                "project": PROJECT,
                "region": REGION,
                "name_prefix": PREFIX,
                "create_resources": True,
                "steps": DORM_STEPS,
                "questions": [],
                "approved": [],
                "reply": "Plan ready.",
                "language": "en",
            },
        ]
    )
    state: dict[str, Any] = {}
    try:
        with fake_runner(strict=False) as runner:
            _happy_cloud(runner)
            first = run_turn(DORM_FIRST, state=state, complete_fn=model)
            _assert_user_voice(first)
            assert "region" in first.lower()
            assert "prefix" in first.lower()
            assert "password" in first.lower()
            assert first.count("?") <= 3 or first.lower().count("which") + first.lower().count("what") <= 4
            numbered = [line for line in first.splitlines() if line[:2] in {"1.", "2.", "3.", "4."}]
            assert 1 <= len(numbered) <= 3
            assert "4." not in first
            assert runner.commands == []

            second = run_turn(DORM_ANSWERS, state=state, complete_fn=model)
            _assert_user_voice(second)
            assert "### Results" in second
            assert f"{PREFIX}-photos" in second
            assert "console.cloud.google.com" in second
            assert "photos of found items" in second or "upload photos" in second
            assert "Next steps" in second
            assert "Progress:" in second
            assert state.get(sess.WORKER_SUMMARY, {}).get("success") is True
            results = state.get(sess.WORKER_RESULTS) or []
            assert len(results) == 8
    finally:
        unsubscribe()

    kinds = {event.kind for event in events}
    assert "phase" in kinds
    assert "question" in kinds
    assert "plan" in kinds
    assert "summary" in kinds
    blob = "\n".join(event.message for event in events)
    assert PASSWORD not in blob


def test_plan_only_then_create(monkeypatch):
    discover()
    reset_execution_state()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", PROJECT)
    steps = [{"id": "s1", "action": "pubsub.create_topic", "params": {"topic": "events"}, "depends_on": []}]
    model = Scripted(
        [
            {
                "project": PROJECT,
                "region": "",
                "name_prefix": "events",
                "create_resources": False,
                "steps": steps,
                "questions": [],
                "approved": [],
                "reply": "Plan ready.",
                "language": "en",
            },
            {
                "project": PROJECT,
                "region": "",
                "name_prefix": "events",
                "create_resources": False,
                "steps": steps,
                "questions": [],
                "approved": [],
                "reply": "Creating now.",
                "language": "en",
            },
        ]
    )
    state: dict[str, Any] = {}
    with fake_runner(strict=False) as runner:
        _happy_cloud(runner)
        first = run_turn("Plan a Pub/Sub topic called events. Diagram only.", state=state, complete_fn=model)
        _assert_user_voice(first)
        assert "### Plan" in first
        assert "plan only" in first.lower() or "Nothing will be created" in first
        assert state.get(sess.CREATE_RESOURCES) is False

        second = run_turn("ok create it now", state=state, complete_fn=model)
        _assert_user_voice(second)
        assert "### Results" in second
        assert "events" in second
        assert "console.cloud.google.com/cloudpubsub" in second


def test_followup_subscription_and_spanish(monkeypatch):
    discover()
    reset_execution_state()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", PROJECT)
    topic = {"id": "s1", "action": "pubsub.create_topic", "params": {"topic": "hola"}, "depends_on": []}
    sub = {
        "id": "s2",
        "action": "pubsub.create_subscription",
        "params": {"topic": "hola", "subscription": "hola-sub"},
        "depends_on": ["s1"],
    }
    model = Scripted(
        [
            {
                "project": PROJECT,
                "region": "",
                "name_prefix": "",
                "create_resources": True,
                "steps": [topic],
                "questions": [],
                "approved": [],
                "reply": "Listo.",
                "language": "es",
            },
            {
                "project": PROJECT,
                "region": "",
                "name_prefix": "",
                "create_resources": True,
                "steps": [topic, sub],
                "questions": [],
                "approved": [],
                "reply": "Plan actualizado.",
                "language": "es",
            },
        ]
    )
    state: dict[str, Any] = {}
    with fake_runner(strict=False) as runner:
        _happy_cloud(runner)
        first = run_turn(
            "Quiero crear un tema de Pub/Sub llamado hola en el proyecto, por favor.",
            state=state,
            complete_fn=model,
        )
        _assert_user_voice(first)
        assert "Resultados" in first or "Progreso" in first or "hola" in first
        second = run_turn("También agrega una suscripción.", state=state, complete_fn=model)
        _assert_user_voice(second)
        assert "hola-sub" in second
        assert "Siguientes pasos" in second or "Resultados" in second


def test_four_message_answers_do_not_reask(monkeypatch):
    discover()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", PROJECT)
    model = Scripted(
        [
            {
                "questions": ["Which region should I use?", "What name prefix should I use?", "What password should I store?"],
                "steps": [],
                "project": PROJECT,
                "reply": "Need details.",
                "language": "en",
            },
            {
                "questions": ["Which region should I use?", "What name prefix should I use?", "What password should I store?"],
                "steps": [],
                "project": PROJECT,
                "reply": "Need details.",
                "language": "en",
            },
            {
                "questions": ["What name prefix should I use?", "What password should I store?"],
                "steps": [],
                "project": PROJECT,
                "reply": "Need details.",
                "language": "en",
            },
            {
                "questions": ["What password should I store?"],
                "steps": [],
                "project": PROJECT,
                "reply": "Need a password.",
                "language": "en",
            },
            {
                "project": PROJECT,
                "region": REGION,
                "name_prefix": PREFIX,
                "create_resources": False,
                "steps": DORM_STEPS,
                "questions": [],
                "approved": [],
                "reply": "Plan ready.",
                "language": "en",
            },
        ]
    )
    state: dict[str, Any] = {}
    with fake_runner(strict=False) as runner:
        _happy_cloud(runner)
        first = run_turn("Build a dorm lost-and-found with a live list of records and a password.", state=state, complete_fn=model)
        _assert_user_voice(first)
        second = run_turn("us-central1", state=state, complete_fn=model)
        _assert_user_voice(second)
        assert "which region" not in second.lower()
        third = run_turn("prefix dorm", state=state, complete_fn=model)
        _assert_user_voice(third)
        assert "prefix" not in third.lower() or "password" in third.lower()
        fourth = run_turn("password DummyPass-123", state=state, complete_fn=model)
        _assert_user_voice(fourth)
        fifth = run_turn("just show the plan", state=state, complete_fn=model)
        _assert_user_voice(fifth)
        assert "### Plan" in fifth
        assert PASSWORD not in fifth
