"""What a plan must ask or say before the yes: MySQL sign-in places, and what a new server can't do."""

from __future__ import annotations

import pytest

from orchestrator_core import plan_facts, secrecy

from cloud_orchestrator.agents.orchestrator.plan_view import plan_view
from cloud_orchestrator.agents.orchestrator.tests.test_consent import VM, Chat, _env, plan, step  # noqa: F401
from cloud_orchestrator.agents.planner_agent import session as sess

ASK = "Where will the database user `demo-app` sign in from?"
ASK_ES = "¿Desde dónde entrará el usuario `demo-app`?"
SERVER = step("cloud_sql.create_instance", instance="demo-sql", root_password="{{secret_1}}", database_version="MYSQL_8_0")
SAID = "a mysql database with a user. the password is DummyPass-123"


@pytest.fixture(autouse=True)
def _wipe():
    yield
    secrecy.forget_everything()


def user(**params):
    return step("cloud_sql.create_user", "s2", instance="demo-sql", username="demo-app", password="{{secret_1}}", **params)


def host_in(chat: Chat):
    return chat.state[sess.CURRENT_PLAN]["steps"][-1]["params"].get("host", "")


@pytest.mark.parametrize("made_up", [{}, {"host": ""}, {"host": "%"}, {"host": "10.0.0.5"}, {"host": "localhost"}])
def test_a_mysql_user_is_asked_where_they_sign_in_from(made_up):
    chat = Chat()
    reply = chat.say(SAID, plan(SERVER, user(**made_up)))
    assert ASK in reply and "### Plan" not in reply
    assert host_in(chat) == ""
    assert not plan_view(chat.state)["agree_text"]


def test_the_question_in_spanish():
    assert ASK_ES in Chat().say("¿puedes crear una base mysql? la contraseña es DummyPass-123", plan(SERVER, user()))


@pytest.mark.parametrize(
    "answer,host", [("from any address", "%"), ("desde cualquier lugar", "%"), ("only 203.0.113.7", "203.0.113.7")]
)
def test_the_answer_is_used_and_shown(answer, host):
    chat = Chat()
    chat.say(SAID, plan(SERVER, user()))
    reply = chat.say(answer, plan(SERVER, user(host=host)))
    assert "### Plan" in reply and host_in(chat) == host
    assert ("any address" if host == "%" else host) in reply


def test_any_address_counts_when_the_model_forgets_it():
    chat = Chat()
    chat.say(SAID, plan(SERVER, user()))
    chat.say("any address", plan(SERVER, user()))
    assert host_in(chat) == "%"


def test_postgres_is_not_asked():
    server = {**SERVER, "params": {**SERVER["params"], "database_version": "POSTGRES_16"}}
    chat = Chat()
    said = "a postgres database with a user. the password is DummyPass-123"
    assert "### Plan" in chat.say(said, plan(server, user(host="%"))) and host_in(chat) == ""


def test_a_server_we_do_not_know_is_checked_before_the_user_is_made():
    chat = Chat()
    assert "### Plan" in chat.say("add a database user, the password is DummyPass-123", plan(user(host="%")))
    assert host_in(chat) == ""  # cloud_sql.create_user then asks when it is a MySQL server.


def test_any_address_is_said_in_words():
    params = {"instance": "demo-sql", "username": "demo-app", "host": "%"}
    assert "This user can sign in from any address that can reach the server." in plan_facts.facts("cloud_sql.create_user", params)
    assert "Este usuario puede entrar desde cualquier dirección que llegue al servidor." in plan_facts.facts(
        "cloud_sql.create_user", params, "es"
    )


NO_ADDRESS = {
    "en": "It has no public address, so it can't download packages from the internet without extra setup (Cloud NAT).",
    "es": "No tiene dirección pública, así que no puede descargar paquetes de internet sin una configuración extra (Cloud NAT).",
}
NEEDS_ADDRESS = {
    "en": "The server needs a public address for this. Turn it on first, on its Connections page in the Google Cloud console.",
    "es": "Para esto el servidor necesita una dirección pública. Actívala antes, en su página Conexiones de la consola de Google Cloud.",
}


@pytest.mark.parametrize("language", ["en", "es"])
def test_a_plan_says_what_the_server_can_not_do(language):
    ask = "a small server please" if language == "en" else "¿puedes crear un servidor?"
    allow = step("cloud_sql.set_authorized_network", instance="demo-sql", network="203.0.113.7")
    for raw, said in ((VM, NO_ADDRESS), (allow, NEEDS_ADDRESS)):
        chat = Chat()
        assert said[language] in chat.say(ask, plan(raw))
        assert said[language] in plan_view(chat.state)["plan_steps"][0]["facts"]


def test_a_public_server_does_not_say_it_has_no_address():
    said = " ".join(plan_facts.facts("compute.create_vm", {**VM["params"], "public": True}))
    assert "no public address" not in said and "Anyone on the internet" in said
