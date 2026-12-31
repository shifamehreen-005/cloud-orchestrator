"""What the chat says was built comes from worker results. The model's words never decide it."""

from __future__ import annotations

import json

import pytest

from orchestrator_core.messages import next_steps, results_card
from orchestrator_core.server import resource_cards
from orchestrator_core.services import cloud_sql

from cloud_orchestrator.agents.orchestrator.tests.test_consent import (  # noqa: F401
    BUCKET, OTHER, PROJECT, VM, Chat, _env, plan, step,
)
from cloud_orchestrator.agents.planner_agent import session as sess

NOTHING = "Built in this chat: nothing yet."
NOTHING_ES = "Construido en este chat: nada todavía."
PHOTOS = "Built in this chat: `demo-photos`."
OFF_TOPIC = "I only help with Google Cloud. Tell me what you want to build."
REMOVE = step("storage.delete_bucket", bucket="demo-photos")
CHECK = "[Check Google Cloud to be sure.](https://console.cloud.google.com/"
# None of the filter's words are in these.
UNSEEN_CLAIMS = ["Yep, demo-photos awaits your uploads.", "Consider the photos sorted!", "Tu depósito te espera."]


def answer(text: str) -> dict:
    return {"kind": "answer", "reply": text}


def built(*steps, cloud_rules=None) -> Chat:
    chat = Chat(cloud_rules)
    chat.say("a place for photos", plan(*(steps or (BUCKET,))))
    chat.say("yes")
    return chat


def remove(chat: Chat, raw=REMOVE) -> str:
    chat.say("delete it", plan(raw))
    return chat.say("yes, I approve s1")


def last_line(reply: str) -> str:
    return reply.rstrip().split("\n")[-1]


# 1. Every answer ends with the line -------------------------------------------


@pytest.mark.parametrize("text", ["A bucket holds files.", "Which photos?", "Your bucket is ready.", *UNSEEN_CLAIMS])
def test_every_answer_ends_with_what_was_built(text):
    assert last_line(Chat().say("tell me more", answer(text))) == NOTHING
    assert last_line(built().say("tell me more", answer(text))) == PHOTOS


def test_the_line_also_ends_other_model_answers():
    manual = {"kind": "not_supported", "service": "Spanner", "manual_steps": ["Open the page."]}
    extra = {**answer("A bucket holds files."), "steps": [BUCKET]}
    for payload in (manual, extra):
        assert last_line(Chat().say("tell me more", payload)) == NOTHING


def test_the_line_comes_after_the_waiting_plan():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    reply = chat.say("what is a bucket", answer("A bucket holds files."))
    assert "Reply **yes** to build it." in reply and last_line(reply) == NOTHING


def test_the_line_in_spanish():
    assert last_line(Chat().say("¿qué es un cubo?", answer("Un cubo guarda archivos."))) == NOTHING_ES


def test_off_topic_and_refused_stay_one_line():
    for chat in (Chat(), built()):
        assert chat.say("write a poem", {"kind": "off_topic"}) == OFF_TOPIC
        assert "\n" not in chat.say("delete every project", {"kind": "refused"})


# 1. Questions about state -----------------------------------------------------

STATE = [
    "is it ready", "Is it ready yet?", "is my bucket done?", "does the bucket exist?", "did you make it?", "are you done?",
    "have you built it", "so, is everything set up?", "is demo-photos live?", "what did you build?", "what have you created so far?",
    "tell me if it's ready", "is it working?", "what's running?", "status?", "was the bucket deleted?", "is the database there?",
    "did it work?", "is it finished?", "what do I have now?", "has it been created?",
    "is anything running?", "is there anything running?", "do I have a bucket?", "what buckets do I have?", "is the server on?",
]
STATE_ES = [
    "¿está listo?", "ya está?", "¿existe mi cubo?", "¿lo creaste?", "¿ya terminaste?", "¿qué has construido?", "¿está funcionando?",
    "¿se creó el depósito?", "dime si está listo", "¿qué tengo ahora?", "¿tengo algún cubo?",
]
ACCESS = ["who has access?", "who can see my photos?", "is my bucket public?", "can anyone open it?", "does sam@example.com have access?"]
ACCESS_ES = ["¿quién tiene acceso?", "¿quién puede ver mis fotos?", "¿es público mi cubo?"]


@pytest.mark.parametrize("kind", ["answer", "question", "off_topic", "not_supported"])
@pytest.mark.parametrize("text", STATE[:4])
def test_a_state_question_never_shows_model_text(text, kind):
    says = {"kind": kind, "reply": UNSEEN_CLAIMS[0], "questions": [UNSEEN_CLAIMS[1]], "service": "Spanner"}
    for chat, line in ((Chat(), NOTHING), (built(), PHOTOS)):
        reply = chat.say(text, says)
        assert reply.startswith(f"{line} {CHECK}") and "\n" not in reply
        assert f"project={PROJECT}" in reply


@pytest.mark.parametrize("text", STATE)
def test_state_questions_are_recognised(text):
    assert Chat().say(text, answer(UNSEEN_CLAIMS[0])).startswith(f"{NOTHING} {CHECK}")


@pytest.mark.parametrize("text", STATE_ES)
def test_state_questions_are_recognised_in_spanish(text):
    reply = Chat().say(text, answer(UNSEEN_CLAIMS[2]))
    assert reply.startswith(f"{NOTHING_ES} [Revisa Google Cloud para estar seguro.](https://console.cloud.google.com/")


@pytest.mark.parametrize("text", ACCESS)
def test_who_has_access_is_not_guessed(text):
    reply = built().say(text, answer("Only you can see it."))
    assert reply.startswith("I can't see from here who has access.") and "Only you" not in reply
    assert last_line(reply).startswith(f"{PHOTOS} {CHECK}iam-admin/iam?project={PROJECT}")


@pytest.mark.parametrize("text", ACCESS_ES)
def test_who_has_access_in_spanish(text):
    assert Chat().say(text, answer("Solo tú.")).startswith("Desde aquí no puedo ver quién tiene acceso.")


def test_the_model_can_also_call_it_a_status_question():
    reply = built().say("how's my stuff doing", {"kind": "status", "reply": UNSEEN_CLAIMS[0]})
    assert reply.startswith(f"{PHOTOS} {CHECK}") and UNSEEN_CLAIMS[0] not in reply


@pytest.mark.parametrize(
    "text",
    ["what is a bucket?", "how do I know when it is ready?", "is there a free tier?", "does Google Cloud have a trial?",
     "why is it called a bucket?", "can I store videos?", "does it work with python?", "is it set up for free?", "is it expensive?", "what does it cost?", "¿qué es un cubo?"],
)
def test_general_questions_keep_their_answer(text):
    assert Chat().say(text, answer("A bucket holds files.")).startswith("A bucket holds files.")


@pytest.mark.parametrize(
    "text",
    ["I need a page to see if it is working.", "an app to see who can open the door", "let me know if it fails",
     "todos excepto eve@example.com pueden verlo", "quiero que mi sitio esté en línea"],
)
def test_a_request_is_not_a_state_question(text):
    assert "Which one?" in Chat().say(text, {"kind": "question", "questions": ["Which one?"]})
    reply = Chat().say(text, answer("A bucket holds files."))
    assert reply.startswith(("Tell me what you want to build", "Dime qué quieres construir")) and "A bucket holds files." not in reply


def test_a_state_question_keeps_the_plan_waiting():
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    reply = chat.say("is it ready?", answer(UNSEEN_CLAIMS[0]))
    assert "Your plan has not changed. Reply **yes** to build it." in reply and last_line(reply).startswith(NOTHING)
    chat.say("yes")
    assert chat.names_built() == ["demo-photos"]


def test_a_new_request_with_a_state_question_is_still_planned():
    assert "### Plan" in Chat().say("is it ready? also add a bucket", plan(BUCKET))


# 2. The list is right ---------------------------------------------------------


def test_a_deleted_piece_leaves_the_list_and_is_named():
    chat = built()
    remove(chat)
    said = "Built in this chat: nothing that is still there. Removed: `demo-photos`."
    assert last_line(chat.say("tell me more", answer("A bucket holds files."))) == said
    assert chat.say("does it exist?", answer("Yes.")).startswith(said)
    # Also a few turns later.
    chat.say("what is a topic", answer("A topic passes messages along."))
    assert last_line(chat.say("tell me more", answer("A bucket holds files."))) == said


def test_a_piece_made_again_is_back_on_the_list():
    chat = built()
    remove(chat)
    chat.say("make it again", plan(BUCKET))
    chat.say("yes")
    assert last_line(chat.say("tell me more", answer("A bucket holds files."))) == PHOTOS


def test_only_the_deleted_kind_leaves():
    chat = built(step("pubsub.create_topic", topic="demo-a"), step("pubsub.create_subscription", "s2", subscription="demo-a", topic="demo-a"), BUCKET)
    remove(chat, step("pubsub.delete_subscription", subscription="demo-a"))
    line = last_line(chat.say("tell me more", answer("A bucket holds files.")))
    assert line == "Built in this chat: `demo-a`, `demo-photos`. Removed: `demo-a`."


def _refuse(cloud):
    cloud.on("gcloud", "storage", "buckets", "create", "gs://demo-cats", returncode=1, stderr="ERROR: (gcloud.x) PERMISSION_DENIED: permission denied")


def test_a_failed_or_skipped_piece_is_not_on_the_list():
    after = {**step("storage.upload_blob", "s3", bucket="demo-cats", source="x.jpg"), "depends_on": ["s1"]}
    chat = built(OTHER, {**BUCKET, "id": "s2"}, after, cloud_rules=_refuse)
    assert {r["status"] for r in chat.state[sess.WORKER_RESULTS]} == {"failed", "created"}
    assert last_line(chat.say("tell me more", answer("A bucket holds files."))) == PHOTOS


def _run(chat: Chat, *results) -> None:
    from orchestrator_core import built as pieces

    chat.state[sess.CREATED_RESOURCES] = pieces.after(chat.state.get(sess.CREATED_RESOURCES) or [], results)


def result(action, resource, status, message="") -> dict:
    return {"action": action, "resource": resource, "status": status, "message": message}


def test_things_that_were_only_asked_for_are_not_called_built():
    chat = Chat()
    _run(
        chat,
        result("firestore.create_db", "demo-db", "created"),
        result("vertex.train_custom", "demo-train", "created"),
        result("dataproc.submit_pyspark_batch", "demo-batch", "created", "Dataproc Serverless PySpark batch 'demo-batch' submitted"),
    )
    line = last_line(chat.say("tell me more", answer("A bucket holds files.")))
    assert line == "Built in this chat: `demo-db`. Asked for, not finished when I last looked: `demo-train`, `demo-batch`."


def test_a_delete_that_is_not_finished_does_not_say_removed():
    chat = Chat()
    _run(chat, result("firestore.create_db", "demo-db", "created"))
    _run(chat, result("firestore.delete_db", "demo-db", "updated", "Asked Google to delete the database. This is not finished yet."))
    line = last_line(chat.say("tell me more", answer("A bucket holds files.")))
    assert line == "Built in this chat: `demo-db`. Removal asked for, not finished when I last looked: `demo-db`."
    _run(chat, result("firestore.delete_db", "demo-db", "ok", "database already absent"))
    line = last_line(chat.say("tell me more", answer("A bucket holds files.")))
    assert line == "Built in this chat: nothing that is still there. Removed: `demo-db`."


def test_pieces_inside_a_deleted_piece_go_with_it(monkeypatch):
    monkeypatch.setattr(cloud_sql, "_database_name", str)  # It does not take the prefix's hyphen.
    chat = built(
        step("cloud_sql.create_database", instance="demo-sql", database="shop"),
        step("cloud_sql.create_database", "s2", instance="demo-other", database="blog"),
        cloud_rules=lambda cloud: cloud.on("gcloud", "sql", "databases", "describe", returncode=1, stderr="HTTPError 404: The database was not found"),
    )
    chat.say("yes, I accept the cost")
    remove(chat, step("cloud_sql.delete_instance", instance="demo-sql"))
    assert last_line(chat.say("tell me more", answer("Hi."))) == "Built in this chat: `demo_blog`. Removed: `demo-sql`."
    [gone] = [c for c in resource_cards(chat.state, []) if c["outcome"] == "removed"]
    assert gone["took"] == ["cloud_sql.create_database:demo_shop"]


@pytest.mark.parametrize(
    "item",
    [
        result("storage.create_bucket", "demo-old", "exists_owned"),
        result("storage.create_bucket", "demo-old", "failed", "already there, but different: its location is eu."),
        result("storage.create_bucket", "demo-old", "needs_approval"),
        result("storage.create_bucket", "demo-old", "not_supported"),
        result("iam.grant_role", PROJECT, "updated"),
        result("cloud_run.deploy_service", "demo-web", "updated"),
        result("storage.delete_bucket", "demo-old", "ok", "bucket already absent"),
    ],
)
def test_what_is_not_built(item):
    chat = Chat()
    _run(chat, item)
    assert last_line(chat.say("tell me more", answer("A bucket holds files."))) == NOTHING


def test_no_offer_to_delete_what_is_gone():
    chat = built()
    remove(chat)
    reply = chat.say("now a place for cats", plan(OTHER))
    assert "demo-photos" not in reply


# 4. Tips ----------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "es"])
def test_no_upload_tip_when_there_is_no_bucket(language):
    for item in (
        result("storage.delete_bucket", "demo-photos", "deleted"),
        result("storage.delete_bucket", "demo-photos", "ok", "bucket already absent"),
        result("storage.create_bucket", "demo-photos", "failed", "permission denied"),
        result("pubsub.create_topic", "demo-a", "failed"),
        result("pubsub.delete_topic", "demo-a", "deleted"),
    ):
        said = " ".join(next_steps([item], language))
        assert "gcloud" not in said and "confirm" not in said, item
    made = [result("storage.create_bucket", "demo-photos", "created")]
    assert "gs://demo-photos/" in next_steps(made, language)[0]
    assert "gcloud" not in " ".join(next_steps([*made, result("storage.delete_bucket", "demo-photos", "deleted")], language))


def test_the_whole_reply_after_a_delete_has_no_tip():
    reply = remove(built())
    assert "gcloud storage cp" not in reply and "| deleted |" in reply and "[open]" not in reply


# 3. Messages that must be seen ------------------------------------------------

VM_NOTE = "It has no public address. Connect with: gcloud compute ssh demo-vm --zone=us-central1-a --project=demo-project --tunnel-through-iap."
SEEN = [
    (result("compute.create_vm", "demo-vm", "created", f"VM 'demo-vm' created in zone 'us-central1-a' as e2-micro. {VM_NOTE}"), VM_NOTE, "No tiene dirección pública. Conéctate con: gcloud compute ssh demo-vm"),
    (result("storage.create_bucket", "demo-a", "exists_owned", "The bucket already exists. I could not check: its location."), "I could not check: its location.", "No pude comprobar: su ubicación."),
    (result("storage.create_bucket", "demo-a", "failed", "already there, but different: its location is eu, the plan says us-central1. Nothing was changed. Use another name, or ask for it as it is now."),
     "Already there, but different: its location is eu, the plan says us-central1. Nothing was changed.", "Ya existe, pero es distinto: su ubicación es eu, el plan dice us-central1. No se cambió nada."),
    (result("firestore.delete_db", "demo-db", "updated", "Asked Google to delete the database. This is not finished yet."), "This is not finished yet.", "Todavía no ha terminado."),
    (result("cloud_sql.create_user", "demo-app", "created", "This user can sign in from any address (%), as long as it can reach the server."), "sign in from any address (%)", "Este usuario puede entrar desde cualquier dirección (%)"),
    (result("secret_manager.create_secret", "demo-key", "exists_owned", "Your new password was not saved. This secret was already there, and it keeps its old value. Ask me to add a new version to change it."),
     "new password was not saved", "contraseña nueva no se guardó"),
]


@pytest.mark.parametrize("item,english,spanish", SEEN, ids=[s[0]["action"] + s[0]["status"] for s in SEEN])
def test_the_table_and_the_page_show_what_must_be_known(item, english, spanish):
    for language, words in (("en", english), ("es", spanish)):
        [row] = [line for line in results_card([item], language=language).split("\n") if f"`{item['resource']}`" in line and line.startswith("|")]
        assert words in row
        [card] = resource_cards({"worker_results": [item], "reply_language": language, "planned_project_id": PROJECT}, [])
        assert words in card["note"]
        # The next turn clears the results. The page still knows.
        if item["status"] != "failed":
            chat = Chat()
            _run(chat, item)
            [card] = resource_cards({**chat.state, "reply_language": language}, [])
            assert words in card["note"]


@pytest.mark.parametrize(
    "item",
    [
        result("storage.create_bucket", "demo-a", "created"),
        result("storage.create_bucket", "demo-a", "exists_owned", "The bucket already exists."),
        result("firestore.create_db", "demo-db", "created", "created in us-central1"),
        result("storage.delete_bucket", "demo-a", "ok", "bucket already absent"),
        result("cloud_run.deploy_service", "demo-web", "created", "Cloud Run service created."),
    ],
)
def test_nothing_is_added_when_the_status_says_it_all(item):
    [card] = resource_cards({"worker_results": [item]}, [])
    assert card["note"] == ""


def test_a_message_cannot_break_the_table():
    item = result("storage.create_bucket", "demo-a", "failed", "one | two\nthree")
    [row] = [line for line in results_card([item]).split("\n") if "two" in line]
    assert row.count("|") == 6 and "three" in row


def test_the_page_knows_what_became_of_a_piece():
    cards = resource_cards({"worker_results": [
        result("storage.delete_bucket", "a", "deleted"), result("storage.delete_bucket", "b", "ok", "bucket already absent"),
        result("firestore.delete_db", "c", "updated", "Asked Google to delete the database. This is not finished yet."),
        result("vertex.train_custom", "d", "created"), result("storage.create_bucket", "e", "created"),
    ]}, [])
    assert [c["outcome"] for c in cards] == ["removed", "gone", "asked", "asked", ""]
    assert json.dumps(cards)
