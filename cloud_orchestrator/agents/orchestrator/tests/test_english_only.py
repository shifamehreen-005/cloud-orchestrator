"""The chat works in English only, and a plan shows no raw code and no words of the model's own. No cloud, no Gemini."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from orchestrator_core.plain_words import purpose

from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator import agent
from cloud_orchestrator.agents.orchestrator.conversation import reply_from_state
from cloud_orchestrator.agents.orchestrator.plan_view import plan_view
from cloud_orchestrator.agents.orchestrator.tests.test_consent import BUCKET, VM, Chat, _env, plan, step  # noqa: F401
from cloud_orchestrator.agents.planner_agent import planner
from cloud_orchestrator.agents.planner_agent import session as sess

SAM = "sam@example.com"
ENGLISH_ONLY = "I only work in English for now. Tell me in English what you want to set up."
NOT_ENGLISH = {"kind": "not_english", "steps": [], "questions": [], "reply": ""}
SHARE = step("iam.grant_resource_role", resource_type="bucket", resource="demo-photos", member=f"user:{SAM}", role="roles/storage.objectViewer")
NO_SPEND = "I can't see how much this project has spent."


# Another language --------------------------------------------------------------


@pytest.mark.parametrize("label", [NOT_ENGLISH, {**plan(BUCKET), "kind": "not_english"}])
def test_a_message_in_another_language_gets_one_line_and_nothing_else(label):
    chat = Chat()
    assert chat.say("quiero guardar fotos", label) == ENGLISH_ONLY
    assert chat.changes == [] and consent.waiting_plan(chat.state) is None
    assert "quiero guardar fotos" not in planner._conversation_text(chat.state)


@pytest.mark.parametrize("text", ["sí", "si", "vale", "adelante", "oui", "ja", "sí, acepto el costo", "apruebo todo", "acepto el costo y apruebo s1"])
def test_another_language_is_never_a_yes(text):
    chat = Chat()
    chat.say("a small computer", plan(VM))
    waiting = dict(chat.state[consent.WAITING])
    assert consent.decide(text, chat.state).kind == consent.ASK_MODEL
    assert not consent.reads_as_yes(text, chat.state)
    assert chat.say(text, NOT_ENGLISH) == ENGLISH_ONLY
    assert chat.changes == []
    assert chat.state[consent.WAITING] == waiting  # The plan still waits for a yes in English.


@pytest.mark.parametrize("text", [f"comparte mis fotos con {SAM}", f"dale acceso a {SAM}", f"nunca le des acceso de editor a {SAM}"])
def test_another_language_never_names_who_gets_in(text):
    """Also when the model gives it the wrong label."""
    chat = Chat()
    chat.say(text, plan(BUCKET, SHARE))
    assert consent.waiting_plan(chat.state) is None and chat.changes == []


def test_another_language_never_opens_something_to_everyone():
    chat = Chat()
    chat.say("quiero que cualquiera vea mis fotos en internet, público", plan(BUCKET, step("storage.set_public_read", bucket="demo-photos")))
    assert consent.waiting_plan(chat.state) is None and chat.changes == []


def test_the_model_is_told_to_answer_in_english():
    prompt = planner._system_prompt("photos")
    assert "Always answer in simple English." in prompt and "not_english" in prompt


# What a plan says --------------------------------------------------------------


def test_a_plan_has_no_code_block_and_no_progress_line():
    chat = Chat()
    reply = chat.say("a place for photos", plan(BUCKET))
    assert "demo-photos" in reply
    assert "mermaid" not in reply and "Building" not in reply and "Progress" not in reply
    assert chat.state[sess.DIAGRAM_MERMAID]  # The page draws its own blocks from the plan.


def _spoken(state: dict, app_name: str) -> str:
    state[sess.PLAN_TURN_ID] = "turn"
    ctx = SimpleNamespace(state=state, session=SimpleNamespace(app_name=app_name), invocation_id="turn", user_content=None)
    [part] = agent.speak(ctx).content.parts
    return part.text


def test_only_adk_web_gets_the_diagram():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    assert agent.app.name == agent.ADK_WEB
    assert "```mermaid" in _spoken(chat.state, agent.ADK_WEB)
    assert "```mermaid" not in _spoken(chat.state, "cloud-orchestrator-ui")


def test_adk_web_gets_no_diagram_without_a_plan():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.say("what is a bucket", {"kind": "answer", "reply": "A bucket holds files."})
    assert "```mermaid" not in reply_from_state(chat.state, diagram=True)


def test_the_spending_line_is_said_once_in_a_chat(monkeypatch):
    from cloud_orchestrator.agents.guard_agent import guard

    reasons = ["Could not list budgets (read-only). Spend is unknown. ", f"No budget covers project {BUCKET['id']}."]
    monkeypatch.setattr(guard, "check_plan", lambda _plan: {"status": "WARN", "reasons": reasons})
    chat = Chat()
    assert NO_SPEND in chat.say("a place for photos", plan(BUCKET))
    assert NO_SPEND in plan_view(chat.state)["warnings"]
    assert NO_SPEND in plan_view(chat.state)["warnings"]  # The page may read the same plan twice.
    second = chat.say("and a computer", plan(BUCKET, VM))
    assert NO_SPEND not in second and NO_SPEND not in plan_view(chat.state)["warnings"]
    assert "No budget watches this project" in second  # The other warnings stay.


def test_the_words_of_the_model_never_say_what_a_piece_is_for():
    chat = Chat()
    reply = chat.say("a place for photos", plan({**BUCKET, "why": "Create a free storage bucket, secure"}))
    [piece] = plan_view(chat.state)["plan_steps"]
    assert piece["why"] == purpose("storage.create_bucket") and purpose("storage.create_bucket") in reply
    assert "secure" not in reply.lower() and "free storage" not in reply.lower()


def test_a_follow_up_still_adds_to_the_plan():
    topic = step("pubsub.create_topic", topic="hello")
    sub = step("pubsub.create_subscription", "s2", topic="hello", subscription="hello-sub")
    chat = Chat()
    chat.say("make a topic called hello", plan(topic))
    reply = chat.say("also add a subscription", plan(topic, {**sub, "depends_on": ["s1"]}))
    assert "### Plan" in reply and "hello-sub" in reply
    assert "hello-sub" in chat.say("yes") and any("hello-sub" in str(c) for c in chat.changes)
