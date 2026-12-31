"""The chat and the website say the same thing about a plan: its cost and how to agree."""

from __future__ import annotations

import re

import pytest

from orchestrator_core import costs
from orchestrator_core.plan import PlanStep
from orchestrator_core.services import cloud_sql

from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator.plan_view import plan_view
from cloud_orchestrator.agents.orchestrator.tests.test_consent import (  # noqa: F401
    BUCKET, DELETE, PROJECT, VM, Chat, _env, plan, step,
)

SMALL = "Cost: usually $0 for a small test, within Google's monthly free limits."
DONE = "When you're done, remove everything so you don't keep paying."
SMALL_ES = "Costo: normalmente $0 para una prueba pequeña, dentro de los límites gratuitos mensuales de Google."
DONE_ES = "Cuando termines, borra todo para no seguir pagando."

SQL = step("cloud_sql.create_instance", "s4", instance="demo-sql", root_password="DummyPass-123")
GKE = step("gke.create_autopilot_cluster", "s5", cluster_name="demo-gke")
DB = step("firestore.create_db", "s6", database="demo-db")
TOPIC = step("pubsub.create_topic", "s7", topic="demo-found")
PLANS = {
    "small": [BUCKET],
    "paid": [VM],
    "destructive": [DELETE],
    "mixed": [BUCKET, VM, DELETE],
    "many": [step("storage.delete_bucket", f"remove-old-bucket-{i}", bucket=f"demo-old-{i}") for i in range(30)],
}


def steps_of(*raw):
    return [PlanStep.model_validate(s) for s in raw]


# --- agree_text ---------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "es"])
@pytest.mark.parametrize("name", PLANS)
def test_the_offered_words_build_the_plan(name, language):
    chat = Chat()
    chat.say("a place for photos", plan(*PLANS[name]))
    steps = consent.waiting_plan(chat.state).steps
    words = consent.agree_text(steps, language)
    decision = consent.decide(words, chat.state)
    assert decision.kind == consent.BUILD
    assert decision.spanish is (language == "es")
    assert f"**{words}**" in consent.how_to_agree(steps, language)


def test_the_exact_words():
    assert consent.agree_text(steps_of(BUCKET), "en") == "yes"
    assert consent.agree_text(steps_of(BUCKET), "es") == "sí"
    assert consent.agree_text(steps_of(VM), "en") == "yes, I accept the cost"
    assert consent.agree_text(steps_of(VM, DELETE), "en") == "yes, I accept the cost and I approve s3"


# --- the snapshot part --------------------------------------------------------


def test_a_waiting_plan_is_described_in_plain_words():
    chat = Chat()
    reply = chat.say("a bucket and a vm", plan(BUCKET, VM, DELETE))
    view = plan_view(chat.state)
    assert [p["id"] for p in view["plan_steps"]] == ["s1", "s2", "s3"]
    bucket, vm, old = view["plan_steps"]
    assert bucket == {
        "id": "s1", "label": "Storage bucket", "name": "demo-photos", "why": "Keeps photos and other files",
        "cost": "free", "cost_text": "usually $0 for a small test", "destructive": False,
        "removes": False, "facts": [], "approval": "", "grant": None, "secrets": [],
    }
    assert (vm["cost"], vm["destructive"], vm["name"]) == ("paid", False, "demo-vm")
    assert (old["cost"], old["destructive"]) == ("free", True)
    assert view["agree_text"] == "yes, I accept the cost and I approve s3"
    assert view["agree_text"] in reply and view["cost_line"] in reply
    assert view["blocked"] is None


def test_nothing_waiting_means_nothing_to_agree_to():
    empty = {"plan_steps": [], "cost_line": "", "notes": [], "warnings": [], "agree_text": "", "plan_id": "", "plan_hash": "", "blocked": None}
    assert plan_view({}) == empty
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.say("yes")
    assert plan_view(chat.state)["agree_text"] == ""
    chat.say("a place for photos", plan(BUCKET))
    chat.say("no")
    assert plan_view(chat.state) == empty


def test_a_question_hides_the_old_plan_but_an_answer_keeps_it():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.say("what is a bucket", {"kind": "answer", "reply": "A bucket holds files."})
    view = plan_view(chat.state)
    assert view["agree_text"] == "yes" and len(view["plan_steps"]) == 1
    chat.say("and a list", {"kind": "question", "questions": ["What should the list hold?"]})
    assert plan_view(chat.state)["agree_text"] == ""
    assert plan_view(chat.state)["plan_steps"] == []


def test_a_blocked_plan_says_why_and_offers_no_yes():
    def no_billing(cloud):
        cloud.on("gcloud", "billing", "projects", "describe", stdout='{"billingEnabled": false}')

    chat = Chat(no_billing)
    reply = chat.say("a place for photos", plan(BUCKET))
    view = plan_view(chat.state)
    assert view["blocked"]["code"] == "no_billing"
    assert view["blocked"]["reason"] == "Google has paused billing on this project."
    assert view["blocked"]["next"] == (
        "If your free trial ended, upgrade to a paid account, then try again: https://console.cloud.google.com/billing")
    assert view["blocked"]["reason"] in reply and view["cost_line"] in reply
    assert view["agree_text"] == ""
    assert len(view["plan_steps"]) == 1


# --- the cost line ------------------------------------------------------------


def test_a_small_plan_is_usually_zero():
    line = costs.cost_line(steps_of(BUCKET), "en")
    assert line == f"{SMALL} {DONE}"
    assert costs.cost_line(steps_of(BUCKET), "es") == f"{SMALL_ES} {DONE_ES}"


def test_known_prices_come_with_their_source():
    line = costs.cost_line(steps_of(SQL, BUCKET), "en")
    assert line.startswith("Cost: SQL database server can cost money even when nobody uses it.")
    assert "starts at about $8 a month ($0.0105 an hour), storage extra" in line
    assert "https://cloud.google.com/sql/docs/mysql/pricing" in line
    assert line.endswith(DONE)
    gke = costs.cost_line(steps_of(GKE), "en")
    assert "$0.10 an hour for each cluster, computing extra" in gke
    assert "https://cloud.google.com/kubernetes-engine/pricing" in gke
    assert costs.PRICES_CHECKED == "2026-12-30"
    # The price above is for this size.
    assert cloud_sql.DEFAULT_TIER == "db-f1-micro"


@pytest.mark.parametrize("language,words", [("en", "Check the price first"), ("es", "Mira el precio primero")])
def test_an_unknown_price_is_never_invented(language, words):
    line = costs.cost_line(steps_of(VM), language)
    assert f"[{words}](https://cloud.google.com/" in line
    assert "$" not in line


def test_every_paid_action_has_a_line_without_a_made_up_price():
    from orchestrator_core.registry import all_actions

    for name, action in all_actions().items():
        line = costs.cost_line([{"id": "s1", "action": name, "params": {}}], "en")
        if costs.removes(name):
            assert line == ""  # Taking something away has no cost.
            continue
        assert line.startswith("Cost: ") and line.endswith(DONE)
        if action.cost.value == "paid" and not action.destructive:
            assert "can cost money" in line and "https://cloud.google.com/" in line
            assert ("$" in line) is (name in costs.PRICES)


@pytest.mark.parametrize("piece, cheaper", [(SQL, "Firestore"), (VM, "Cloud Run"), (GKE, "Cloud Run")])
def test_a_paid_piece_names_the_cheaper_one_we_can_make(piece, cheaper):
    assert cheaper in costs.cost_line(steps_of(piece), "en") and cheaper in costs.cost_line(steps_of(piece), "es")
    assert cheaper not in costs.cost_line(steps_of(BUCKET), "en")


def test_the_cheaper_piece_is_not_offered_when_it_is_in_the_plan():
    assert "instead" not in costs.cost_line(steps_of(SQL, DB), "en")


def test_a_second_database_can_cost_money():
    extra = "If this project already has a database, a second one can cost money."
    assert extra in costs.cost_line(steps_of(DB), "en")
    assert extra not in costs.cost_line(steps_of(BUCKET), "en")
    assert "una segunda puede costar dinero" in costs.cost_line(steps_of(DB), "es")


@pytest.mark.parametrize(
    "text,raw,expected",
    [
        ("a place for photos", BUCKET, f"{SMALL} {DONE}"),
        ("a small computer", VM, "Virtual machine can cost money even when nobody uses it."),
        ("¿puedes crear un lugar para fotos?", BUCKET, f"{SMALL_ES} {DONE_ES}"),
        ("¿puedes crear una máquina?", VM, "Máquina virtual puede costar dinero aunque nadie la use."),
    ],
)
def test_the_chat_says_the_cost_before_the_yes(text, raw, expected):
    reply = Chat().say(text, plan(raw))
    agree = max(reply.find("**yes"), reply.find("**sí"))
    assert 0 < reply.index(expected) < agree
    assert not re.search(r"\| (free|gratis|paid|de pago) \|", reply)


# --- honest words about messages ----------------------------------------------


def test_a_topic_does_not_promise_an_email():
    chat = Chat()
    raw = plan(TOPIC)
    raw["steps"][0] = {**TOPIC, "why": "Emails you when something is found"}
    reply = chat.say("alert me when something is found", raw)
    assert "Emails you" not in reply
    assert "pass a message along. Your app still has to send the email or text." in reply
    topic = next(p for p in plan_view(chat.state)["plan_steps"] if p["name"] == "demo-found")
    assert topic["why"].endswith("Your app still has to send the email or text.")
