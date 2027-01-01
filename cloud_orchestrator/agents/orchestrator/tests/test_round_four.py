"""What the real chats of round 4 showed. Each chat is played again, with what the model said scripted."""

from __future__ import annotations

import pytest

from cloud_orchestrator.agents.orchestrator.plan_view import plan_view
from cloud_orchestrator.agents.orchestrator.tests.test_consent import _env, plan, step  # noqa: F401
from cloud_orchestrator.agents.orchestrator.tests.test_never_ask_twice import EMAIL, LIST, OPEN, PHOTOS, QUEUE, SHARE, Talk, ask, is_plan
from cloud_orchestrator.agents.planner_agent import session as sess

HELLO = "us-docker.pkg.dev/cloudrun/container/hello"
IMAGE = "us-docker.pkg.dev/my-project/club/site"
SITE = step("cloud_run.deploy_service", service="demo-site", image=HELLO, public=True)
SQL = step("cloud_sql.create_instance", instance="demo-login-db", database_version="POSTGRES_16")
SQL_DB = step("cloud_sql.create_database", "s2", instance="demo-login-db", database="demo_users")


def says(text: str, kind: str = "answer") -> dict:
    return {"kind": kind, "reply": text, "steps": []}


def actions(talk: Talk) -> list[str]:
    return [s["action"] for s in talk.state[sess.PLANNED_PLAN]["steps"]]


# 1. A question about the plan on screen ----------------------------------------


@pytest.mark.parametrize("text, words", [
    ("ok what will it cost", "usually $0"), ("what will it cost?", "usually $0"), ("how much is it", "usually $0"),
    ("what is in it", "Storage bucket `demo-photos`"), ("what happens next", "When you agree, I build it"),
])
@pytest.mark.parametrize("kind", ["answer", "status"])
def test_1_a_question_about_the_plan_is_answered_and_the_plan_stays(text, words, kind):
    talk = Talk()
    talk.say("a bucket for photos and a queue", plan(PHOTOS, QUEUE))
    reply = talk.say(text, says("I can't tell.", kind))
    assert words in reply and "Your plan has not changed." in reply
    assert "### Results" in talk.say("yes")


def test_1_the_cost_of_a_paid_plan_is_told_from_the_plan():
    talk = Talk()
    talk.say("a postgres server for logins", plan(SQL))
    reply = talk.say("ok what will it cost", says("It is free."))
    assert "about $8 a month" in reply and "It is free" not in reply and "yes, I accept the cost" in reply


# 2. No plan, so nothing is "not in this plan" ------------------------------------


def test_2_what_the_app_is_for_gives_a_plan():
    talk = Talk()
    talk.say("i want to make an app", ask("What should your app do?"))
    reply = talk.say("its for my book club", plan(LIST))
    assert is_plan(reply) and "Not in this plan" not in reply and "I picked this for you: database." in reply


def test_2_without_a_plan_the_reply_never_names_this_plan():
    talk = Talk()
    reply = talk.say("its for my book club", plan(LIST))
    assert not is_plan(reply) and "this plan" not in reply and reply.count("?") == 1


# 3. What we understood becomes a plan ---------------------------------------------


@pytest.mark.parametrize("question", [
    "Is your website made of plain files (like HTML and CSS) or does it run as a container image?",
    "Is it a folder of HTML files, or a container?",
])
def test_3_html_files_lead_to_a_plan(question):
    talk = Talk()
    talk.say("i want my website online", ask(question))
    reply = talk.say("its just some html files")
    assert "Who should be able to open it?" in reply and "To get a plan, say" not in reply
    reply = talk.say("everyone")
    assert is_plan(reply) and actions(talk) == ["storage.create_bucket", "storage.set_public_read"]
    assert "upload your files" in reply
    assert "type: **yes" in talk.say("yes")  # Opening it to everybody still needs its own words.


@pytest.mark.parametrize("second", [plan(SQL), says("I can't do that.", "not_supported")])
def test_3_a_signup_database_is_planned_at_once(second):
    talk = Talk()
    refused = {"kind": "not_supported", "service": "Cloud SQL", "closest_action": "cloud_sql.create_instance"}
    reply = talk.say("i want the password to be sunshine99 for my signup database", refused, second)
    assert is_plan(reply) and "SQL database server" in reply and "To get a plan, say" not in reply
    assert "sunshine99" not in reply + "".join(talk.prompts)


@pytest.mark.parametrize("piece", ["firewall rule", "virtual machine", "cloud run"])
def test_3_only_plain_pieces_are_called_private_and_free(piece):
    talk = Talk()
    talk.say("i want an app", ask("What should your app do?"))
    assert "It is private and usually $0" not in talk.say(f"a {piece} please", ask("What should your app do?"))


# 4. A bucket that is not ours ------------------------------------------------------


@pytest.mark.parametrize("text", ["let my friend see my bucket club-files", "give sam access to my bucket club-files"])
def test_4_a_bucket_we_may_not_change_is_told_before_any_question(text):
    talk = Talk()
    reply = talk.say(text, ask("What is your friend's email address?"))
    assert "I can't change `club-files`" in reply and "?" not in reply.replace("?project=", "")
    assert "console.cloud.google.com/storage/browser/club-files" in reply and "serviceaccounts" not in reply


def test_4_the_name_comes_later():
    talk = Talk()
    talk.say("let my friend see my photos", ask(EMAIL))
    reply = talk.say("its called club-files", ask(EMAIL))
    assert "I can't change `club-files`" in reply and talk.times("email") == 1


@pytest.mark.parametrize("kind", ["bucket", "storage_bucket", "storage bucket"])
def test_4_the_link_is_the_page_of_that_kind_of_piece(kind):
    share = {**SHARE, "params": {**SHARE["params"], "resource": "club-files", "resource_type": kind, "member": "user:sam@example.com"}}
    reply = Talk().say("let sam@example.com see my bucket club-files", plan(share))
    assert "iam-admin" not in reply and "serviceaccounts" not in reply


def test_4_no_email_address_never_becomes_a_new_bucket():
    talk = Talk()
    talk.say("let my friend see my photos", ask(EMAIL))
    talk.say("idk", ask(EMAIL))
    reply = talk.say("i dont have it", plan(PHOTOS))
    assert not is_plan(reply) and "needs their email address" in reply


def test_4_our_own_bucket_is_still_shared():
    talk = Talk()
    talk.say("a bucket for photos", plan(PHOTOS))
    talk.say("yes")
    assert talk.say("let my friend see my bucket demo-photos", ask(EMAIL)).startswith(EMAIL)


def test_4_a_new_bucket_with_any_name_is_not_taken_for_one_of_theirs():
    reply = Talk().say("make a bucket for my photos, its called club-files", ask("Who should be able to open it?"))
    assert "can't change" not in reply and "Who should be able to open it?" in reply


# 5. Your image, or a sample you said yes to -----------------------------------------


def test_5_the_image_is_asked_for_once_with_an_example():
    talk = Talk()
    reply = talk.say("my site is ready in a docker image, make it public", plan(SITE))
    assert not is_plan(reply) and "What is the address of your container image? For example:" in reply
    reply = talk.say(IMAGE, plan({**SITE, "params": {**SITE["params"], "image": IMAGE}}))
    assert is_plan(reply) and IMAGE in reply and "sample" not in reply


def test_5_the_sample_page_only_after_a_yes_to_it():
    talk = Talk()
    talk.say("my site is ready in a docker image, make it public", plan(SITE))
    reply = talk.say("i dont know", plan(SITE))
    assert not is_plan(reply) and "I left out the website" in reply and talk.times("container image") == 1
    reply = talk.say("ok use the sample page", plan(SITE))
    assert is_plan(reply) and "It shows Google's sample page, not your site." in reply


def test_5_a_no_to_the_sample_is_a_no():
    talk = Talk()
    talk.say("my site is ready in a docker image", plan(SITE))
    assert not is_plan(talk.say("don't use the sample page", plan(SITE)))


# 6. How-to answers in the user's words -----------------------------------------------


@pytest.mark.parametrize("built", [False, True])
def test_6_how_to_upload_has_real_steps(built):
    talk = Talk()
    if built:
        talk.say("a bucket for photos", plan(PHOTOS))
        talk.say("yes")
    reply = talk.say("how do i upload a file to a bucket", says("You can upload a file to a bucket using the storage upload blob action."))
    assert "Choose Upload, then Upload files." in reply and "upload blob" not in reply


@pytest.mark.parametrize("name", ["storage upload blob", "storage.upload_blob", "`storage_upload_blob`"])
def test_6_the_name_of_an_action_is_never_shown(name):
    reply = Talk().say("what is a good way to keep big files", says(f"A bucket is good for big files. Use the {name} action for it."))
    assert "A bucket is good for big files." in reply and "blob" not in reply


# 7. The cheapest --------------------------------------------------------------------


def test_7_the_paid_plan_offers_the_cheaper_one_and_takes_the_answer():
    talk = Talk()
    reply = talk.say("my app needs a login database", plan(SQL, SQL_DB))
    assert 'To take it, say "the cheaper one".' in reply
    reply = talk.say("the cheaper one", plan(SQL, SQL_DB))
    assert is_plan(reply) and actions(talk) == ["firestore.create_db"]
    assert "I changed the SQL database server to a Firestore database" in reply and "No longer in the plan" not in reply


def test_7_whatever_is_cheapest_switches_and_says_so():
    talk = Talk()
    talk.say("my app needs a login database", plan(SQL, SQL_DB))
    reply = talk.say("whatever is cheapest", plan(SQL, SQL_DB))
    assert actions(talk) == ["firestore.create_db"] and "You asked for the cheapest" in reply


def test_7_a_named_sql_engine_is_kept():
    talk = Talk()
    talk.say("i need a postgres database", plan(SQL))
    reply = talk.say("whatever size is cheapest", plan(SQL))
    assert actions(talk) == ["cloud_sql.create_instance"] and "the cheaper one" in reply


# 8. Words ---------------------------------------------------------------------------


def test_8_the_plan_names_the_piece_and_not_its_number():
    talk = Talk()
    reply = talk.say("a bucket for photos that everyone can open", plan(PHOTOS, OPEN))
    assert "| Public access | `demo-photos` |" in reply and reply.count("| Storage bucket |") == 1
    assert "- Public access `demo-photos`: " in reply and "Step s2" not in reply and "s2, " not in reply
    assert "Public access (s2) needs its own approval: " in reply
    assert "yes, I approve s2" in plan_view(talk.state)["agree_text"] and "yes, I approve s2" in reply


@pytest.mark.parametrize("questions", [
    ["What should your app do? For example: keep photos, save a list, or send alerts?"],
    ["What should your app do?", "For example, can it keep photos, save a list, or send alerts?"],
])
def test_8_an_example_is_not_a_second_question(questions):
    reply = Talk().say("i want to make an app", ask(*questions))
    assert "1." not in reply and "2." not in reply and reply.startswith("What should your app do?")


def test_8_gpus_are_the_part_we_cannot_do():
    reply = Talk().say("i want a kubernetes thing with 3 gpus", {"kind": "not_supported", "service": "Kubernetes Engine", "missing_part": "GPUs"})
    assert "but not this part yet: GPUs." in reply and "can't build Kubernetes" not in reply
