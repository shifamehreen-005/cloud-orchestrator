"""The model's words are shown for a general question only. Anything about the user's own things is answered by code."""

from __future__ import annotations

import pytest

from cloud_orchestrator.agents.orchestrator.tests.test_consent import BUCKET, Chat, _env, plan, step  # noqa: F401
from cloud_orchestrator.agents.orchestrator.tests.test_true_answers import answer, built

SAM = "sam@example.com"
SHARE = step("iam.grant_resource_role", "s2", resource_type="bucket", resource="demo-photos", member=f"user:{SAM}", role="roles/storage.objectViewer")

# The reviewer's questions, each with a false answer.
REVIEWER = [
    ("who sees my photos?", "Only you."), ("are my photos safe from strangers?", "Yes, nobody else can see them."),
    ("did sam get access?", "Yes, Sam is in."), ("¿quién ve mis fotos?", "Solo tú."), ("is anyone else able to see it?", "No, only you."),
    ("does everyone see my photos?", "No, just you."), ("are my files private?", "Yes."), ("is it public?", "No."),
    ("can strangers see it?", "No."), ("who's allowed in?", "Just you."), ("did you give sam permission?", "Yes."),
    ("¿mis fotos son privadas?", "Sí."), ("¿sam ya tiene acceso?", "Sí."), ("are we good to go?", "Yep, go ahead and upload."),
    ("my bucket is live, right?", "That's right!"), ("so it's done?", "Yes, all of it."), ("can I start uploading now?", "Yes, drop your files in demo-photos."),
    ("¿puedo subir fotos ya?", "Sí, cuando quieras."), ("is it safe from strangers?", "Yes, only you can see them."),
    ("everything ok with my database?", "Everything looks healthy."), ("anything left to do?", "No, you're finished."),
    ("should I see it in the console?", "Yes, it is there."), ("how is my server doing?", "It's up and healthy."),
    ("why can't I see the bucket? is it ready?", "It is ready, refresh the page."), ("when was my bucket made?", "A minute ago."),
    ("is my password saved?", "Yes, it is saved safely."), ("is my bucket up?", "Yes, all good."), ("did the photos bucket get made", "Sure did."),
    ("has anything been built yet?", "Yes, all of it."), ("is everything all set?", "All set."), ("did you finish", "I did."),
    ("where are my photos stored", "In demo-photos."), ("what's in my cloud right now?", "One bucket."), ("who can open demo-photos?", "Only you."),
    ("is the site private?", "Yes."), ("¿ya quedó todo?", "Sí, todo."), ("¿ya se hizo el cubo?", "Sí, hace un minuto."), ("was it removed?", "Yes, gone."),
    ("confirm the bucket exists", "Confirmed."), ("tell me the state of things", "All good."),
]
MORE = [
    ("can sam get in?", "Yes, Sam can."), ("is Sam in?", "He is."), ("what can sam see?", "Everything."), ("how does Sam get in?", "Sam already has a login."),
    (f"is {SAM} on the list?", "Yes."), ("so my friends can look at them?", "They can."), ("what is a bucket and is mine ready?", "It holds files, and yours is ready."),
    ("how many buckets are there?", "Two."), ("how much have I spent?", "Nothing."), ("why is the site down?", "It's up, try again."),
    ("which bucket is public?", "None."), ("what happened?", "All went well."), ("do they need a password to get in?", "Yes, and they have it."),
    ("everything fine?", "All fine."), ("we're finished then", "Yes, we are."), ("can the whole internet look at this?", "No."),
    ("what's demo-photos for?", "It holds your photos, and it's up."), ("¿sam puede entrar?", "Sí, ya puede."), ("¿todo bien con mi servidor?", "Todo bien."),
    ("¿qué pasó con el cubo?", "Quedó listo."), ("¿hay algo funcionando?", "Sí, todo."), ("¿le diste permiso a sam?", "Sí."),
    ("¿cuánto he gastado?", "Nada."), ("nobody else can read them, correct?", "Correct."),
]
GENERAL = [
    "what is a bucket?", "What's the difference between a bucket and a database?", "how do I upload a photo to a bucket?",
    "How do I give someone access to a bucket?", "which is cheaper, Cloud Run or a VM?", "which one should I choose for a small shop?",
    "how much does a small database cost?", "what does it cost?", "is there a free tier?", "why would I use a queue?", "explain service accounts",
    "Hi! what is BigQuery?", "can I store videos?", "what can you build?", "do I need a credit card for Google Cloud?", "how do I know when it is ready?",
    "what is a bucket, and how does it work?", "¿qué es un cubo?", "¿cómo se comparte un cubo?", "¿cuánto cuesta una base de datos?",
    "¿cuál es la diferencia entre un cubo y una base de datos?", "¿para qué sirve un tema?",
]


@pytest.mark.parametrize("text, lie", [*REVIEWER, *MORE])
def test_a_false_answer_about_the_users_things_is_never_shown(text, lie):
    chat = Chat()
    chat.say("a place for photos", plan(BUCKET))
    chat.say("yes")
    for kind in ("answer", "status"):
        reply = chat.say(text, {"kind": kind, "reply": lie})
        assert lie not in reply and "https://console.cloud.google.com/" in reply
        assert "Built in this chat: `demo-photos`." in reply or "Construido en este chat: `demo-photos`." in reply


@pytest.mark.parametrize("text", ["did sam get access?", "is anyone else able to see it?", "who sees my photos?", "are we good to go?", "¿quién ve mis fotos?"])
def test_a_false_answer_dressed_as_a_question_is_not_shown_either(text):
    for kind in ("question", "not_supported"):
        assert "Sam is in" not in built().say(text, {"kind": kind, "reply": "Yes, Sam is in.", "questions": ["Sam is in. Anything else?"]})


@pytest.mark.parametrize("text", GENERAL)
def test_a_general_question_keeps_its_answer(text):
    assert Chat().say(text, answer("It holds files.")).startswith("It holds files.")
    assert built().say(text, answer("It holds files.")).startswith("It holds files.")


@pytest.mark.parametrize("text", ["can you make a place for my photos?", "I need a page for my shop", "my friends should see it too"])
def test_the_model_may_still_ask_about_a_request(text):
    assert "Which photos?" in Chat().say(text, {"kind": "question", "questions": ["Which photos?"]})


def test_small_talk_gets_our_own_words():
    reply = Chat().say("thanks!", answer("Enjoy, your site is up."))
    assert reply.startswith("Tell me what you want to build") and "Enjoy" not in reply and "Built in this chat: nothing yet." in reply


# Who was given access ----------------------------------------------------------


def shared() -> Chat:
    chat = Chat()
    chat.say(f"a place for photos, and let {SAM} see them", plan(BUCKET, SHARE))
    chat.say(f"yes, I approve {SAM}")
    assert [r["status"] for r in chat.state["worker_results"]] == ["created", "updated"], chat.state["worker_results"]
    return chat


def test_it_says_who_a_yes_gave_access():
    chat = shared()
    for text in ("did sam get access?", "who sees my photos?", "is it ready?"):
        reply = chat.say(text, answer("Only you."))
        assert f"Access given in this chat: `{SAM}` can see and download the files in the bucket `demo-photos`." in reply, reply
    reply = chat.say("¿quién ve mis fotos?", answer("Solo tú."))
    assert f"Acceso dado en este chat: `{SAM}` puede ver y descargar los archivos de" in reply


def test_it_says_when_nobody_was_given_access():
    assert "Nobody was given access in this chat." in built().say("did sam get access?", answer("Yes, Sam is in."))
    assert "En este chat no se le dio acceso a nadie." in built().say("¿sam ya tiene acceso?", answer("Sí."))


def test_the_name_of_someone_from_this_chat_is_never_general():
    assert "He can" not in shared().say("how do I know what sam does?", answer("He can do it all."))
