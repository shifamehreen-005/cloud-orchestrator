"""What the model left out of a plan and could hurt is never put back by code: a delete, a paid piece, access, or anything public."""

from __future__ import annotations

import pytest

from cloud_orchestrator.agents.orchestrator.tests.test_consent import _env, plan, step  # noqa: F401
from cloud_orchestrator.agents.orchestrator.tests.test_never_ask_twice import LIST, OPEN, PHOTOS, QUEUE, SHARE, SQL, Talk, ask, is_plan
from cloud_orchestrator.agents.planner_agent import session as sess

DROP = step("cloud_sql.delete_instance", "s2", instance="demo-shop")
SAM = {**SHARE, "params": {**SHARE["params"], "member": "user:sam@example.com"}}
SERVER = {**SQL, "id": "s2"}
OPEN_SITE = step("cloud_run.deploy_service", "s2", service="demo-site", image="us-docker.pkg.dev/demo-project/app/site", public=True)
EXPIRES = step("storage.set_lifecycle_rule", "s2", bucket="demo-photos", expire_after_days=3)
FIRST = {
    "delete": ("delete my database server demo-shop and make a bucket for photos", DROP, 'say "delete demo-shop"'),
    "paid": ("a bucket for photos and a mysql server", SERVER, 'say "add a sql database server"'),
    "access": ("a bucket for photos, and let sam@example.com see it", SAM, 'say "let sam@example.com use the bucket demo-photos"'),
    "public": ("a bucket for photos, public for everyone", OPEN, 'say "make demo-photos public"'),
    "site": ("a bucket for photos and my site us-docker.pkg.dev/demo-project/app/site, public for everyone", OPEN_SITE, 'say "make demo-site public"'),
    "expires": ("a bucket for photos that deletes files after 3 days", EXPIRES, "No longer in the plan: Storage bucket `demo-photos`"),
}


def actions(talk: Talk) -> list[str]:
    return [s["action"] for s in talk.state[sess.PLANNED_PLAN]["steps"]]


@pytest.mark.parametrize("kind, text", [
    ("delete", "name the bucket demo-photos and keep demo-shop"),
    ("delete", "name the bucket demo-photos and leave demo-shop alone"),
    ("delete", "Keep demo-shop, I still need it. Call the bucket demo-photos"),
    ("delete", "I changed my mind about demo-shop, and the name of the bucket is demo-photos"),
    ("delete", "put it in europe-west1"),
    ("delete", "call it photos"),
    ("paid", "that is too expensive, name the bucket demo-photos"),
    ("paid", "call the bucket photos and put it in region us-east1"),
    ("access", "sam left the team, name the bucket demo-photos"),
    ("access", "call it photos"),
    ("public", "rename it to demo-photos"),
    ("site", "the name of the bucket is demo-photos"),
    ("expires", "call it photos, and save everything for years"),
])
def test_it_is_not_put_back_and_the_reply_says_so(kind, text):
    first, risky, how = FIRST[kind]
    talk = Talk()
    assert is_plan(talk.say(first, plan(PHOTOS, risky)))
    reply = talk.say(text, plan(PHOTOS))
    assert is_plan(reply) and actions(talk) == ["storage.create_bucket"]
    assert reply.count("No longer in the plan: ") == 1 and how in reply
    assert "### Results" in talk.say("yes")
    assert "No longer in the plan" not in talk.say("and a queue", plan(QUEUE))


@pytest.mark.parametrize("kind", FIRST)
def test_a_model_that_only_repeats_its_question_does_not_keep_it_either(kind):
    first, risky, how = FIRST[kind]
    talk = Talk()
    talk.say("i want an app", ask("What should your app do?"))
    talk.say(first, plan(PHOTOS, risky))
    reply = talk.say("hmm, leave that alone", ask("What should your app do?"))
    assert actions(talk) == ["storage.create_bucket"] and how in reply and "I kept the rest of the plan." in reply


def test_only_a_delete_on_the_plan_and_no_answer_leaves_nothing_to_agree_to():
    talk = Talk()
    talk.say("i want an app", ask("What should your app do?"))
    talk.say("delete my database server demo-shop", plan(DROP))
    reply = talk.say("wait, i need it", ask("What should your app do?"))
    assert not is_plan(reply) and 'say "delete demo-shop"' in reply
    assert "no plan waiting" in talk.say("yes, I approve s1")


def test_a_plain_piece_is_still_kept():
    talk = Talk()
    talk.say("photos, a list and a queue", plan(PHOTOS, QUEUE, LIST))
    reply = talk.say("call the bucket cats", plan(step("storage.create_bucket", bucket="demo-cats")))
    assert sorted(actions(talk)) == ["firestore.create_db", "pubsub.create_topic", "storage.create_bucket"] and "No longer" not in reply


def test_what_ran_is_not_called_gone_from_the_plan():
    talk = Talk()
    talk.say("delete my database server demo-shop", plan(DROP))
    talk.say("yes, I approve s1")
    reply = talk.say("a bucket called photos", plan(PHOTOS))
    assert actions(talk) == ["storage.create_bucket"] and "No longer in the plan" not in reply
