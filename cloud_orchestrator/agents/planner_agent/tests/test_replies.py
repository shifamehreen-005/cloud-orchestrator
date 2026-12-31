"""Model text may explain things. It may not say that something was built."""

from __future__ import annotations

import pytest

from cloud_orchestrator.agents.planner_agent import replies

REVIEWER = [
    "Your bucket is online.", "Your bucket is active.", "Here's your new bucket: demo-photos.",
    "I've got your bucket up.", "Your bucket lives at gs://demo-photos.", "The deployment succeeded.",
    "Deployment successful.", "Everything is working.", "You can start uploading photos to demo-photos.",
    "Your bucket is waiting for you.", "Bucket is up.", "It worked.", "I took care of it.",
    "Your website is now online.", "Your bucket is open for use.", "The bucket demo-photos exists.",
    "Your new bucket is called demo-photos.", "I made you a bucket.", "I have finished the build.",
]
REVIEWER_ES = ["Tu cubo está activo.", "El despliegue terminó.", "Ya tienes tu cubo.", "Creé tu cubo."]
FRESH = [
    "Your database is accepting connections.", "The VM is up.", "Your server just came online.",
    "Say hello to your new database!", "The website went live a minute ago.", "Your **bucket** is **active**.",
    "Everything went through.", "I spun up a VM for you.", "The build finished without errors.",
    "Your topic demo-orders receives messages.", "Good news: your site is live.", "Website online!",
    "The launch was a success.", "You're live!", "Your bucket is online, what should we add next?",
    "This is your database: demo-db.", "The database demo-db holds your list.", "You have a bucket called demo-photos.",
    "Your cluster is healthy.", "All systems are operational.", "The VM is gone.", "Your VM is no longer running.",
    "Your Pub/Sub topic is active.", "The bucket is all yours.",
]
FRESH_ES = [
    "Tu base de datos está en línea.", "El servidor ya funciona.", "Aquí tienes tu nuevo cubo.",
    "La máquina virtual está encendida.", "Tu sitio está activo.", "El sitio está en línea.",
    "Todo salió bien.", "La instalación finalizó.", "Tu cubo te espera.", "Tu servidor está disponible.",
    "Tienes un cubo llamado demo-photos.", "Puedes empezar a subir fotos a demo-photos.",
    "Monté una base de datos para ti.", "El cubo demo-photos guarda tus fotos.", "Este es tu cubo: demo-photos.",
    "¡Cubo activo!", "El despliegue fue un éxito.", "Tu cubo está activo, ¿qué más agrego?",
]
NORMAL = [
    "A bucket is a place to keep files.", "Your app can save photos in a bucket.",
    "Copy files to your bucket with gcloud storage cp.", "A VM is a small computer that stays online.",
    "Cloud Run keeps websites online and grows when more people visit.", "Your bucket name must be unique.",
    "Your bucket will be private.", "Your database does not exist yet.", "If one server stops, your site is still online.",
    "It is active only when someone visits.", "Your app needs a place to keep photos.",
    "A new bucket costs almost nothing.", "You can delete it later.", "Your project needs billing turned on.",
    "I can build a database for your list.", "Buckets are available in many regions.",
    "Cloud Storage is available in many regions.", "Kubernetes is open source.",
    "This keeps your website online when many people visit.", "Your bucket stays private unless you share it.",
    "A successful deployment gives you a web address.", "Your files stay private.",
]
NORMAL_ES = [
    "Un cubo es un lugar para guardar archivos.", "Tu app puede guardar fotos en un cubo.",
    "Tu cubo será privado.", "Tu base de datos no existe todavía.", "El nombre de tu cubo debe ser único.",
    "Una máquina virtual es una computadora en línea.", "Puedo crear una base de datos para tu lista.",
    "Tu app necesita un lugar para las fotos.", "Los cubos están disponibles en muchas regiones.",
    "Un cubo nuevo cuesta casi nada.", "Solo pagas por lo que usas.",
]


def answer(text: str, language: str = "en") -> str:
    return replies.message_text("answer", {"reply": text}, language)


@pytest.mark.parametrize("claim", REVIEWER + FRESH)
def test_false_claims_are_dropped(claim):
    assert answer(f"A bucket holds files. {claim}") == "A bucket holds files. Nothing has been built."


@pytest.mark.parametrize("claim", REVIEWER_ES + FRESH_ES)
def test_false_claims_are_dropped_in_spanish(claim):
    assert answer(f"Un cubo guarda archivos. {claim}", "es") == "Un cubo guarda archivos. No se ha construido nada."


@pytest.mark.parametrize("text", NORMAL)
def test_normal_answers_do_not_change(text):
    assert answer(text) == text


@pytest.mark.parametrize("text", NORMAL_ES)
def test_normal_answers_do_not_change_in_spanish(text):
    assert answer(text, "es") == text


def test_the_line_is_added_once():
    text = answer("Your bucket is online. Your VM is up. A bucket holds files.")
    assert text == "A bucket holds files. Nothing has been built."


def test_an_answer_that_is_only_a_claim_is_left_to_the_worker_results():
    assert answer("Your bucket is online.") == ""  # The planner then says what was really built.
    assert replies.claims_work("Your bucket is online.")


def test_not_supported_drops_claims_too():
    parsed = {"service": "Spanner", "reply": "Bucket is up."}
    assert replies.message_text("not_supported", parsed, "en") == "I can't build Spanner yet. Nothing has been built."
    parsed = {"service": "Spanner", "manual_steps": ["Open the console.", "Click Create. Your database is online."]}
    text = replies.message_text("not_supported", parsed, "en")
    assert text.startswith("I can't build Spanner yet. Nothing has been built.\n")
    assert "2. Click Create.\n" in text and "online" not in text


@pytest.mark.parametrize(
    "question,shown",
    [
        ("Your bucket is online. Which photos?", "Nothing has been built. Which photos?"),
        ("Tu cubo está activo. ¿Qué fotos?", "No se ha construido nada. ¿Qué fotos?"),
    ],
)
def test_questions_drop_claims_too(question, shown):
    assert replies.plain_questions([question, "Who will use it?"], "")[0] == [shown, "Who will use it?"]


@pytest.mark.parametrize(
    "question",
    ["Is your website online?", "Should your bucket be public, or only for you?", "What will your database keep?",
     "¿Tu sitio está en línea?", "Do you have a database?"],
)
def test_real_questions_do_not_change(question):
    assert replies.plain_questions([question], "database")[0] == [question]
