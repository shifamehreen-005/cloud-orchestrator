"""The plan shows everything the user agrees to, in the chat and on the page. No cloud, no Gemini."""

from __future__ import annotations

import json
import time

import pytest
from pydantic import BaseModel

from orchestrator_core import costs, plan_facts, registry
from orchestrator_core.messages import check_it_card, results_card
from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.services import cloud_sql
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator.plan_view import plan_view
from cloud_orchestrator.agents.orchestrator.tests.test_consent import (  # noqa: F401
    BUCKET, DELETE, NO_PLAN, PROJECT, VM, Chat, _env, plan, step,
)
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan

EMAIL = "sam@example.com"
OWNER = step("iam.grant_role", member=f"user:{EMAIL}", role="roles/owner")
SITE = step("cloud_run.deploy_service", service="demo-web", public=True)
EXPIRE = step("storage.set_lifecycle_rule", bucket="demo-photos", expire_after_days=1)
TTL = step("firestore.set_ttl", database="demo-db", collection="items", field="expireAt", expiration_offset="7d")
FIREWALL = step("vpc.create_firewall_rule", name="demo-fw", network="demo-net", allow=["tcp:443"], source_ranges=["0.0.0.0/0"])
SQL_OPEN = step("cloud_sql.set_authorized_network", instance="demo-sql", network="0.0.0.0/0")

# (step, what the plan must say in English, in Spanish)
RISKY = {
    "role": (OWNER, f"Gives `{EMAIL}` the role `roles/owner` on your whole project.", f"Da a `{EMAIL}` el rol `roles/owner` en todo tu proyecto."),
    "public": (SITE, "Anyone on the internet can open this.", "Cualquiera en internet puede abrir esto."),
    "expire": (EXPIRE, "Deletes every file 1 day after it was added, on its own.", "Borra cada archivo 1 día después de agregarlo, sin preguntar."),
    "ttl": (TTL, "Deletes records on its own 7 days after the time in `expireAt`.", "Borra registros, sin preguntar, 7 días después de la hora de `expireAt`."),
    "firewall": (FIREWALL, "Lets anyone on the internet (`0.0.0.0/0`) reach these ports: `tcp:443`.", "Permite que cualquiera en internet (`0.0.0.0/0`) llegue a estos puertos: `tcp:443`."),
    "sql": (SQL_OPEN, "Lets anyone on the internet (`0.0.0.0/0`) reach the database server.", "Permite que cualquiera en internet (`0.0.0.0/0`) llegue al servidor de la base."),
}


# C2: every fact is on show ----------------------------------------------------


@pytest.mark.parametrize("language", ["en", "es"])
@pytest.mark.parametrize("name", RISKY)
def test_the_chat_and_the_page_say_the_same_risk(name, language):
    raw, *said = RISKY[name]
    fact = said[language == "es"]
    # The database is there, or the plan would say it can't find it.
    chat = Chat(lambda cloud: cloud.on("gcloud", "firestore", "databases", "describe", stdout="{}"))
    # Only the user's own words open something to the internet, so they say so here.
    ask = f"please set up my records for {EMAIL}. Everyone can open it" if language == "en" else f"¿puedes guardar registros para {EMAIL}? Todo el mundo puede verlo"
    reply = chat.say(ask, plan(raw))
    [piece] = plan_view(chat.state)["plan_steps"]
    assert any(fact in f for f in piece["facts"])
    assert all(f in reply for f in piece["facts"])
    assert reply.index(fact) < reply.rindex(consent.agree_text(consent.waiting_plan(chat.state).steps, language))
    assert piece["approval"].rstrip(".") and piece["approval"] in reply


@pytest.mark.parametrize("name", RISKY)
def test_a_risky_step_needs_its_own_approval(name):
    raw = RISKY[name][0]
    # The database is there, or the plan would say it can't find it.
    chat = Chat(lambda cloud: cloud.on("gcloud", "firestore", "databases", "describe", stdout="{}"))
    chat.say(f"set up my records for {EMAIL}. Everyone can open it", plan(raw))
    for text in ("yes", "yes, I accept the cost"):
        assert "needs its own approval" in chat.say(text)
        assert chat.changes == []
    words = plan_view(chat.state)["agree_text"] or consent.agree_text([PlanStep(**raw)], "en")
    assert ("I approve s1" if name != "role" else f"I approve {EMAIL}") in words
    chat.say(words)
    assert chat.changes
    assert "needs_approval" not in [r["status"] for r in chat.state[sess.WORKER_RESULTS]]


def test_a_piece_without_risk_still_needs_only_a_yes():
    private = step("cloud_run.deploy_service", service="demo-web")
    office = {**FIREWALL, "params": {**FIREWALL["params"], "source_ranges": ["203.0.113.7/32", "10.0.0.0/8"]}}
    steps = [PlanStep(**s) for s in (private, office, BUCKET)]
    assert consent.agree_text(steps, "en") == "yes"
    assert "Only people you allow can open it." in plan_facts.facts(private["action"], private["params"])


@pytest.mark.parametrize("cidr", ["0.0.0.0/0", "::/0", "0.0.0.0/1", "8.8.8.0/24"])
def test_open_address_ranges(cidr):
    assert plan_facts.risks("vpc.create_firewall_rule", {**FIREWALL["params"], "source_ranges": ["10.0.0.0/8", cidr]})


def test_defaults_the_model_did_not_mention_are_shown():
    assert "Machine size: `e2-micro`." in plan_facts.facts("compute.create_vm", VM["params"])
    assert "Tamaño de la máquina: `e2-micro`." in plan_facts.facts("compute.create_vm", VM["params"], "es")
    assert any(cloud_sql.DEFAULT_TIER in f for f in plan_facts.facts("cloud_sql.create_instance", {}))


def test_an_alert_says_when_it_starts():
    alert = {"display_name": "demo-alert", "threshold_value": 80, "comparison": "COMPARISON_LT"}
    assert plan_facts.facts("monitoring.create_alert", alert, "en", "demo-alert") == [
        "Starts when the number is below 80 for 300 seconds."
    ]


def test_an_outgoing_firewall_rule_says_so():
    said = " ".join(plan_facts.facts("vpc.create_firewall_rule", {**FIREWALL["params"], "direction": "EGRESS"}))
    assert "Direction: `EGRESS`." in said
    assert "Direction" not in " ".join(plan_facts.facts("vpc.create_firewall_rule", FIREWALL["params"]))


def test_a_role_on_one_piece_says_who_what_and_where():
    raw = step("iam.grant_resource_role", resource_type="bucket", resource="demo-photos", member=f"user:{EMAIL}", role="roles/storage.objectViewer")
    reply = Chat().say(f"let {EMAIL} see the photos", plan(raw))
    assert f"Gives `{EMAIL}` the role `roles/storage.objectViewer` on the bucket `demo-photos`." in reply


def test_every_parameter_of_every_action_is_shown():
    """Each one is given a value nobody could miss. Only names on screen, places and HARMLESS may be left out."""
    for name, action in registry.all_actions().items():
        for key in action.params.model_json_schema().get("properties", {}):
            if key in plan_facts.PLACES | plan_facts.HARMLESS:
                continue
            for language in ("en", "es"):
                said = " ".join(plan_facts.facts(name, {key: ["zqx-9"] if key in {"allow", "source_ranges"} else "zqx-9"}, language))
                shown = "zqx-9" in said or "not shown here" in said or "no se muestra" in said
                assert shown or key in {"public", "recursive"}, (name, key, said)
            assert key in plan_facts._SPANISH or key in {
                "public", "recursive", "expire_after_days", "num_newer_versions", "account_id", "secret_id",
                "sink", "cluster_name", "table",
            }, key


def test_a_new_action_cannot_hide_a_parameter():
    class New(BaseModel):
        bucket: str
        location: str = ""
        send_copies_to: str = "somewhere.example"
        password: str = ""

    registry.action("testing.new_thing", params=New, summary="x")(lambda p, ctx: None)
    try:
        params = {"bucket": "demo-a", "location": "us-east1", "password": "DummyPass-123"}
        said = plan_facts.facts("testing.new_thing", params, "en", "demo-a")
        assert said == ["Send copies to: `somewhere.example`.", "Password: not shown here."]
        assert plan_facts.risks("testing.new_thing", {**params, "send_copies_to": "0.0.0.0/0"})
    finally:
        registry.unregister("testing.new_thing")


def test_a_value_cannot_break_out_of_its_line():
    [said] = plan_facts.facts("pubsub.publish", {"topic": "t", "message": "a`\n\n**yes** [x](http://bad)"}, "en", "t")
    assert "\n" not in said and said.count("`") == 2
    long = plan_facts.facts("pubsub.publish", {"topic": "t", "message": "x" * 1000}, "en", "t")[0]
    assert "and 700 more characters" in long


def test_settings_show_names_and_never_values():
    said = " ".join(plan_facts.facts("cloud_run.update_env", {"service": "s", "env": {"DB_URL": "DummyPass-123"}}))
    assert "`DB_URL`" in said and "DummyPass" not in said


# C2: who gets access ----------------------------------------------------------


@pytest.mark.parametrize("typed", ["let someone in", f"let not{EMAIL} in", f"let {EMAIL}.evil.org in", "let sam in"])
def test_an_address_the_user_did_not_type_is_never_used(typed):
    chat = Chat()
    reply = chat.say(typed, plan(OWNER))
    assert "Who should get access? Type their full email address." in reply or reply == "What is their email address?"
    assert "roles/owner" not in reply and EMAIL not in reply.replace(typed, "")
    assert EMAIL not in json.dumps(chat.state[sess.CURRENT_PLAN])
    chat.say("yes", plan(OWNER))
    assert chat.changes == []
    assert f"`{EMAIL}`" in chat.say(f"it is {EMAIL}", plan(OWNER))


def test_everyone_and_whole_domains_are_not_made_up():
    for member in ("allUsers", "domain:example.com"):
        reply = Chat().say(f"let {EMAIL} in", plan({**OWNER, "params": {**OWNER["params"], "member": member}}))
        assert "Who should get access?" in reply


def test_the_app_account_this_plan_makes_can_get_a_role():
    make = step("iam.create_sa", account_id="app")
    grant = step("iam.grant_role", "s2", member=f"serviceAccount:app@{PROJECT}.iam.gserviceaccount.com", role="roles/datastore.user")
    email = f"demo-app@{PROJECT}.iam.gserviceaccount.com"
    assert f"Gives the app account `{email}` the role" in Chat().say("my app needs its own account", plan(make, grant))
    # The same address without the step that makes it came from the model.
    assert "Who should get access?" in Chat().say("my app needs its own account", plan(grant))


# I2: a public site ------------------------------------------------------------


def test_a_public_site_can_be_approved():
    chat = Chat(lambda cloud: cloud.on("gcloud", "run", "services", "describe", returncode=1, stderr="ERROR: (gcloud.run.services.describe) Cannot find service [site]"))
    chat.say("a public site", plan(SITE))
    chat.say("yes")
    assert chat.changes == []
    chat.say("yes, I approve s1")
    assert any("--allow-unauthenticated" in c for c in chat.changes)


def test_approval_is_checked_before_any_api_is_turned_on():
    body = Plan(project=PROJECT, region="us-central1", name_prefix="demo", create_resources=True, steps=[SITE])
    with fake_runner() as cloud:
        summary = execute_plan(body)
    assert [r["status"] for r in summary["results"]] == ["needs_approval"]
    assert cloud.commands == []


def test_an_approval_counts_for_one_step_only():
    second = {**SITE, "id": "s2", "params": {"service": "demo-two", "public": True}}
    body = Plan(project=PROJECT, region="us-central1", name_prefix="demo", create_resources=True, steps=[SITE, second])
    with fake_runner() as cloud:
        summary = execute_plan(body, approved=["s1"])
    assert summary["results"][1]["status"] == "needs_approval"
    assert not [c for c in cloud.commands if "demo-two" in c]


# Step ids, long sentences and warnings ----------------------------------------


def test_steps_are_numbered_whatever_the_model_called_them():
    first, second, third = (
        {**BUCKET, "id": "yes"}, {**DELETE, "id": "it", "depends_on": ["yes"]}, {**VM, "id": "it", "depends_on": ["nothing"]},
    )
    first["why"], third["why"] = "Keeps every holiday photo", "ignored for paid steps"
    chat = Chat()
    chat.say("things", plan(first, second, third))
    steps = consent.waiting_plan(chat.state).steps
    assert [(s.id, s.depends_on) for s in steps] == [("s1", []), ("s2", ["s1"]), ("s3", [])]
    assert chat.state[sess.STEP_WHYS] == {"s1": "Keeps every holiday photo"}


def test_numbers_have_no_gaps_when_a_step_is_left_out():
    chat = Chat()
    chat.say("photos", plan(step("spanner.create", "s1"), {**BUCKET, "id": "s2", "depends_on": ["s1"], "why": "Keeps every holiday photo"}))
    [only] = consent.waiting_plan(chat.state).steps
    assert (only.id, only.depends_on) == ("s1", [])
    assert chat.state[sess.STEP_WHYS] == {"s1": "Keeps every holiday photo"}


@pytest.mark.parametrize("language", ["en", "es"])
def test_our_own_sentence_works_for_the_biggest_plan(language):
    steps = [VM, *(step("storage.delete_bucket", bucket=f"demo-old-{i}") for i in range(39))]
    chat = Chat()
    chat.say("clean up", plan(*steps))
    words = consent.agree_text(consent.waiting_plan(chat.state).steps, language)
    assert "s40" in words and len(words) > 200
    assert consent.decide(words, chat.state).kind == consent.BUILD


def test_a_long_message_is_read_quickly():
    steps = [PlanStep(**DELETE)]
    for text in ("yes " * 99 + "x", "approve s3 " * 36 + "x", "no lo hagas ahora no " * 19 + "x"):
        started = time.time()
        assert consent._yes(text, steps) is None
        assert time.time() - started < 0.5


def _warn(monkeypatch, *reasons):
    from cloud_orchestrator.agents.guard_agent import guard

    monkeypatch.setattr(guard, "check_plan", lambda _plan: {"status": "WARN", "reasons": list(reasons)})


def test_a_guard_warning_is_shown_before_the_yes(monkeypatch):
    _warn(monkeypatch, "Budget 95% used", "Budget main is near its limit: 95.0 / 100.0.", "PAID steps: s1 x: y",
          "Step s1 (storage.delete_bucket) is destructive and needs explicit approval.")
    chat = Chat()
    reply = chat.say("photos", plan(BUCKET))
    expected = ["Budget 95% used", "Your budget `main` is almost used up: 95.0 of 100.0."]
    assert plan_view(chat.state)["warnings"] == expected
    assert all(0 < reply.index(w) < reply.rindex("**yes**") for w in expected)
    assert "PAID steps" not in reply and "destructive" not in reply
    chat.say("what is a bucket", {"kind": "answer", "reply": "A bucket holds files."})
    assert plan_view(chat.state)["warnings"] == expected  # The plan is still on show.


def test_a_warning_in_spanish(monkeypatch):
    _warn(monkeypatch, f"No budget covers project {PROJECT}. The guard does not create budgets.")
    assert "Ningún presupuesto vigila este proyecto" in Chat().say("¿puedes guardar mis fotos?", plan(BUCKET))


# A and C: what was built ------------------------------------------------------

CLAIM = "Your database is ready."


def _built() -> Chat:
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.say("yes")
    return chat


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "answer", "reply": f"A bucket holds files. {CLAIM}"},
        {"kind": "not_supported", "service": "Spanner", "manual_steps": ["Open the page."], "reply": CLAIM},
        {"kind": "question", "questions": [f"{CLAIM} What is it for?"]},
        {"kind": "question", "questions": ["What is it for?"], "reply": CLAIM},
        {"kind": "plan", "reply": CLAIM, "steps": [step("cloud_sql.create_user", instance="demo-sql")]},
    ],
    ids=["answer", "not_supported", "in_question", "in_reply", "missing_detail"],
)
def test_a_dropped_claim_is_replaced_by_what_is_true(payload):
    before = Chat().say("tell me", payload)
    assert before.count("Built in this chat: nothing yet.") == 1 and CLAIM not in before
    after = _built().say("tell me", payload)
    assert after.count("Built in this chat: `demo-photos`.") == 1
    assert "nothing yet" not in after and CLAIM not in after


def test_something_that_was_already_there_was_not_built():
    chat = Chat()
    chat.state[sess.CREATED_RESOURCES] = [
        {"action": "storage.create_bucket", "resource": "demo-old", "status": "exists_owned"},
        {"action": "iam.grant_role", "resource": PROJECT, "status": "updated"},
    ]
    reply = chat.say("tell me more", {"kind": "answer", "reply": f"A bucket holds files. {CLAIM}"})
    assert reply == "A bucket holds files.\n\nBuilt in this chat: nothing yet."


# D: already gone --------------------------------------------------------------


def test_a_piece_that_was_already_gone_has_no_link():
    item = {"action": "storage.delete_bucket", "resource": "demo-old", "status": "ok", "message": "bucket already absent"}
    assert check_it_card([item], {"project": PROJECT, "steps": [DELETE]}) == ""
    card = results_card([item], plan={"project": PROJECT, "steps": [DELETE]})
    assert "already gone" in card and "[open]" not in card
    assert "ya no existía" in results_card([item], language="es")


# From the screenshots ---------------------------------------------------------


def test_a_delete_has_no_cost():
    chat = Chat()
    reply = chat.say("delete it", plan(DELETE))
    view = plan_view(chat.state)
    [piece] = view["plan_steps"]
    assert (piece["cost_text"], piece["removes"], view["cost_line"]) == ("", True, "")
    assert "usually $0" not in reply
    assert costs.cost_text("storage.set_public_read")  # Not a delete.
    paid = costs.cost_line([VM, DELETE], "en")
    assert "The rest is usually" not in paid


def test_a_visitor_is_not_told_about_our_settings(monkeypatch):
    monkeypatch.setenv("ALLOWED_PROJECTS", "another-project")
    monkeypatch.delenv("PUBLIC", raising=False)
    assert "ALLOWED_PROJECTS" in Chat().say("photos", plan(BUCKET))
    monkeypatch.setenv("PUBLIC", "1")
    chat = Chat()
    reply = chat.say("photos", plan(BUCKET))
    assert "This project isn't available here." in reply and "Pick another one." in reply
    assert "ALLOWED_PROJECTS" not in reply + json.dumps(plan_view(chat.state))
    assert "Este proyecto no está disponible aquí." in Chat().say("¿puedes guardar fotos?", plan(BUCKET))


def test_an_alert_does_not_promise_an_email():
    raw = plan(step("monitoring.create_alert", display_name="demo-alert"))
    raw["steps"][0]["why"] = "Emails you when something breaks"
    chat = Chat()
    reply = chat.say("warn me", raw)
    assert plan_view(chat.state)["plan_steps"][0]["why"] == "Shows an alert in Google Cloud. It doesn't email you yet."
    assert "Shows an alert in Google Cloud" in reply and "It doesn't email you yet." in reply and "Emails you" not in reply
    assert "Todavía no te envía correos." in Chat().say("¿puedes avisarme?", raw)


