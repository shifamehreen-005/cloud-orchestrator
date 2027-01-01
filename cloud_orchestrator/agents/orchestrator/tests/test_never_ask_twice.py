"""Twelve whole conversations: good questions, never the same one twice, and nothing the user said is forgotten.

The model is scripted, and often a bad listener: it asks the same thing again, in the same or in other words.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from orchestrator_core.busy import GoogleBusy
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.orchestrator.conversation import run_turn
from cloud_orchestrator.agents.orchestrator.tests.test_consent import Chat, _env, plan, step  # noqa: F401
from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
from cloud_orchestrator.agents.planner_agent import memory, session as sess

PHOTOS = step("storage.create_bucket", bucket="demo-photos")
QUEUE = step("pubsub.create_topic", "s2", topic="demo-finds")
LIST = step("firestore.create_db", "s3", database="demo-items")
SITE = step("cloud_run.deploy_service", service="demo-site", image="us-docker.pkg.dev/demo-project/app/site")
OPEN = step("storage.set_public_read", "s2", bucket="demo-photos")
SHARE = step("iam.grant_resource_role", "s2", resource_type="bucket", resource="demo-photos", role="roles/storage.objectViewer")
SQL = step("cloud_sql.create_instance", instance="demo-sql", database_version="MYSQL_8_0")
WHAT_APP = "What kind of app would you like to build?"
WHAT_DO = "What do you want your app to do?"
EMAIL = "What is their email address?"


def ask(*questions: str) -> dict[str, Any]:
    return {"kind": "question", "questions": list(questions), "steps": []}


class Talk:
    """One session. The last reply given to `say` is what the model keeps saying, however often it is asked."""

    def __init__(self) -> None:
        self.state: dict[str, Any] = {}
        self.said: list[tuple[str, str]] = []
        self.prompts: list[str] = []

    def say(self, text: str, *payloads: Any, broken: bool = False) -> str:
        queue = list(payloads)

        def model(prompt: str) -> str:
            self.prompts.append(prompt)
            if broken:
                raise GoogleBusy("bad_key")
            assert queue, f"Gemini was called for {text!r}"
            return json.dumps(queue.pop(0) if len(queue) > 1 else queue[0])

        with fake_runner() as cloud:
            _happy_cloud(cloud)
            reply = run_turn(text, state=self.state, complete_fn=model)
        self.said.append((text, reply))
        assert len(self.questions(reply)) <= 2, reply
        return reply

    @staticmethod
    def questions(reply: str) -> list[str]:
        return [q for q in re.findall(r"[^.?!\n]*\?", re.sub(r"\(http[^)]*\)|\"[^\"]*\"", "", reply)) if q.strip()]

    def times(self, words: str) -> int:
        """How many questions with these words the user was asked in the whole chat."""
        return sum(bool(re.search(words, q, re.I)) for _text, reply in self.said for q in self.questions(reply))

    def names(self) -> list[str]:
        return [value for s in self.state[sess.PLANNED_PLAN]["steps"] for key, value in s["params"].items()
                if key in ("bucket", "topic", "database", "service", "instance", "secret_id")]


def is_plan(reply: str) -> bool:
    return "### Plan" in reply


def test_1_a_model_that_keeps_asking_what_the_app_should_do():
    talk = Talk()
    assert talk.say("i want to make an app", ask(WHAT_APP)) == WHAT_APP
    reply = talk.say("something for my club", ask(WHAT_DO))
    assert is_plan(reply) and "Storage bucket" in reply and "I picked" in reply  # A safe default, and it says so.
    assert is_plan(talk.say("also a list of members", ask(WHAT_APP), plan(PHOTOS, LIST)))
    assert talk.names() == ["demo-photos", "demo-items"]
    assert "### Results" in talk.say("yes")
    talk.say("can you add more?", ask("What should it do next?"))
    assert talk.times("what") == 1


def test_2_you_pick():
    talk = Talk()
    talk.say("help me start", ask(WHAT_DO))
    reply = talk.say("idk, you pick", ask("How many people will use it?"))
    assert is_plan(reply) and "I picked" in reply and talk.times(r"\?") == 1
    assert talk.names() == ["demo-demo-project-files"]
    assert "leaves this to you" in talk.prompts[-1]
    reply = talk.say("ok but call it cats", plan(step("storage.create_bucket", bucket="demo-cats")))
    assert talk.names() == ["demo-cats"] and "I picked" not in reply
    assert "### Results" in talk.say("yes")


def test_3_who_gets_in_is_asked_twice_then_left_out():
    talk = Talk()
    talk.say("a bucket for photos", plan(PHOTOS))
    assert EMAIL in talk.say("let my friend see it", ask(EMAIL))
    again = talk.say("idk, whatever", plan(PHOTOS, SHARE))
    assert "sam@example.com" in again and not is_plan(again)
    reply = talk.say("you decide", plan(PHOTOS, {**SHARE, "params": {**SHARE["params"], "member": "user:made@up.com"}}))
    assert is_plan(reply) and talk.names() == ["demo-photos"]
    assert "I left out access for someone else" in reply and "made@up.com" not in reply
    assert "### Results" in talk.say("yes")
    talk.say("so who can see it now?", ask("Who should get access?"))
    talk.say("share it", ask("Who should I share it with?"))
    assert talk.times("email|share|access") == 2


def test_4_open_to_everyone_is_never_guessed():
    talk = Talk()
    talk.say("a bucket for club photos", plan(PHOTOS))
    talk.say("put the photos on my page", plan(PHOTOS, OPEN))
    talk.say("i dont know", plan(PHOTOS, OPEN))
    assert talk.times("open it") == 2
    reply = talk.say("whatever you think", plan(PHOTOS, OPEN))
    assert is_plan(reply) and "It stays private." in reply
    assert [s["action"] for s in talk.state[sess.PLANNED_PLAN]["steps"]] == ["storage.create_bucket"]
    reply = talk.say("make it public, everyone can open it", plan(PHOTOS, OPEN))
    assert is_plan(reply) and "I approve s2" in reply  # Asked for by the user, and still its own yes.
    assert "### Results" not in talk.say("yes")
    assert talk.times("open it") == 2


def test_5_which_one_to_delete_is_never_guessed():
    talk = Talk()
    which = "Which bucket should I delete?"
    guess = plan(step("storage.delete_bucket", bucket="demo-old"))
    assert talk.say("delete a bucket", ask(which)) == which
    again = talk.say("not sure", ask("What is the name of the bucket you want to remove?"))
    assert again != which and "exact name" in again
    reply = talk.say("you pick", ask(which), guess)
    assert not is_plan(reply) and "?" not in reply and reply.count('say "delete" and its name') == 1
    reply = talk.say("delete my bucket demo-old", guess)
    assert is_plan(reply) and "I approve s1" in reply
    assert talk.times("delete|remove|exact name") == 2


def test_6_a_name_change_keeps_everything_else():
    talk = Talk()
    talk.say("photos, a list of items and a queue, in europe-west1", {**plan(PHOTOS, QUEUE, LIST), "region": "europe-west1"})
    cats = step("storage.create_bucket", bucket="demo-cats")
    talk.say("call the bucket cats instead", plan(cats))  # The model forgets the rest.
    assert sorted(talk.names()) == ["demo-cats", "demo-finds", "demo-items"]
    assert talk.state[sess.PLANNED_PLAN]["region"] == "europe-west1"
    talk.say("actually no queue", {**plan(cats, step("firestore.create_db", "s2", database="demo-things")), "region": "us-central1"})
    assert talk.names() == ["demo-cats", "demo-items"]  # The model may not rename the list by itself.
    assert talk.state[sess.PLANNED_PLAN]["region"] == "europe-west1"
    talk.say("put it in us-east1", {**plan(cats, LIST), "region": "us-east1"})
    assert talk.state[sess.PLANNED_PLAN]["region"] == "us-east1"
    assert "### Results" in talk.say("yes") and talk.times(".") == 0


def test_7_a_no_forgets_nothing():
    talk = Talk()
    talk.say("i run a dorm lost and found", ask(WHAT_DO))
    talk.say("keep photos in europe-west1", {**plan(PHOTOS), "region": "europe-west1"})
    assert "cancelled" in talk.say("no")
    reply = talk.say("hmm, a queue then", ask(WHAT_DO), plan(QUEUE))
    assert is_plan(reply) and talk.names() == ["demo-finds"]
    assert talk.state[sess.PLANNED_PLAN]["region"] == "europe-west1"
    assert "dorm lost and found" in talk.prompts[-1] and WHAT_DO in talk.prompts[-1]
    assert "### Results" in talk.say("yes")
    assert talk.times("what") == 1


def test_8_a_yes_from_before_a_no_counts_for_nothing():
    talk = Talk()
    talk.say("a bucket for photos, public to everyone, and let sam@example.com see it", plan(PHOTOS, OPEN))
    talk.say("no")
    talk.say("a bucket for photos", plan(PHOTOS, OPEN))
    assert talk.times("open it") == 1
    grant = {**SHARE, "params": {**SHARE["params"], "member": "user:sam@example.com"}}
    reply = talk.say("just for me", plan(PHOTOS, grant))
    assert not is_plan(reply) and "email" in reply
    assert is_plan(talk.say("nobody else", plan(PHOTOS)))


def test_9_a_refused_key_forgets_nothing():
    talk = Talk()
    talk.say("i want an app", ask(WHAT_APP))
    assert "Google is busy" in talk.say("save who signs up for my club", broken=True)
    reply = talk.say("try again", ask(WHAT_APP), plan(LIST))
    assert is_plan(reply) and "save who signs up" in talk.prompts[-1]
    talk.say("what did you build?", {"kind": "status"})
    assert "### Results" in talk.say("yes") or is_plan(talk.said[-2][1])
    assert talk.times("what") == 1


def test_10_after_a_build_it_knows_what_is_there():
    talk = Talk()
    talk.say("a bucket for photos", plan(PHOTOS))
    talk.say("yes")
    talk.say("now an app that uses it", ask(WHAT_DO))
    assert "demo-photos" in talk.prompts[-1]
    reply = talk.say("tell people when there is a new photo", ask("What should the app do for people?"), plan(QUEUE))
    assert is_plan(reply) and talk.names() == ["demo-finds"]
    assert "### Results" in talk.say("yes")
    assert talk.times("what") == 1


def test_11_a_website_without_an_answer():
    talk = Talk()
    talk.say("how do i put my website online", {"kind": "answer", "reply": "Use Cloud Run."})
    talk.say("a container", ask("x"))
    bare = step("cloud_run.deploy_service", service="demo-site")
    reply = talk.say("i dont know its name", ask("What is your container image called?"), plan(bare))
    assert not is_plan(reply) and "I left out the website" in reply
    reply = talk.say("use the sample page", plan(bare))
    assert is_plan(reply) and talk.names() == ["demo-site"] and "It shows Google's sample page, not your site." in reply
    reply = talk.say("how do i put my website online?", {"kind": "answer", "reply": "Use Cloud Run."})
    assert reply.startswith("Who should be able to open it?")  # The plan for plain files, and a question that is new.
    assert talk.times("plain files") == 1 and talk.times("container image") == 2  # The other one is "plain files or a container image".


def test_12_where_a_database_user_signs_in_from_and_start_over():
    talk = Talk()
    user = step("cloud_sql.create_user", "s2", instance="demo-sql", username="demo-app")
    talk.say("a mysql database with a user", plan(SQL, user))
    talk.say("no idea", plan(SQL, user))
    assert talk.times("sign in from|connect from") == 2
    reply = talk.say("you choose", plan(SQL, user))
    assert is_plan(reply) and talk.names() == ["demo-sql"] and "the database user" in reply
    assert "accept the cost" in reply
    assert "forgot" in talk.say("start over")
    assert not talk.state[sess.CONVERSATION] and not talk.state[sess.ASKED]
    talk.say("a mysql database with a user", plan(SQL, user))
    assert "mysql database with a user" in talk.prompts[-1] and "Asked before" not in talk.prompts[-1]


@pytest.mark.parametrize("a,b,same", [
    (WHAT_APP, WHAT_DO, True),
    ("What would you like to build on Google Cloud?", WHAT_DO, True),
    (EMAIL, "Who should get access? Type their full email address.", True),
    ("Which bucket should I delete?", "What is the name of the bucket you want to remove?", True),
    ("Which bucket should I delete?", "Which topic should I delete?", False),
    (EMAIL, WHAT_DO, False),
    ("Who should be able to open it?", "Should the bucket be public?", True),
    ("How many guests do you expect?", "Do guests need to log in?", False),
])
def test_questions_are_compared_by_what_they_are_about(a, b, same):
    assert memory.is_same(memory.entry(a), memory.entry(b)) is same


def test_a_paid_piece_is_not_the_answer_to_you_pick():
    talk = Talk()
    talk.say("i want an app", ask(WHAT_APP))
    reply = talk.say("surprise me", plan(PHOTOS, {**SQL, "id": "s2"}))
    assert is_plan(reply) and talk.names() == ["demo-photos"] and "Not in this plan: SQL database server" in reply


def test_what_was_hidden_is_not_remembered():
    talk = Talk()
    talk.say("i want an app", ask(WHAT_APP))
    talk.say("a login, the password is DummyPass-123", ask(WHAT_DO))
    assert "DummyPass-123" not in json.dumps(talk.state) and "DummyPass-123" not in "".join(talk.prompts)


def test_a_new_wish_with_instead_is_not_a_name_change():
    talk = Talk()
    talk.say("photos and a list of items", plan(PHOTOS, LIST))
    talk.say("a queue called finds instead", plan(QUEUE))
    assert talk.names() == ["demo-finds"]


def test_do_it_after_all_brings_back_the_plan_from_before_the_no():
    talk = Talk()
    talk.say("a database for signups", plan(LIST))
    talk.say("no")
    talk.say("sorry, do it after all", plan(LIST))
    assert talk.names() == ["demo-items"]


def test_a_location_we_do_not_know_is_asked_about_once():
    talk = Talk()
    odd = {**plan(PHOTOS), "region": "mars-west1"}
    assert "not valid" in talk.say("a bucket in region mars-west1", odd)
    reply = talk.say("region mars-west1 please", odd)
    assert is_plan(reply) and "Location: us-central1" in reply and "because I don't know the location" in reply


def test_a_project_is_asked_for_once_and_then_remembered(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT")
    monkeypatch.delenv("GOOGLE_PROJECT_ID", raising=False)
    talk = Talk()
    talk.say("a bucket for photos", plan(PHOTOS))
    reply = talk.say("hm", plan(PHOTOS))
    assert talk.times("project") == 1 and "?" not in reply and "my project is my-project-123" in reply
    talk.say("my project is club-app-42", plan(PHOTOS))
    talk.say("call it cats", plan(step("storage.create_bucket", bucket="demo-cats")))
    assert talk.state[sess.CURRENT_PLAN]["project"] == "club-app-42" and talk.times("project") == 1


def test_an_address_that_was_just_typed_is_not_asked_for():
    talk = Talk()
    talk.say("a bucket for photos", plan(PHOTOS))
    grant = {**SHARE, "params": {**SHARE["params"], "member": "user:sam@example.com"}}
    reply = talk.say("let sam@example.com see my photos", ask(EMAIL), plan(PHOTOS, grant))
    assert is_plan(reply) and "sam@example.com" in reply and "Not in this plan" not in reply and talk.times("email") == 0


def test_what_the_plan_can_show_is_not_asked():
    talk = Talk()
    assert is_plan(talk.say("a bucket for photos", {**plan(PHOTOS), "questions": ["How many photos will you keep?"]}))


def test_the_name_of_a_piece_that_is_not_there_is_asked_once():
    def gone(cloud):
        cloud.on("gcloud", "secrets", "describe", returncode=1, stderr="ERROR: (gcloud.secrets.describe) NOT_FOUND: Secret [projects/1/secrets/demo-login] not found.")

    chat = Chat(gone)
    delete = plan(step("secret_manager.delete_secret", secret_id="demo-login"))
    first, second = (chat.say(text, delete) for text in ("delete the secret demo-login", "delete my secret demo-login"))
    assert "What is its exact name?" in first and "I can't find a secret" in second and "?" not in second.replace("?project", "")


def test_the_model_hears_what_failed():
    talk = Talk()
    talk.state[sess.WORKER_RESULTS] = [{"action": "pubsub.create_topic", "resource": "demo-finds", "status": "failed"}]
    talk.say("try something else", plan(PHOTOS))
    assert "could not finish these:\n- pubsub.create_topic demo-finds" in talk.prompts[-1]


def test_everything_nobody_asked_to_open_is_left_out():
    network = step("vpc.create_network", network="demo-net")
    door = step("vpc.create_firewall_rule", "s2", name="demo-door", network="demo-net", source_ranges=["0.0.0.0/0"], allow=["tcp:22"])
    talk = Talk()
    for text in ("a network with a firewall rule", "idk", "whatever"):
        reply = talk.say(text, plan(network, door))
    assert is_plan(reply) and [s["action"] for s in talk.state[sess.PLANNED_PLAN]["steps"]] == ["vpc.create_network"]
    talk = Talk()
    other = step("storage.create_bucket", "s3", bucket="demo-films")
    for text in ("photos and films", "idk", "whatever"):
        reply = talk.say(text, plan(PHOTOS, OPEN, other, {**OPEN, "id": "s4", "params": {"bucket": "demo-films"}}))
    assert is_plan(reply) and [s["action"] for s in talk.state[sess.PLANNED_PLAN]["steps"]] == ["storage.create_bucket"] * 2
