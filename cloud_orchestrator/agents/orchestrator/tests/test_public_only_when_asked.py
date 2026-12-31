"""Nothing is opened to the internet unless the user's own words say public, everyone or anyone. From live round 3."""

from __future__ import annotations

import pytest

from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator.tests.test_consent import Chat, _env, plan, step  # noqa: F401

SAM = "sam@example.com"
OPEN_BUCKET = step("storage.set_public_read", bucket="demo-club-files")
OPEN_VM = step("compute.create_vm", instance="demo-bot-vm", zone="us-central1-a", machine_type="e2-micro", public=True)
OPEN_SITE = step("cloud_run.deploy_service", service="demo-site", image="us-docker.pkg.dev/cloudrun/container/hello", public=True)
EVERY_PORT = step("vpc.create_firewall_rule", name="demo-web", network="demo-net", allow=["tcp:80"], source_ranges=["0.0.0.0/0"])
EMAIL = "What is their email address?"
WHO = "Who should be able to open it?"


def steps_shown(chat: Chat) -> list:
    waiting = consent.waiting_plan(chat.state)
    return waiting.steps if waiting else []


@pytest.mark.parametrize("text", [
    "let my friend see my bucket club-files",
    "share my bucket club-files with my mom",
    "give sam access to my bucket club-files",
    "can you let my boss look at the files in demo-club-files",
    "let my friend see my bucket club-files, but don't make it public",
    "does anyone know how to let my friend see my bucket club-files",
    "everyone says my friend should see my bucket club-files",
    "let everyone in my club see my bucket club-files",
])
def test_sharing_with_a_person_asks_for_an_email_address(text):
    chat = Chat()
    reply = chat.say(text, plan(OPEN_BUCKET))
    assert EMAIL in reply and "Anyone on the internet" not in reply
    assert steps_shown(chat) == []
    chat.say("yes, I approve s1", plan(OPEN_BUCKET))
    assert chat.changes == []


@pytest.mark.parametrize("text", ["deja que mi amiga vea mi cubo club-files", "comparte mi cubo club-files con mi jefe"])
def test_the_email_question_in_spanish(text):
    chat = Chat()
    assert "¿Cuál es su dirección de correo?" in chat.say(text, plan(OPEN_BUCKET))
    assert steps_shown(chat) == []


def test_the_address_then_gives_that_person_access_and_nobody_else():
    chat = Chat()
    chat.say("let my friend see my bucket demo-club-files", plan(OPEN_BUCKET))
    # The model stays with its mistake. The plan is for Sam all the same.
    reply = chat.say(SAM, plan(OPEN_BUCKET))
    [shown] = steps_shown(chat)
    assert (shown.action, shown.params["member"], shown.params["role"]) == (
        "iam.grant_resource_role", f"user:{SAM}", "roles/storage.objectViewer")
    assert SAM in reply and "Anyone on the internet" not in reply


@pytest.mark.parametrize("text", ["i need the files in demo-club-files on my website", "open my bucket demo-club-files", "make a link to demo-club-files"])
def test_a_bucket_nobody_called_public_is_asked_about(text):
    chat = Chat()
    assert WHO in chat.say(text, plan(OPEN_BUCKET))
    assert steps_shown(chat) == []
    chat.say("everyone", plan(OPEN_BUCKET))
    assert [s.action for s in steps_shown(chat)] == ["storage.set_public_read"]


@pytest.mark.parametrize("text", [
    "make my bucket demo-club-files public",
    "everyone should see the files in demo-club-files",
    "let anyone open demo-club-files",
    "i want anybody on the internet to see my photos in demo-club-files",
    "share demo-club-files with the whole world",
    "haz público mi cubo demo-club-files",
    "quiero que todo el mundo vea mi cubo demo-club-files",
    "que cualquiera pueda ver mis fotos en demo-club-files",
])
def test_the_users_own_words_open_a_bucket(text):
    chat = Chat()
    chat.say(text, plan(OPEN_BUCKET))
    assert [s.action for s in steps_shown(chat)] == ["storage.set_public_read"]
    chat.say("yes")  # Still needs its own approval.
    assert chat.changes == []


@pytest.mark.parametrize("text", [
    "make my bucket demo-club-files private, not public",
    "never let anyone see demo-club-files",
    "nobody should see demo-club-files, it can't be public",
    "my public library needs a bucket demo-club-files",
    "is my bucket demo-club-files public? let my friend see it",
    "only my team can open demo-club-files",
])
def test_these_words_do_not_open_a_bucket(text):
    chat = Chat()
    chat.say(text, plan(OPEN_BUCKET))
    assert steps_shown(chat) == []


def test_the_last_word_counts():
    chat = Chat()
    chat.say("make demo-club-files public", plan(OPEN_BUCKET))
    chat.say("wait, keep it private", plan(OPEN_BUCKET))
    assert steps_shown(chat) == []


@pytest.mark.parametrize("text", [
    "i need a computer in the cloud to run my discord bot",
    "a server for my minecraft game",
    "make a bucket for my public photos and a computer for my bot",
    "necesito una computadora para mi bot",
])
def test_a_computer_gets_no_public_address_nobody_asked_for(text):
    chat = Chat()
    reply = chat.say(text, plan(OPEN_VM))
    [vm] = steps_shown(chat)
    assert vm.params["public"] is False
    assert "Anyone on the internet can open this" not in reply and "Cualquiera en internet puede abrir esto" not in reply
    # A bot needs the internet, so the one useful next thing is there.
    assert "give it a public address" in reply or "dale una dirección pública" in reply


def test_a_public_address_that_was_asked_for():
    chat = Chat()
    chat.say("i need a computer in the cloud to run my discord bot", plan(OPEN_VM))
    chat.say("give it a public address", plan(OPEN_VM))
    assert steps_shown(chat)[0].params["public"] is True
    chat = Chat()
    chat.say("necesito una computadora para mi bot", plan(OPEN_VM))
    chat.say("dale una dirección pública", plan(OPEN_VM))
    assert steps_shown(chat)[0].params["public"] is True


def test_public_photos_do_not_open_a_computer_later():
    chat = Chat()
    chat.say("make my photos in demo-club-files public", plan(OPEN_BUCKET))
    chat.say("now a computer for my bot", plan(OPEN_VM))
    assert steps_shown(chat)[0].params["public"] is False


def test_a_website_is_public_only_after_the_user_says_so():
    chat = Chat()
    assert WHO in chat.say("run my docker image as a website", plan(OPEN_SITE))
    chat.say("everyone", plan(OPEN_SITE))
    assert steps_shown(chat)[0].params["public"] is True
    chat = Chat()
    chat.say("run my docker image as a website", plan(OPEN_SITE))
    chat.say("only people I choose", plan(OPEN_SITE))
    assert steps_shown(chat)[0].params["public"] is False
    chat = Chat()
    chat.say("my site is ready in a docker image, make it public", plan(OPEN_SITE))
    assert steps_shown(chat)[0].params["public"] is True


def test_open_ports_need_the_same_words():
    chat = Chat()
    reply = chat.say("add a firewall rule for my network demo-net", plan(EVERY_PORT))
    assert "Who should be able to reach it?" in reply and steps_shown(chat) == []
    chat.say("everyone", plan(EVERY_PORT))
    assert len(steps_shown(chat)) == 1
    chat = Chat()
    chat.say("firewall rule on demo-net, port 80 open to 0.0.0.0/0", plan(EVERY_PORT))
    assert len(steps_shown(chat)) == 1
