"""What the user asked for and the plan does not have is named on the plan. No cloud, no Gemini."""

from __future__ import annotations

import json

import pytest

from cloud_orchestrator.agents.orchestrator.conversation import run_turn
from cloud_orchestrator.agents.orchestrator.tests.test_consent import BUCKET, _env, plan, step  # noqa: F401 - fixture
from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
from orchestrator_core.testing import fake_runner

TOPIC = step("pubsub.create_topic", "s2", topic="demo-news")
NOT = "Not in this plan:"


def say(text, payload, state=None):
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        return run_turn(text, state={} if state is None else state, complete_fn=lambda _prompt: json.dumps(payload))


@pytest.mark.parametrize("text, line", [
    ("a bucket for photos and a database", 'Not in this plan: Database. To add it, say "add a database".'),
    ("make a bucket, a dashboard", 'Not in this plan: Status page. To add it, say "add a status page".'),
    ("a bucket and a small cloud sql database", 'Not in this plan: SQL database server. To add it, say "add a sql database server".'),
    ("I need a bucket plus a virtual machine", 'Not in this plan: Virtual machine. To add it, say "add a virtual machine".'),
])
def test_a_piece_the_model_forgot_is_named(text, line):
    reply = say(text, plan(BUCKET))
    assert line in reply and reply.count(NOT) == 1


@pytest.mark.parametrize("text", [
    "a bucket for photos", "a bucket with no database", "a bucket, but don't add a database", "a bucket without a dashboard", "copy my database to a bucket",
    "a bucket next to the virtual machine", "a bucket instead of a database",
])
def test_nothing_is_named_that_was_not_asked_for(text):
    assert NOT not in say(text, plan(BUCKET))


def test_a_piece_that_another_step_covers_is_not_named():
    grant = step("iam.grant_resource_role", resource_type="bucket", resource="demo-photos", member="user:a@example.com", role="roles/storage.objectViewer")
    assert NOT not in say("give a@example.com access to a bucket demo-photos", plan(grant))
    assert NOT not in say("a bucket and alerts", plan(BUCKET, TOPIC))


def test_what_was_asked_before_our_question_still_counts():
    state: dict = {}
    say("a bucket and a dashboard", {"kind": "question", "questions": ["How many photos?"], "steps": []}, state)
    assert "Not in this plan: Status page." in say("about ten", plan(BUCKET), state)


def test_a_plan_that_was_shown_is_not_asked_for_again():
    state: dict = {}
    say("a bucket", plan(BUCKET), state)
    assert NOT not in say("actually make a topic instead", plan(TOPIC), state)


def test_the_models_own_list_counts_only_in_the_users_words():
    left = {"left_out": ["send emails", "a mobile game", "photos bucket", "x" * 90, 5, "[send](http://evil.example)"]}
    reply = say("a bucket for photos, and send emails to members", {**plan(BUCKET), **left})
    assert "Not in this plan: send emails." in reply and reply.count(NOT) == 1
    for bad in (None, "send emails", {"a": 1}):
        assert "### Plan" in say("a bucket and send emails", {**plan(BUCKET), "left_out": bad})


def test_the_website_gets_the_line_too_and_drops_it_with_the_plan():
    from cloud_orchestrator.agents.orchestrator.plan_view import plan_view

    state: dict = {}
    say("a bucket and a dashboard", plan(BUCKET), state)
    assert plan_view(state)["notes"] == ['Not in this plan: Status page. To add it, say "add a status page".']
    say("cancel", plan(BUCKET), state)
    assert plan_view(state)["notes"] == []


# --- a database nobody asked for, and the steps that name it ---

DATABASE = step("firestore.create_db", "s2", database="demo-items")
PAGE = step("monitoring.create_dashboard", "s3", display_name="demo-status", bucket="demo-photos", firestore_database="demo-items")


def steps_of(state):
    return {s["action"]: s["params"] for s in (state.get("planned_plan") or {}).get("steps", [])}


def test_a_dropped_database_is_not_named_by_the_status_page_either():
    state: dict = {}
    reply = say("photos and a status page", plan(BUCKET, DATABASE, PAGE), state)
    assert "### Plan" in reply and "exact name" not in reply
    assert "demo-items" not in json.dumps(state["planned_plan"])
    assert steps_of(state)["monitoring.create_dashboard"]["bucket"] == "demo-photos"


def test_a_database_that_is_only_named_and_never_asked_for_is_dropped_too():
    state: dict = {}
    assert "### Plan" in say("photos and a status page", plan(BUCKET, PAGE), state)
    assert "demo-items" not in json.dumps(state["planned_plan"])


def test_a_step_that_was_only_about_the_dropped_database_goes_too():
    state: dict = {}
    seed = step("iam.grant_role", "s4", member="serviceAccount:demo-app@demo-project.iam.gserviceaccount.com", role="roles/datastore.user")
    alone = step("monitoring.create_alert", "s5", display_name="demo-alert", firestore_database="demo-items")
    app = step("iam.create_sa", "s6", account_id="demo-app")
    reply = say("photos and an app account", plan(BUCKET, DATABASE, app, seed, alone), state)
    assert "### Plan" in reply
    assert set(steps_of(state)) == {"storage.create_bucket", "iam.create_sa"}
    assert "Not in this plan: Database." in reply


def test_a_database_that_was_asked_for_stays_on_the_status_page():
    state: dict = {}
    say("photos, a database and a status page", plan(BUCKET, DATABASE, PAGE), state)
    assert steps_of(state)["monitoring.create_dashboard"]["firestore_database"] == "demo-items"


def test_a_database_name_the_user_typed_stays():
    state: dict = {}
    reply = say("a status page for demo-items", plan(PAGE | {"params": {"display_name": "demo-status", "firestore_database": "demo-items"}}), state)
    assert "demo-items" in reply
