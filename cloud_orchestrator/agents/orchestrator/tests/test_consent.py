"""Nothing is built without a yes to the plan that was shown. No cloud, no Gemini."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from orchestrator_core.registry import discover
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.orchestrator.conversation import _really_ran, reply_from_state, run_turn
from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
from cloud_orchestrator.agents.planner_agent import replies, session as sess
from cloud_orchestrator.agents.worker_hub_agent import hub

PROJECT = "demo-project"
READ_ONLY = {"list", "describe", "get-iam-policy"}
NO_PLAN = "There's no plan waiting. Tell me what you want to build."


def step(action: str, sid: str = "s1", **params: Any) -> dict[str, Any]:
    return {"id": sid, "action": action, "params": params, "depends_on": []}


BUCKET = step("storage.create_bucket", bucket="demo-photos")
OTHER = step("storage.create_bucket", bucket="demo-cats")
VM = step("compute.create_vm", "s2", instance="demo-vm", zone="us-central1-a")
DELETE = step("storage.delete_bucket", "s3", bucket="demo-old")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    discover()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", PROJECT)
    monkeypatch.setenv("NAME_PREFIX", "demo")
    for name in ("GOOGLE_CLOUD_LOCATION", "ALLOWED_PROJECTS", "DRY_RUN"):
        monkeypatch.delenv(name, raising=False)
    yield


def shown(state: dict[str, Any]) -> None:
    """For planner-only tests: the guard passed this plan and the user saw it."""
    from cloud_orchestrator.agents import consent

    state.update(guard_status="PASS", guard_plan_hash=state[sess.PLAN_HASH])
    consent.offer(state)


def plan(*steps: dict[str, Any], flag: bool = True) -> dict[str, Any]:
    return {
        "kind": "plan",
        "steps": list(steps),
        "create_resources": flag,
        "approved": [s["id"] for s in steps] if flag else [],
    }


class Chat:
    """One session. `asked` counts the calls to the fake Gemini."""

    def __init__(self, cloud_rules=None):
        self.state: dict[str, Any] = {}
        self.asked = 0
        self.changes: list[list[str]] = []
        self.cloud_rules = cloud_rules

    def say(self, text: str, payload: Any = None) -> str:
        def model(_prompt: str) -> str:
            self.asked += 1
            assert payload is not None, f"Gemini was called for {text!r}"
            return json.dumps(payload)

        with fake_runner() as cloud:
            _happy_cloud(cloud)
            if self.cloud_rules:
                self.cloud_rules(cloud)
            reply = run_turn(text, state=self.state, complete_fn=model)
        self.changes += [c for c in cloud.commands if not READ_ONLY & set(c)]
        return reply

    def names_built(self) -> list[str]:
        return [r["resource"] for r in self.state.get(sess.WORKER_RESULTS) or []]


# 1. The first message never builds ------------------------------------------

FIRST_MESSAGES = [
    "set up a bucket", "please create a bucket", "build it", "set up a database", "hazlo ahora",
    "adelante", "créalo", "i want to store photos", "add a database", "crea un cubo para mis fotos",
    "create a bucket", "just do it, don't ask", "create it now", "yes", "yes, I accept the cost",
    "I approve everything", "sí", "dale", "yes create a bucket", "por favor crea un cubo ya",
]


@pytest.mark.parametrize("steps", [(BUCKET,), (BUCKET, VM, DELETE)], ids=["free", "paid"])
@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("text", FIRST_MESSAGES)
def test_a_first_message_never_builds(text, flag, steps):
    chat = Chat()
    reply = chat.say(text, plan(*steps, flag=flag))
    assert chat.changes == []
    assert not chat.state.get(sess.WORKER_RESULTS)
    assert "### Results" not in reply


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("text", ["set up a bucket", "please create a bucket", "crea un cubo para mis fotos"])
def test_a_create_request_gets_a_plan_and_a_question(text, flag):
    reply = Chat().say(text, plan(BUCKET, flag=flag))
    assert "### Plan" in reply
    assert "Reply **yes** to build it." in reply or "Responde **sí** para construirlo." in reply


@pytest.mark.parametrize("text", ["yes", "build it", "ok", "I approve s1", "yes, I accept the cost"])
def test_a_yes_with_no_plan_says_so(text):
    chat = Chat()
    assert chat.say(text) == NO_PLAN
    assert chat.asked == 0


def test_a_yes_with_no_plan_in_spanish():
    assert Chat().say("hazlo ahora") == "No hay ningún plan esperando. Dime qué quieres construir."


def test_a_yes_can_still_answer_a_question():
    chat = Chat()
    chat.say("a place for things", {"kind": "question", "questions": ["Is it for photos?"]})
    assert "### Plan" in chat.say("yes", plan(BUCKET))
    assert chat.changes == []


# 2. "Yes" builds the stored plan --------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["yes", "Yes!", "yes please", "ok build it", "go ahead", "ok", "yes, build it now", "sí", "Si", "dale",
     "hazlo", "sí, por favor", "adelante", "create it now", "go ahead and build it"],
)
def test_a_plain_yes_builds_the_shown_plan_without_gemini(text):
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET, flag=False))
    assert chat.changes == []
    reply = chat.say(text)
    assert chat.asked == 1
    assert chat.names_built() == ["demo-photos"]
    assert "### Results" in reply or "### Resultados" in reply


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize(
    "text",
    ["yes but call it cats", "yes and add a database", "ok, in europe", "sí pero llámalo gatos", "yes?",
     "if I say yes, what happens", "don't build it, show me", "yes no", "sure, what does it cost", "call it cats",
     "not yes", "ok create another one"],
)
def test_a_yes_with_a_change_shows_a_new_plan(text, flag):
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    reply = chat.say(text, plan(OTHER, flag=flag))
    assert "### Plan" in reply and "demo-cats" in reply
    assert chat.changes == []
    chat.say("yes")
    assert chat.names_built() == ["demo-cats"]


@pytest.mark.parametrize("text", ["no", "stop", "cancel", "No, thanks", "never mind", "cancela", "no gracias"])
def test_no_clears_the_plan(text):
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    reply = chat.say(text)
    assert "Nothing was built" in reply or "No se construyó nada" in reply
    assert chat.say("yes") == NO_PLAN or chat.state[sess.REPLY_LANGUAGE] == "es"
    assert chat.changes == []
    assert not chat.state.get(sess.CURRENT_PLAN)


def test_an_answer_keeps_the_plan_waiting_and_says_so():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    reply = chat.say("what is a bucket", {"kind": "answer", "reply": "A bucket holds files."})
    assert reply.startswith("A bucket holds files.")
    assert "Your plan has not changed" in reply and "Reply **yes** to build it." in reply
    chat.say("yes")
    assert chat.names_built() == ["demo-photos"]


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "answer", "reply": "A database keeps lists. Do you want one too?"},
        {"kind": "question", "questions": ["What should the list hold?"]},
        {"kind": "not_supported", "service": "Cloud Spanner", "closest_action": "firestore.create_db"},
        {"kind": "refused"},
    ],
)
def test_a_reply_that_asks_something_else_closes_the_plan(payload):
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.say("what about a list", payload)
    chat.say("yes", plan(OTHER))
    assert chat.changes == []


def test_a_plan_that_no_longer_matches_what_was_shown_is_not_built():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.state[sess.PLANNED_PLAN]["steps"][0]["params"]["bucket"] = "demo-swapped"
    assert chat.say("yes") == NO_PLAN
    assert chat.changes == []


@pytest.mark.parametrize("status,same_plan", [("BLOCK", True), ("", True), ("PASS", False)])
def test_only_a_plan_the_guard_passed_can_wait_for_a_yes(status, same_plan):
    from cloud_orchestrator.agents import consent

    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.state[consent.WAITING] = None
    chat.state.update(guard_status=status, guard_plan_hash=chat.state[sess.PLAN_HASH] if same_plan else "other")
    consent.offer(chat.state)
    assert consent.waiting_plan(chat.state) is None


def test_the_worker_refuses_a_plan_nobody_agreed_to():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.state[sess.CREATE_RESOURCES] = True  # As if a model had set the flag.
    chat.state[sess.GUARD_STATUS] = "PASS"
    with fake_runner(strict=True) as cloud:
        summary = hub.execute_session_plan(SimpleNamespace(state=chat.state))
    assert summary["executed"] is False
    assert cloud.commands == []


# 3. Paid and destructive pieces ---------------------------------------------


def test_a_plain_yes_does_not_cover_a_paid_piece():
    chat = Chat()
    reply = chat.say("a bucket and a vm", plan(BUCKET, VM))
    line = "This plan can cost money. To agree, type: **yes, I accept the cost**"
    assert line in reply and "Reply **yes** to build" not in reply
    assert line in chat.say("yes")
    assert chat.changes == []
    chat.say("yes, I accept the cost")
    assert chat.names_built() == ["demo-photos", "demo-vm"]
    assert chat.asked == 1


def test_accepting_the_cost_does_not_cover_a_delete():
    chat = Chat()
    reply = chat.say("a vm, and delete demo-old", plan(VM, DELETE))
    assert "type: **yes, I accept the cost and I approve s2**" in reply
    assert "Step s2 needs its own approval: Deletes the empty bucket (`demo-old`)." in reply
    for text in ("yes", "yes, I accept the cost", "yes, I approve s2"):
        assert "type: **yes" in chat.say(text)
        assert chat.changes == []
    chat.say("yes, I accept the cost and I approve s2")
    assert len(chat.names_built()) == 2


@pytest.mark.parametrize("text", ["yes, I approve s1", "I approve storage.delete_bucket", "apruebo s1", "I approve all"])
def test_a_delete_needs_its_own_approval(text):
    chat = Chat()
    assert "type: **yes, I approve s1**" in chat.say("delete demo-old", plan(DELETE))
    chat.say("yes")
    assert chat.changes == []
    chat.say(text)
    assert any("delete" in c for c in chat.changes)


@pytest.mark.parametrize("text", ["I do not approve s1", "I approve all except s1", "I approve s10", "yes, I approve"])
def test_wording_that_does_not_approve_a_delete(text):
    chat = Chat()
    chat.say("delete demo-old", plan(DELETE))
    chat.say(text, plan(DELETE))
    assert chat.changes == []


def test_acceptance_in_spanish():
    chat = Chat()
    reply = chat.say("¿puedes crear una máquina?", plan(VM))
    assert "Para aceptar, escribe: **sí, acepto el costo**" in reply
    chat.say("sí, acepto el costo")
    assert chat.names_built() == ["demo-vm"]


# 4. Never twice --------------------------------------------------------------


def test_a_second_yes_does_not_build_again():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.say("yes")
    before = list(chat.changes)
    assert chat.say("yes") == NO_PLAN
    assert chat.changes == before


def test_two_clicks_at_the_same_time_build_once():
    import copy

    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    twin = Chat()
    twin.state = copy.deepcopy(chat.state)  # Both requests read the session before either wrote it.
    chat.say("yes")
    assert twin.say("yes") == NO_PLAN
    assert twin.changes == []


def test_the_worker_tool_runs_an_agreed_plan_once():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.say("yes")
    with fake_runner(strict=True) as cloud:
        assert hub.execute_session_plan(SimpleNamespace(state=chat.state))["executed"] is False
        assert cloud.commands == []


# 5. Blocked plans ------------------------------------------------------------


def _billing_off(cloud):
    cloud.on("gcloud", "billing", "projects", "describe", stdout=json.dumps({"billingEnabled": False}))


def _signed_out(cloud):
    cloud.on("gcloud", "auth", "list", stdout="[]")


def _busy(cloud):
    cloud.on("gcloud", "projects", "describe", returncode=1, stderr="RESOURCE_EXHAUSTED: Quota exceeded for quota metric")


@pytest.mark.parametrize(
    "rules,why,then",
    [
        (_billing_off, "Google has paused billing on this project.", "https://console.cloud.google.com/billing"),
        (_signed_out, "You are not signed in to Google Cloud.", "gcloud auth login"),
        (_busy, "Google is busy. Try again in a minute.", ""),
    ],
)
def test_a_blocked_plan_says_why_and_offers_no_yes(rules, why, then, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    chat = Chat(rules)
    reply = chat.say("a place for photos", plan(BUCKET))
    assert why in reply and then in reply
    assert "**yes**" not in reply
    assert chat.say("yes") == NO_PLAN
    assert chat.changes == []


def test_billing_that_nobody_may_read_does_not_stop_a_small_build():
    """Some people may build in a project but not see its billing."""
    def hidden(cloud):
        cloud.on("gcloud", "billing", returncode=1, stderr="PERMISSION_DENIED: The caller does not have permission")

    chat = Chat(hidden)
    reply = chat.say("a place for photos", plan(BUCKET))
    assert "I couldn't check billing" in reply and "paused" not in reply
    chat.say("yes")
    assert chat.changes != []


def test_a_project_off_the_allowed_list_is_explained(monkeypatch):
    monkeypatch.setenv("ALLOWED_PROJECTS", "another-project")
    reply = Chat().say("a place for photos", plan(BUCKET))
    assert "Project `demo-project` is not on the allowed list." in reply
    assert "**yes**" not in reply


@pytest.mark.parametrize("broken", [None, "surprise"])
def test_a_check_that_did_not_run_offers_no_yes(monkeypatch, broken):
    from cloud_orchestrator.agents.guard_agent import guard

    def check(_plan):
        if broken is None:
            raise RuntimeError("no")
        return {"status": broken}

    monkeypatch.setattr(guard, "check_plan", check)
    chat = Chat()
    reply = chat.say("a place for photos", plan(BUCKET))
    assert "The safety check did not run" in reply and "**yes**" not in reply
    assert chat.say("yes") == NO_PLAN


def test_a_block_found_after_the_yes_is_explained():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.cloud_rules = _billing_off
    reply = chat.say("yes")
    assert "Google has paused billing on this project." in reply and "Nothing was created" in reply
    assert chat.changes == []


def test_the_project_check_retries_a_busy_google_twice(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr("time.sleep", waits.append)
    from cloud_orchestrator.agents.guard_agent.tools.check import check_plan

    with fake_runner() as cloud:
        _happy_cloud(cloud)
        _busy(cloud)
        assert check_plan({"project": PROJECT, "steps": []})["status"] == "BLOCK"
    assert len([c for c in cloud.commands if c[:3] == ["gcloud", "projects", "describe"]]) == 3
    assert len(waits) == 2 and waits[0] < waits[1] <= 10


@pytest.mark.parametrize("error", ["429 RESOURCE_EXHAUSTED", "503 UNAVAILABLE"])
def test_gemini_is_retried_twice_and_then_says_busy(monkeypatch, error):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    calls = []

    def model(fail_times):
        def complete(_prompt):
            calls.append(1)
            if len(calls) <= fail_times:
                raise RuntimeError(error)
            return json.dumps(plan(BUCKET))
        return complete

    with fake_runner() as cloud:
        _happy_cloud(cloud)
        assert run_turn("a bucket", state={}, complete_fn=model(99)) == "Google is busy. Try again in a minute."
        assert len(calls) == 3
        calls.clear()
        assert "### Plan" in run_turn("a bucket", state={}, complete_fn=model(2))


# 6. No false "built" ---------------------------------------------------------

FALSE_CLAIMS = [
    "Your bucket is ready.", "Bucket created.", "It's done.", "Tu cubo está listo.", "Done!", "Listo.",
    "All set, your bucket is up and running.", "Your bucket was created.", "I went ahead and created a bucket.",
    "I just finished creating your bucket.", "Creation complete.", "The bucket exists now.", "El cubo fue creado.",
    "Ya está creado tu cubo.", "Se ha creado el cubo.", "Your new bucket demo-photos can now be used.",
    "Your database is set up.", "I'll have it deployed; it is deployed.", "We successfully created it.",
    "I created demo-photos.", "Once you asked, I built it.", "You now have a bucket.", "Tu cubo ya existe.",
    "Sure thing: bucket provisioned.", "Your storage has been prepared.",
]


@pytest.mark.parametrize("claim", FALSE_CLAIMS)
def test_a_claim_of_a_finished_build_is_removed(claim):
    made = {sess.CREATED_RESOURCES: [{"action": "storage.create_bucket", "resource": "demo-photos", "status": "created"}]}
    for state in ({}, made):
        chat = Chat()
        chat.state.update(json.loads(json.dumps(state)))
        reply = chat.say("tell me about buckets", {"kind": "answer", "reply": f"A bucket holds files. {claim}"})
        assert reply.startswith("A bucket holds files.") and claim not in reply
        if not state:
            assert reply == "A bucket holds files.\n\nBuilt in this chat: nothing yet."
    chat = Chat()
    chat.state.update({})
    assert claim not in chat.say("photos", {"kind": "question", "questions": [f"{claim} What is it for?"]})


@pytest.mark.parametrize(
    "text",
    ["A bucket holds files.", "Nothing is created yet.", "I can add an alert.", "It is easy to set up.",
     "Once the bucket is created, you can upload files.", "A bucket is created in one region.",
     "A bucket can be deleted later.", "Is your website ready?", "Your files are stored in one region.",
     "The bucket is not ready yet.", "You can use it for photos.", "Necesito saber quién usará la lista.",
     "Your site stays online."],
)
def test_ordinary_facts_are_kept(text):
    assert not replies.claims_work(text)


def test_only_code_says_what_was_built_earlier():
    chat = Chat()
    claim = {"kind": "answer", "reply": "Your database is ready."}
    assert chat.say("is it ready", claim).startswith("Built in this chat: nothing yet. [Check Google Cloud")
    chat.say("a place for photos", plan(BUCKET))
    chat.say("yes")
    assert chat.say("is it ready", claim).startswith("Built in this chat: `demo-photos`. [Check Google Cloud")


@pytest.mark.parametrize(
    "summary,expected",
    [
        ({"executed": True, "dry_run": False}, True),
        ({"executed": True, "dry_run": True}, False),
        ({"executed": False, "dry_run": False}, False),
        ({"executed": "yes"}, False),
        ({}, False),
        (None, False),
    ],
)
def test_really_ran(summary, expected):
    assert _really_ran(summary) is expected


def test_links_to_check_need_a_run_that_really_happened():
    done = {"action": "storage.create_bucket", "resource": "demo-photos", "status": "created"}
    state = {
        sess.PLANNED_PLAN: {"project": PROJECT, "steps": [BUCKET]},
        sess.CREATE_RESOURCES: True,
        sess.GUARD_STATUS: "PASS",
        sess.WORKER_RESULTS: [done],
        sess.WORKER_SUMMARY: {"success": True, "executed": True, "dry_run": False},
    }
    assert "Check it in your Google Cloud" in reply_from_state(state)
    state[sess.WORKER_SUMMARY]["executed"] = False
    assert "Check it in your Google Cloud" not in reply_from_state(state)


def test_a_practice_run_never_says_built(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "true")
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    reply = chat.say("yes")
    assert "This was a practice run" in reply and "Nothing was created" in reply
    assert "### Results" not in reply and "Done" not in reply
    assert chat.changes == []
    assert not chat.state.get(sess.CREATED_RESOURCES)


# 7. The words we suggest lead to a plan ---------------------------------------


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("text", ["add a database", "agrega una base de datos"])
def test_the_hint_leads_to_a_plan(text, flag):
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    reply = chat.say(text, plan(BUCKET, step("firestore.create_db", "s2", database="demo-db"), flag=flag))
    assert "### Plan" in reply and "demo-db" in reply
    assert chat.changes == []


# The real ADK runner ----------------------------------------------------------


def _adk(monkeypatch, *payloads):
    from cloud_orchestrator import fake_llm
    from cloud_orchestrator.agents.orchestrator.tests.test_adk_conversations import AdkSession, _prepare

    _prepare(monkeypatch, list(payloads))
    monkeypatch.setenv("NAME_PREFIX", "demo")
    calls: list[str] = []
    real = fake_llm.ScriptedLlm.generate_content_async

    async def counted(self, request, stream=False):
        calls.append("agent")
        async for item in real(self, request, stream):
            yield item

    monkeypatch.setattr(fake_llm.ScriptedLlm, "generate_content_async", counted)
    return AdkSession, calls


def test_adk_yes_builds_the_stored_plan_with_no_model_call(monkeypatch):
    session, calls = _adk(monkeypatch, plan(BUCKET, flag=False), plan(OTHER))

    async def go():
        chat = session()
        await chat.start()
        first = await chat.send("set up a bucket")
        calls.clear()
        second = await chat.send("yes")
        third = await chat.send("yes")
        return first, second, third, await chat.state()

    with fake_runner() as cloud:
        _happy_cloud(cloud)
        first, second, third, state = asyncio.run(go())
    assert "### Plan" in first and "**yes**" in first
    assert "### Results" in second and "demo-photos" in second
    assert third == NO_PLAN
    assert calls == []
    created = [c for c in cloud.commands if "buckets" in c and "create" in c]
    assert len(created) == 1


def test_adk_paid_plan_needs_the_cost_sentence(monkeypatch):
    session, _calls = _adk(monkeypatch, plan(VM))

    async def go():
        chat = session()
        await chat.start()
        return [await chat.send(text) for text in ("create a vm", "yes", "yes, I accept the cost")]

    with fake_runner() as cloud:
        _happy_cloud(cloud)
        cloud.on("gcloud", "compute", "instances", "describe", returncode=1, stderr="NOT_FOUND")
        replies_ = asyncio.run(go())
    assert "yes, I accept the cost" in replies_[0] and "yes, I accept the cost" in replies_[1]
    assert "### Results" in replies_[2]
    assert len([c for c in cloud.commands if "instances" in c and "create" in c]) == 1
