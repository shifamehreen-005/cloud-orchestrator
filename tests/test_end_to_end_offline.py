"""Dorm lost-and-found, end to end, offline.

Scripted Gemini replies drive the planner. Guard and worker talk only to
fake_runner. The dummy password must not appear in replies, summaries, or
command arguments.
"""

from __future__ import annotations

import json
from typing import Any

from orchestrator_core.registry import discover
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.guard_agent.tools.check import check_plan
from cloud_orchestrator.agents.planner_agent.planner import plan_turn
from cloud_orchestrator.agents.orchestrator.tests.test_consent import shown
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.worker_hub_agent.execute_plan import (
    execute_plan,
    format_worker_reply,
)

PROJECT = "demo-project"
PREFIX = "dorm"
PASSWORD = "DummyPass-123"
REGION = "us-central1"
BILLING = "ABC123-DEF456-789ABC"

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
    {
        "id": "s1",
        "action": "storage.create_bucket",
        "params": {"bucket": f"{PREFIX}-photos", "location": REGION},
        "depends_on": [],
    },
    {
        "id": "s2",
        "action": "pubsub.create_topic",
        "params": {"topic": f"{PREFIX}-found"},
        "depends_on": [],
    },
    {
        "id": "s3",
        "action": "pubsub.create_subscription",
        "params": {"subscription": f"{PREFIX}-found-sub", "topic": f"{PREFIX}-found"},
        "depends_on": ["s2"],
    },
    {
        "id": "s4",
        "action": "firestore.create_db",
        "params": {"database": f"{PREFIX}-items", "location": REGION},
        "depends_on": [],
    },
    {
        "id": "s5",
        "action": "iam.create_sa",
        "params": {"account_id": f"{PREFIX}-app", "display_name": "Dorm app"},
        "depends_on": [],
    },
    {
        "id": "s6",
        "action": "iam.grant_role",
        "params": {
            "member": f"serviceAccount:{PREFIX}-app@{PROJECT}.iam.gserviceaccount.com",
            "role": "roles/datastore.user",
        },
        "depends_on": ["s5"],
    },
    {
        "id": "s7",
        "action": "secret_manager.create_secret",
        "params": {"secret_id": f"{PREFIX}-db-password", "value": PASSWORD},
        "depends_on": [],
    },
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

EXPECTED_ACTIONS = [step["action"] for step in DORM_STEPS]
OK_STATUSES = {"created", "exists_owned", "updated", "deleted", "ok"}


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
                "billingEnabled": True,
                "billingAccountName": f"billingAccounts/{BILLING}",
            }
        ),
    )
    fr.on("gcloud", "billing", "budgets", "list", stdout="[]")
    fr.on("gcloud", "services", "list", stdout="[]")
    fr.on(
        "gcloud",
        "firestore",
        "databases",
        "describe",
        returncode=1,
        stderr="NOT_FOUND: database does not exist",
    )
    fr.on("gcloud", "iam", "service-accounts", "list", stdout="[]")
    fr.on("gcloud", "projects", "get-iam-policy", stdout="{}")
    fr.on(
        "gcloud",
        "secrets",
        "describe",
        returncode=1,
        stderr="NOT_FOUND: secret was not found",
    )
    fr.on("gcloud", "monitoring", "dashboards", "list", stdout="[]")
    fr.on(
        "gcloud",
        "pubsub",
        "topics",
        "describe",
        stdout=json.dumps({"name": f"projects/{PROJECT}/topics/{PREFIX}-found"}),
    )


def _blob(*parts: Any) -> str:
    return json.dumps(parts, default=str)


def test_dorm_request_end_to_end_offline(monkeypatch):
    discover()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", PROJECT)
    monkeypatch.delenv("NAME_PREFIX", raising=False)
    monkeypatch.delenv("ALLOWED_PROJECTS", raising=False)
    monkeypatch.delenv("DRY_RUN", raising=False)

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
                    "Who will use it?",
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
    outputs: list[str] = []

    with fake_runner(strict=False) as runner:
        _happy_cloud(runner)

        first = plan_turn(DORM_FIRST, state=state, complete_fn=model)
        outputs.append(first.reply)
        assert first.needs_clarification
        assert first.plan is None
        asked = " ".join(first.questions).lower() + " " + first.reply.lower()
        assert "region" not in asked
        assert "prefix" not in asked
        assert "who will use it" in asked and "password" not in asked
        assert runner.commands == []

        second = plan_turn(DORM_ANSWERS, state=state, complete_fn=model)
        outputs.append(second.reply)
        assert not second.needs_clarification, second.reply
        assert second.plan is not None
        assert second.create_resources is False
        assert [step.action for step in second.plan.steps] == EXPECTED_ACTIONS
        assert "```mermaid" in second.reply or second.diagram_mermaid

        shown(state)
        assert plan_turn("yes, I approve s6", state=state, complete_fn=model).create_resources is True

        report = check_plan(state[sess.PLANNED_PLAN])
        outputs.append(json.dumps(report, default=str))
        assert str(report.get("status") or "").upper() != "BLOCK", report

        summary = execute_plan(
            state[sess.PLANNED_PLAN], typed={"s7": {"value": PASSWORD}}
        )
        reply = format_worker_reply(summary)
        outputs.extend([json.dumps(summary, default=str), reply])

        assert summary.get("success") is True, summary
        results = summary.get("results") or []
        assert len(results) == 8
        assert {item.get("action") for item in results} == set(EXPECTED_ACTIONS)
        for item in results:
            assert item.get("status") in OK_STATUSES, item

        resources = {item.get("resource") for item in results}
        assert f"{PREFIX}-photos" in resources
        assert f"{PREFIX}-found" in resources
        assert f"{PREFIX}-found-sub" in resources
        assert f"{PREFIX}-items" in resources
        assert f"{PREFIX}-db-password" in resources
        assert any(PREFIX in str(name) and "iam.gserviceaccount.com" in str(name) for name in resources)

        command_blob = _blob(runner.commands, [call.get("args") for call in runner.calls])
        output_blob = "\n".join(outputs)
        assert PASSWORD not in output_blob
        assert PASSWORD not in command_blob
        stdin_values = [call.get("stdin") for call in runner.calls if call.get("stdin")]
        assert any(PASSWORD in str(value) for value in stdin_values)

        for call in runner.calls:
            joined = " ".join(call["args"])
            assert PASSWORD not in joined
            assert "shell" not in joined
