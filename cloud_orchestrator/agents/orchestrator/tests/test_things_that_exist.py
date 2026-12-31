"""Something that is already there keeps the name the user typed, and is looked up before the yes. From live round 3."""

from __future__ import annotations

import pytest

from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator.tests.test_consent import BUCKET, PROJECT, Chat, _env, plan, step  # noqa: F401

SAM = "sam@example.com"
LONG = f"demo-{PROJECT}-club-files"  # As the model wrote it in round 3.
SHARE = step("iam.grant_resource_role", resource_type="bucket", resource=LONG, member=f"user:{SAM}", role="roles/storage.objectViewer")
DELETE_LOGIN = step("secret_manager.delete_secret", secret_id="demo-login")


def shown(chat: Chat) -> list:
    waiting = consent.waiting_plan(chat.state)
    return waiting.steps if waiting else []


@pytest.fixture
def no_prefix(monkeypatch):
    monkeypatch.delenv("NAME_PREFIX")


def test_round_3_the_friend_and_the_bucket(no_prefix):
    chat = Chat()
    assert "What is their email address?" in chat.say(
        "let my friend see my bucket club-files", plan(step("storage.set_public_read", bucket=LONG)))
    reply = chat.say(SAM, plan(SHARE))
    assert shown(chat)[0].params["resource"] == "club-files"
    assert LONG not in reply


@pytest.mark.parametrize("text, name, raw", [
    ("delete my bucket club-files", "club-files", step("storage.delete_bucket", bucket=LONG)),
    ("delete the bucket photos", "photos", step("storage.delete_bucket", bucket="demo-photos")),
    ("remove the topic orders2", "orders2", step("pubsub.delete_topic", topic="demo-orders2")),
    ("borra el cubo fotos.club", "fotos.club", step("storage.delete_bucket", bucket="demo-fotos.club")),
    ("turn off the machine old-bot", "old-bot", step("compute.stop_vm", instance="demo-old-bot", zone="us-central1-a")),
    ("add a subscription to the topic orders2", "orders2", step("pubsub.create_subscription", subscription="sub", topic="demo-orders2")),
])
def test_the_exact_name_is_kept(text, name, raw):
    from cloud_orchestrator.agents.planner_agent import existing
    from orchestrator_core.plan import Plan

    made = Plan.model_validate({"project": PROJECT, "steps": [raw]})
    kept = existing.keep_typed_names(made, [text], [])
    assert name in made.steps[0].params.values() and name in {n for _key, n in kept}


def test_a_word_that_only_describes_it_is_not_its_name():
    chat = Chat()
    chat.say("delete my photos bucket", plan(step("storage.delete_bucket", bucket="demo-photos")))
    assert shown(chat)[0].params["bucket"] == "demo-photos"


def test_a_new_piece_still_gets_the_prefix():
    chat = Chat()
    chat.say("i need a bucket called club-files", plan(step("storage.create_bucket", bucket="club-files")))
    assert shown(chat)[0].params["bucket"] == "demo-club-files"


def test_a_step_on_a_new_piece_of_the_same_plan_keeps_the_new_name():
    chat = Chat()
    chat.say(f"a bucket called club-files, and let {SAM} see it", plan(
        step("storage.create_bucket", bucket="club-files"),
        {**SHARE, "id": "s2", "params": {**SHARE["params"], "resource": "club-files"}}))
    first, second = shown(chat)
    assert first.params["bucket"] == second.params["resource"] == "demo-club-files"


def test_a_piece_from_this_chat_is_found_by_its_short_name():
    chat = Chat()
    chat.say("i need a bucket called club-files", plan(step("storage.create_bucket", bucket=LONG)))
    chat.say("yes")
    chat.say("delete my bucket club-files", plan(step("storage.delete_bucket", bucket="club-files")))
    assert shown(chat)[0].params["bucket"] == LONG


def test_a_name_we_may_not_touch_is_never_swapped_for_another_one():
    chat = Chat()
    reply = chat.say("delete my bucket club-files", plan(step("storage.delete_bucket", bucket=LONG)))
    assert shown(chat) == [] and LONG not in reply
    assert "`club-files`" in reply and "start with `demo`" in reply
    assert "https://console.cloud.google.com/storage/browser/club-files" in reply  # What to do instead.
    chat = Chat()
    reply = chat.say(f"let {SAM} see my bucket club-files", plan(SHARE))
    assert shown(chat) == [] and "Grant access" in reply and SAM in reply


# Is it there? ------------------------------------------------------------------

GONE = {
    "secret": (DELETE_LOGIN, "delete the secret demo-login", ("gcloud", "secrets", "describe"),
               "ERROR: (gcloud.secrets.describe) NOT_FOUND: Secret [projects/1/secrets/demo-login] not found."),
    "bucket": (step("storage.delete_bucket", bucket="demo-old"), "delete the bucket demo-old", ("gcloud", "storage", "buckets", "describe"),
               "ERROR: (gcloud.storage.buckets.describe) gs://demo-old not found: 404."),
}


@pytest.mark.parametrize("kind", GONE)
def test_a_thing_that_is_not_there_gets_no_plan(kind):
    raw, text, command, error = GONE[kind]
    chat = Chat(lambda cloud: cloud.on(*command, returncode=1, stderr=error))
    reply = chat.say(text, plan(raw))
    name = text.split()[-1]
    assert f"I can't find a {kind} called `{name}` in `{PROJECT}`" in reply.replace("storage bucket", "bucket")
    assert "https://console.cloud.google.com/" in reply and "?" in reply  # Where to look, and what to say next.
    assert shown(chat) == [] and "### Plan" not in reply
    chat.say("yes, I approve s1", plan(raw))
    assert chat.changes == []


def test_a_machine_that_is_on_no_list():
    chat = Chat(lambda cloud: cloud.on("gcloud", "compute", "instances", "list", stdout="[]"))
    assert "I can't find a virtual machine called `demo-bot`" in chat.say(
        "delete the machine demo-bot", plan(step("compute.delete_vm", instance="demo-bot", zone="us-central1-a")))


def test_it_says_so_in_spanish():
    raw, _text, command, error = GONE["secret"]
    chat = Chat(lambda cloud: cloud.on(*command, returncode=1, stderr=error))
    assert "No encuentro" in chat.say("borra el secreto demo-login", plan(raw))


@pytest.mark.parametrize("error", [
    "ERROR: (gcloud.secrets.describe) PERMISSION_DENIED: Permission denied on resource.", "ERROR: something broke",
])
def test_a_look_that_failed_is_never_called_not_there(error):
    chat = Chat(lambda cloud: cloud.on("gcloud", "secrets", "describe", returncode=1, stderr=error))
    reply = chat.say("delete the secret demo-login", plan(DELETE_LOGIN))
    assert "I can't find" not in reply and "I couldn't check that `demo-login` is there." in reply
    assert len(shown(chat)) == 1


def test_a_thing_that_is_there_gets_its_plan_and_only_reads_happen():
    chat = Chat(lambda cloud: cloud.on("gcloud", "secrets", "describe", stdout="{}"))
    reply = chat.say("delete the secret demo-login", plan(DELETE_LOGIN))
    assert "### Plan" in reply and "yes, I approve s1" in reply and chat.changes == []


def test_a_new_piece_is_not_looked_up(monkeypatch):
    from cloud_orchestrator.agents.planner_agent import existing

    monkeypatch.setattr(existing, "look", lambda *_a: pytest.fail("looked up a new piece"))
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    assert len(shown(chat)) == 1


def test_a_project_that_is_not_allowed_is_never_asked(monkeypatch):
    from cloud_orchestrator.agents.planner_agent import existing

    monkeypatch.setenv("ALLOWED_PROJECTS", "other-project")
    monkeypatch.setattr(existing, "look", lambda *_a: pytest.fail("asked a project that is not allowed"))
    Chat().say("delete the secret demo-login", plan(DELETE_LOGIN))
