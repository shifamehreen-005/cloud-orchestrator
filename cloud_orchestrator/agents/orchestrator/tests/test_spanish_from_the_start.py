"""The reply is in the user's language from the first word, plan included. From live round 3."""

from __future__ import annotations

import pytest

from cloud_orchestrator.agents.orchestrator.tests.test_consent import Chat, _env, plan, step  # noqa: F401
from cloud_orchestrator.agents.planner_agent.planner import detect_language

# As Gemini wrote it, with its English reason.
PHOTOS = {**step("storage.create_bucket", bucket="demo-project-club-photos"), "why": "Create a storage bucket to keep club photos"}


def test_the_spanish_request_from_round_3_gets_a_spanish_plan():
    chat = Chat()
    reply = chat.say("necesito un lugar para guardar fotos de mi club", plan(PHOTOS))
    assert "Responde **sí** para construirlo." in reply and "| Pieza | Nombre |" in reply and "Costo:" in reply
    for english in ("Create a storage", "Storage bucket", "This is a plan only", "Reply **yes**", "Cost:", "Location"):
        assert english not in reply
    # Its second message, also without an accent.
    reply = chat.say("cuanto cuesta?", {"kind": "answer", "reply": "Los cubos cuestan muy poco."})
    assert "Tu plan no ha cambiado." in reply and "Construido en este chat: nada todavía." in reply


@pytest.mark.parametrize("text", [
    "necesito un lugar para guardar fotos de mi club", "quiero una base de datos", "crea un cubo", "hazme un sitio web",
    "cuanto cuesta?", "hola", "guardar fotos", "borra el secreto demo-login", "una lista de inscripciones para mi club",
    "¿puedes ayudarme?", "deja que mi amigo vea mi cubo", "crear bucket para mis fotos", "ayuda por favor", "quiero crear una app",
])
def test_spanish(text):
    assert detect_language(text) == "es"


@pytest.mark.parametrize("text", [
    "i need a database for my club signups", "creat a buket for my fotos pls", "delete the secret demo-login", "hi", "make me a bucket",
    "what is a bucket", "put it in el-paso-files", "los angeles photos bucket for my club", "a bucket", "bucket", "", "demo-la-casa",
    "let sam@es.example.com in", "an a la carte menu for my cafe",
])
def test_english(text):
    assert detect_language(text) == "en"


def test_the_language_follows_the_user():
    chat = Chat()
    chat.say("necesito un lugar para guardar fotos de mi club", plan(PHOTOS))
    assert "Construido en este chat" in chat.say("ok y bigquery?", {"kind": "answer", "reply": "BigQuery sirve para analizar datos."})
    assert "Reply **yes** to build it." in chat.say("sorry, can you say that in english please", plan(PHOTOS))


def test_an_english_answer_to_a_spanish_question_is_asked_for_again():
    chat = Chat()
    asked = []

    def model(prompt: str) -> str:
        import json

        asked.append(prompt)
        english = {"kind": "answer", "reply": "A bucket is a folder in the cloud where you can store files."}
        return json.dumps(english if len(asked) == 1 else {"kind": "answer", "reply": "Un cubo es una carpeta en la nube."})

    from cloud_orchestrator.agents.orchestrator.conversation import run_turn

    reply = run_turn("que es un cubo", state=chat.state, complete_fn=model)
    assert len(asked) == 2 and "Spanish" in asked[1]
    assert reply.startswith("Un cubo es una carpeta en la nube.") and "Built in" not in reply


def test_an_english_question_to_a_spanish_user_is_asked_for_again():
    chat = Chat()
    replies = iter(['{"kind": "question", "questions": ["What should the app do for your club?"]}', '{"kind": "question", "questions": ["¿Qué debe hacer la app para tu club?"]}'])

    from cloud_orchestrator.agents.orchestrator.conversation import run_turn

    assert run_turn("quiero una app para mi club", state=chat.state, complete_fn=lambda _p: next(replies)) == "¿Qué debe hacer la app para tu club?"
