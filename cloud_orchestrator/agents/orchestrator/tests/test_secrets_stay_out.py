"""Whole turns: the secret is looked for everywhere it could end up. No cloud, no Gemini."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import sys
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import cloud_orchestrator.fake_llm as fake_llm
from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator.agent import app as web_app
from cloud_orchestrator.agents.orchestrator.agent import build_workflow
from cloud_orchestrator.agents.orchestrator.tests.test_consent import Chat, _env, plan, step  # noqa: F401
from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan
from orchestrator_core import devlog, events, secrecy, server
from orchestrator_core.registry import all_actions
from orchestrator_core.testing import fake_runner

worker = sys.modules[execute_plan.__module__]
S = "DummyPass-123"
GOOGLE = "AI" + "zaSy" + "Dummy0" * 5
KEY_BLOCK = "-----BEGIN " + "PRIVATE KEY-----\nRHVtbXkw\n-----END " + "PRIVATE KEY-----"
SAVE = "save this in secret manager. "


class Page:
    """The real web app, ADK runner and agents. Records everything that could leak."""

    def __init__(self, monkeypatch, caplog):
        self.prompts: list[str] = []
        self.answers: list = []
        self.shown: dict = {}
        self.terminal, self.seen, self.replies = io.StringIO(), [], []
        self.caplog = caplog
        caplog.set_level(logging.DEBUG)
        monkeypatch.setattr(fake_llm, "complete_json", self._model)
        monkeypatch.setenv("FAKE_LLM", "1")
        devlog.uninstall()
        self.backend = server.AdkChatBackend(build_workflow())
        self.client = TestClient(server.create_app(self.backend, load_env=False))
        devlog.install(stream=self.terminal, style="json", level=logging.DEBUG, force=True)
        self.stop = events.subscribe(lambda e: self.seen.append(e.to_dict()))

    def _model(self, prompt: str) -> str:
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        return json.dumps(answer(prompt) if callable(answer) else answer)

    def say(self, text: str, answer=None) -> dict:
        self.answers = [] if answer is None else [answer]
        with fake_runner() as self.cloud:
            _happy_cloud(self.cloud)
            if secrecy.holds_key(text):
                # The page refuses these (tests/test_page_yes.py). The terminal chat takes them.
                reply = self.client.portal.call(self.backend.send, text)
                body = {**self.client.get("/api/snapshot").json(), "reply": reply}
            else:
                on_screen = {k: self.shown[k] for k in ("plan_id", "plan_hash") if text == "yes"}
                body = self.client.post("/api/chat", json={"message": text, **on_screen}).json()
        self.shown = body
        self.replies.append(body["reply"])
        return body

    def session(self) -> str:
        async def read():
            return await self.backend._runner.session_service.get_session(
                app_name=self.backend._app_name, user_id=server.USER_ID, session_id=self.backend._session_id
            )
        return asyncio.run(read()).model_dump_json()

    def everything(self) -> dict[str, str]:
        return {
            "model": "\n".join(self.prompts),
            "session and events": self.session(),
            "event bus": json.dumps(self.seen, default=str),
            "devlog": self.terminal.getvalue(),
            "terminal": self.caplog.text,
            "reply": "\n".join(self.replies),
            "snapshot": self.client.get("/api/snapshot").text,
            "dag": self.client.get("/dag").text,
        }

    def assert_nowhere(self, *secrets: str) -> None:
        for place, text in self.everything().items():
            for secret in secrets:
                for form in {secret, json.dumps(secret)[1:-1]}:
                    assert form not in text, f"{secret!r} is in the {place}"


@pytest.fixture
def page(monkeypatch, caplog):
    made = Page(monkeypatch, caplog)
    with made.client:
        yield made
    made.stop()
    devlog.uninstall()


def last_placeholder(prompt: str) -> str:
    """What a model that follows the prompt does: copy the placeholder out of the user's message."""
    return re.findall(r"\{\{secret_\d+\}\}", prompt.split("\nUSER:\n")[1])[-1]


def keep_it(prompt: str) -> dict:
    return plan(step("secret_manager.create_secret", secret_id="demo-login", value=last_placeholder(prompt)))


FORMS = [
    "password: {}", "password={}", "my password is {}", "the admin login is {}", "contraseña es {}", "DB_PASS={}",
    "la contraseña de la base es {}, ¿la guardas?", "apiKey: {}", "client_secret: {}", "passwd {}", "javascriptKey={}",
    "https://bob:{}@charts.example/x", "Authorization: Bearer {}", '{{"db": {{"password": "{}"}}}}', "auth:\n  pwd: {}\n  user: sam",
]


@pytest.mark.parametrize("form, secret", [*((f, S) for f in FORMS), ("here: {}", KEY_BLOCK), ("here: {}", "gh" + "p_" + "Dummy0" * 6)])
def test_a_typed_secret_reaches_only_the_command(page, form, secret):
    page.say(SAVE + form.format(secret), keep_it)
    page.assert_nowhere(secret)
    body = page.say("yes")
    assert body["results"][0]["status"] == "created", body["reply"]
    assert any(secret in str(call.get("stdin")) for call in page.cloud.calls)
    page.assert_nowhere(secret)
    assert secret not in "".join(secrecy.kept(key)[0] for key in secrecy._held if secrecy.kept(key))


def test_values_are_wiped_on_reset_and_at_the_end(page):
    before = set(secrecy._held)  # Other tests in this process may have left chats open.

    def mine() -> str:
        return next(k for k in secrecy._held if k not in before and S in secrecy.kept(k))

    page.say(f"password: {S}", keep_it)
    key = mine()
    page.client.post("/api/session/reset")
    assert secrecy.kept(key) == ()
    page.say(f"password: {S}", keep_it)
    key = mine()
    page.client.__exit__(None, None, None)
    assert secrecy.kept(key) == ()
    page.client.__enter__()


def test_the_page_shows_the_message_without_the_secret(page):
    body = page.say(f"my password is {S}", keep_it)
    assert body["messages"][0]["text"] == "my password is ***"
    assert "{{" not in json.dumps([body["reply"], body["messages"], body["plan_steps"]])


@pytest.mark.parametrize("text, words", [
    (f"my key is {GOOGLE}", "Keys go on the Connect step"),
    (f"usa " + "ya" + "29." + "a0Dummy-" * 4 + " por favor, ¿sí?", "Las claves van en el paso Connect"),
])
def test_a_google_key_gets_one_fixed_line(page, text, words):
    body = page.say(text)
    assert words in body["reply"] and "\n" not in body["reply"]
    assert page.prompts == []
    page.assert_nowhere(GOOGLE, "a0Dummy-")
    assert not any(secrecy.kept(k) and GOOGLE in secrecy.kept(k) for k in secrecy._held)


def test_a_google_key_does_not_drop_the_waiting_plan():
    chat = Chat()
    chat.say("photos", plan(step("storage.create_bucket", bucket="demo-photos")))
    chat.say(f"my key is {GOOGLE}")
    chat.say("yes")
    assert chat.names_built() == ["demo-photos"]


def test_the_bare_answer_to_the_question(page):
    page.say("keep my database password safe", {"kind": "question", "questions": ["What password should I store?"]})
    page.say("sunshine99", keep_it)
    page.assert_nowhere("sunshine99")


def test_a_wiped_value_is_asked_for_again():
    chat = Chat()
    chat.say(f"save my password: {S}", plan(step("secret_manager.create_secret", secret_id="demo-login", value="{{secret_1}}")))
    secrecy.forget(chat.state[sess.SECRET_HOLDER])
    reply = chat.say("yes")
    assert "type it again" in reply.lower() and chat.changes == []
    again = chat.say("and a bucket", plan(step("secret_manager.create_secret", secret_id="demo-login", value="{{secret_1}}")))
    assert "type it again" in again.lower() and consent.waiting_plan(chat.state) is None
    chat.say("password: Dummy-456", plan(step("secret_manager.create_secret", secret_id="demo-login", value="{{secret_2}}")))
    chat.say("yes")
    assert chat.names_built() == ["demo-login"]


def test_a_placeholder_never_reaches_the_cloud():
    body = {"project": "demo-project", "region": "us-central1", "name_prefix": "demo", "create_resources": True,
            "steps": [step("secret_manager.create_secret", secret_id="demo-login", value="{{secret_1}}")]}
    with fake_runner() as cloud:
        result = execute_plan(body)["results"][0]
    assert result["status"] == "failed" and "Type it again" in result["message"]
    assert not any("{{" in str(call) for call in cloud.calls)


def test_a_hidden_value_cannot_widen_access():
    key = "t-widen"
    text = secrecy.take(key, "password: allUsers")
    member = secrecy.PLACEHOLDER.search(text).group(0)
    body = {"project": "demo-project", "region": "us-central1", "name_prefix": "demo", "create_resources": True,
            "steps": [step("iam.grant_resource_role", resource_type="bucket", resource="demo-photos", member=member, role="roles/storage.objectViewer")]}
    with fake_runner() as cloud:
        result = execute_plan(body, reveal=lambda params: secrecy.fill(key, params))["results"][0]
    assert result["status"] == "failed"
    assert not any("allUsers" in str(call) for call in cloud.calls)


def test_a_handler_that_fails_does_not_print_it(page):
    page.say(SAVE + f"password: {S}", keep_it)
    with pytest.MonkeyPatch.context() as patch:
        action = all_actions()["secret_manager.create_secret"]

        def explode(params, _ctx):
            raise RuntimeError(f"no luck with {params.value.get_secret_value()}")

        patch.setattr(worker, "get", lambda name: replace(action, handler=explode) if name == action.name else None)
        page.say("yes")
    page.assert_nowhere(S)


SECRET_SETTINGS = {
    "env": {"DB_PASS": S}, "values_yaml": f"auth:\n  password: {S}", "parameters": {"password": S, "javascriptKey": S, "inputTopic": "x"},
    "attributes": {"token": S, "apiKey": S}, "rows": [{"password": S, "passwd": S}], "documents": [{"token": S, "client_secret": S}],
    "repo_url": f"https://u:{S}@h.example/charts", "message": f"password={S}", "password": S, "root_password": S, "value": S,
}


@pytest.mark.parametrize("language", ["en", "es"])
def test_no_setting_of_any_action_shows_it(language):
    from orchestrator_core import plan_facts
    from orchestrator_core.messages import plan_card

    for name, action in all_actions().items():
        keys = {f.alias or k for k, f in action.params.model_fields.items()}
        params = {k: v for k, v in SECRET_SETTINGS.items() if k in keys}
        said = " ".join(plan_facts.facts(name, params, language))
        assert S not in said, (name, said)
        params = {k: SECRET_SETTINGS.get(k, "demo-x") for k in keys}
        card = plan_card({"project": "demo-project", "region": "us-central1", "steps": [step(name, **params)]}, language=language)
        assert S not in card
        # Our own words are not taken for a secret.
        assert secrecy.for_people(card) == card, name


@pytest.mark.parametrize("params, secret", [
    ({"values_yaml": "adminPassword: modelmade99"}, "modelmade99"),
    ({"values_yaml": "a: 1", "repo_url": "https://bob:pw12345@charts.example/x"}, "pw12345"),
])
def test_a_secret_the_model_wrote_is_not_shown(page, params, secret):
    body = page.say("install grafana on gke with some admin login", plan(
        step("gke.helm_install", cluster="demo-c", release="demo-g", chart="grafana", **params)))
    assert body["plan_steps"]
    assert secret not in json.dumps(body) and secret not in page.client.get("/dag").text


def test_adk_web_uses_the_same_mask():
    """`adk web` loads `app`, not the page's runner."""
    from google.adk.runners import InMemoryRunner

    assert any(type(p).__name__ == "KeepSecretsOut" for p in web_app.plugins)
    assert any(type(p).__name__ == "KeepSecretsOut" for p in InMemoryRunner(app=web_app).plugin_manager.plugins)


TEN = [
    "a place to put my holiday photos",
    "I need a login page and a list of sign-ups",
    "a bucket called password-reset-photos",
    "I need a place for passwords",
    "secret_id: demo-login",
    "make a VM in europe-west1-b, project demo-project-12",
    "send me a message when someone signs up at https://acme.com/join",
    "let sam@example.com read my photos",
    "¿puedes crear un cubo para mis fotos de la clase?",
    "delete photos after 30 days and keep 3 old versions",
]


@pytest.mark.parametrize("text", TEN)
def test_ordinary_messages_reach_the_model_unchanged(page, text):
    body = page.say(text, {"kind": "question", "questions": ["What is it for?"]})
    assert text in page.prompts[0].split("\nUSER:\n")[1]
    assert body["messages"][0]["text"] == text
    assert text in json.loads(page.session())["state"][sess.ORIGINAL_USER_REQUEST]
