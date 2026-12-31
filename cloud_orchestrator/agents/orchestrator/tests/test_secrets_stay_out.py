"""Whole turns: the secret is looked for everywhere it could end up. No cloud, no Gemini."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import sys
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import cloud_orchestrator.fake_llm as fake_llm
from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator.agent import app as web_app
from cloud_orchestrator.agents.orchestrator.agent import build_workflow
from cloud_orchestrator.agents.orchestrator.tests.test_consent import BUCKET, Chat, _env, plan, step  # noqa: F401
from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan
from orchestrator_core import devlog, events, secrecy, secret_box, server
from orchestrator_core.registry import all_actions
from orchestrator_core.testing import fake_runner

worker = sys.modules[execute_plan.__module__]
S = "DummyPass-123"
GOOGLE = "AI" + "zaSy" + "Dummy0" * 5
KEY_BLOCK = "-----BEGIN " + "PRIVATE KEY-----\nRHVtbXkw\n-----END " + "PRIVATE KEY-----"
SAVE = "save this in secret manager. "
IN_CHAT = "Don't type passwords in the chat. You'll get a box for it on the plan."


class Page:
    """The real web app, ADK runner and agents. Records everything that could leak."""

    def __init__(self, monkeypatch, caplog):
        self.prompts: list[str] = []
        self.answers: list = []
        self.shown: dict = {}
        self.terminal, self.seen, self.replies, self.answered = io.StringIO(), [], [], []
        self.caplog = caplog
        caplog.set_level(logging.DEBUG)
        monkeypatch.setattr(fake_llm, "complete_json", self._model)
        monkeypatch.setenv("FAKE_LLM", "1")
        devlog.uninstall()
        self.backend = server.AdkChatBackend(build_workflow())
        self.client = TestClient(server.create_app(lambda: self.backend, load_env=False))
        self.client.post("/api/session/start")  # The page does this when it opens.
        devlog.install(stream=self.terminal, style="json", level=logging.DEBUG, force=True)
        self.stop = events.subscribe(lambda e: self.seen.append(e.to_dict()))

    def _model(self, prompt: str) -> str:
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        return json.dumps(answer(prompt) if callable(answer) else answer)

    def say(self, text: str, answer=None, secrets=None) -> dict:
        """`secrets` is what was typed in the boxes on the plan. It goes with the yes."""
        self.answers = [] if answer is None else [answer]
        with fake_runner() as self.cloud:
            _happy_cloud(self.cloud)
            if secrecy.holds_key(text):
                # The page refuses these (tests/test_page_yes.py). The terminal chat takes them.
                reply = self.client.portal.call(self.backend.send, text)
                body = {**self.client.get("/api/snapshot").json(), "reply": reply}
            else:
                on_screen = {k: self.shown[k] for k in ("plan_id", "plan_hash") if text == self.shown.get("agree_text")}
                if secrets is not None:
                    on_screen["secrets"] = secrets
                body = self.client.post("/api/chat", json={"message": text, **on_screen}).json()
        self.shown = body
        self.answered.append(json.dumps(body))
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
            "answers to the page": "\n".join(self.answered),
            "dag": self.client.get("/dag").text,
            "gcloud arguments": json.dumps([call["args"] for call in self.cloud.calls]),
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


SAVE_IT = plan(step("secret_manager.create_secret", secret_id="demo-login"))


FORMS = [
    "password: {}", "password={}", "my password is {}", "the admin login is {}", "contraseña es {}", "DB_PASS={}",
    "la contraseña de la base es {}, ¿la guardas?", "apiKey: {}", "client_secret: {}", "passwd {}", "javascriptKey={}",
    "https://bob:{}@charts.example/x", "Authorization: Bearer {}", '{{"db": {{"password": "{}"}}}}', "auth:\n  pwd: {}\n  user: sam",
]


@pytest.mark.parametrize("form, secret", [*((f, S) for f in FORMS), ("here: {}", KEY_BLOCK), ("here: {}", "gh" + "p_" + "Dummy0" * 6)])
def test_a_password_typed_in_the_chat_is_thrown_away(page, form, secret):
    body = page.say(SAVE + form.format(secret), SAVE_IT)
    note = "No escribas contraseñas en el chat. Tendrás una casilla para eso en el plan." if "contraseña" in form else IN_CHAT
    assert body["chat_note"] in (note, IN_CHAT) and body["reply"].startswith(body["chat_note"])
    page.assert_nowhere(secret)
    body = page.say(body["agree_text"])
    assert body["results"][0]["status"] == "failed"
    assert not any(secret in str(call) for call in page.cloud.calls)
    page.assert_nowhere(secret)


@pytest.mark.parametrize("secret", [S, "sunshine", 'pa"ss wörd/9', "correct horse battery"])
def test_a_password_from_the_box_reaches_only_the_command(page, secret):
    body = page.say("keep my database password safe", SAVE_IT)
    assert body["plan_steps"][0]["secrets"] == [{"field": "value", "label": "Password or secret"}]
    body = page.say("yes", secrets={"s1": {"value": secret}})
    assert body["results"][0]["status"] == "created", body["reply"]
    assert [c["stdin"] for c in page.cloud.calls if secret in str(c.get("stdin"))] == [secret]
    page.assert_nowhere(secret)
    assert secret_box.typed() is None


WORD = "I hid a word that could be a password. If it's a name, say: the name is ..."
WORD_ES = "Oculté una palabra que podría ser una contraseña. Si es un nombre, di: el nombre es ..."


@pytest.mark.parametrize("text", ["delete the secret demo-login", "store the Stripe API key safely and call the bucket demo-receipts", "let ana@example.com read the secret demo-login"])
def test_a_name_reaches_the_model_and_nobody_is_told_off(page, text):
    body = page.say(text, {"kind": "question", "questions": ["Which one?"]})
    assert body["chat_note"] == "" and body["messages"][-2]["text"] == text and text in page.prompts[-1]


@pytest.mark.parametrize("text, note, name", [
    ("I need a password for my bakery Rosebud", WORD, "the name is rosebud"),
    ("necesito una contraseña para mi panadería Rosebud", WORD_ES, "el nombre es rosebud"),
])
def test_a_word_hidden_to_be_safe_is_asked_for(page, text, note, name):
    body = page.say(text, {"kind": "question", "questions": ["Which shop?"]})
    assert body["chat_note"] == note and body["reply"].startswith(note)
    page.assert_nowhere("Rosebud")
    body = page.say(name, {"kind": "question", "questions": ["Anything else?"]})
    assert body["chat_note"] == "" and name in page.prompts[-1]


@pytest.mark.parametrize("form", ["set up a postgres database, the pword is {}", "make a postgres database, paswrod {}", "necesito una base postgres, la contra es {}", "a database please, the p.w. is {}"])
def test_a_misspelled_mention_keeps_the_password_out_of_everything(page, form):
    assert page.say(form.format("sunshine99"), {"kind": "question", "questions": ["What is it for?"]})["chat_note"]
    page.assert_nowhere("sunshine99")


def test_two_passwords_go_to_their_own_step(page):
    two = plan(step("secret_manager.create_secret", secret_id="demo-a"), step("secret_manager.create_secret", "s2", secret_id="demo-b"))
    page.say("two safes for passwords", two)
    page.say("yes", secrets={"s2": {"value": "Second-22"}, "s1": {"value": "First-11"}})
    saved = {c["args"][3]: c["stdin"] for c in page.cloud.calls if c["args"][1:3] == ["secrets", "create"]}
    assert saved == {"demo-a": "First-11", "demo-b": "Second-22"}
    page.assert_nowhere("First-11", "Second-22")


@pytest.mark.parametrize("sent", [None, {}, {"s1": {}}, {"s1": {"value": ""}}, {"s1": {"value": "   "}}, {"s9": {"value": S}}, {"s1": {"secret_id": S}}])
def test_without_a_value_the_step_does_not_run_and_says_so(page, sent):
    page.say("keep my password, and my photos", plan(step("secret_manager.create_secret", secret_id="demo-login"), {**BUCKET, "id": "s2"}))
    body = page.say("yes", secrets=sent)
    done = {r["resource"] or r["action"]: r["status"] for r in body["results"]}
    assert done["demo-photos"] == "created" and "failed" in done.values()
    assert "The password box was empty, so this was not run." in body["reply"]
    assert not any("secrets" in c for c in page.cloud.commands)
    page.assert_nowhere(S)


def test_the_box_is_only_for_fields_the_action_calls_secret(page):
    """A value for any other setting is dropped, whatever the page sends."""
    page.say("a place for photos", plan(BUCKET))
    body = page.say("yes", secrets={"s1": {"bucket": "demo-kitty99", "location": "kitty99"}})
    assert [r["resource"] for r in body["results"]] == ["demo-photos"]
    page.assert_nowhere("kitty99")


def test_a_value_with_no_yes_goes_nowhere(page):
    page.say("keep my password", SAVE_IT)
    page.say("what is a secret", {"kind": "answer", "reply": "It hides a value."}, secrets={"s1": {"value": S}})
    page.assert_nowhere(S)


def test_a_box_that_is_too_full_is_refused_without_repeating_it(page):
    page.say("keep my password", SAVE_IT)
    on_screen = {k: page.shown[k] for k in ("plan_id", "plan_hash")}
    answer = page.client.post("/api/chat", json={"message": "yes", **on_screen, "secrets": {"s1": {"value": "kitty" * 20000}}})
    assert answer.status_code == 422 and "kitty" not in answer.text


@pytest.mark.parametrize("wrote", ["{{secret_1}}", "Invented-999", "***"])
def test_what_the_model_puts_in_a_secret_field_is_dropped(page, wrote):
    body = page.say("keep my password", plan(step("secret_manager.create_secret", secret_id="demo-login", value=wrote)))
    assert wrote not in page.session() or wrote == "***"
    assert "value" not in body["diagram"]["plan"]["steps"][0]["params"]
    body = page.say("yes", secrets={})
    assert body["results"][0]["status"] == "failed"


def test_no_placeholder_is_turned_back_into_a_value(page):
    """The reviewer's case: the model writes {{secret_1}} in a name, a message or a label."""
    page.say("keep my password, and send a message", plan(
        step("secret_manager.create_secret", secret_id="demo-login"), step("pubsub.publish", "s2", topic="demo-t", message="hi {{secret_1}}")))
    page.say("yes", secrets={"s1": {"value": S}})
    page.assert_nowhere(S)


@pytest.mark.parametrize("settings", [
    {"values_yaml": "adminPassword: modelmade99"}, {"values_yaml": "adminPassword: '***'"},
    {"values_yaml": "a: 1", "repo_url": "https://bob:pw12345@charts.example/x"},
])
def test_a_secret_in_free_text_is_not_supported(page, settings):
    body = page.say("install grafana on gke with some admin login", plan(
        step("gke.helm_install", cluster="demo-c", release="demo-g", chart="grafana", **settings)))
    assert "I can't put a password or key in the settings of `demo-g`." in body["reply"]
    assert body["agree_text"] == ""
    page.assert_nowhere("modelmade99", "pw12345")


def test_the_model_is_never_told_about_secret_fields(page):
    page.say("keep my password in secret manager", SAVE_IT)
    menu = page.prompts[0]
    assert "{{secret" not in menu and '"root_password"' not in menu and "SecretStr" not in menu
    assert '"writeOnly"' not in menu


def test_a_question_for_a_password_is_not_passed_on(page):
    body = page.say("keep my password", {**SAVE_IT, "questions": ["What password should I store?"]})
    assert body["plan_steps"] and "What password" not in body["reply"]


def test_adk_web_has_no_box_so_it_points_to_the_page():
    chat = Chat()
    chat.say("keep my password, and my photos", plan(step("secret_manager.create_secret", secret_id="demo-login"), {**BUCKET, "id": "s2"}))
    reply = chat.say("yes")
    assert "Open the local page to type the password" in reply
    assert not any("secrets" in c for c in chat.changes) and any("demo-photos" in str(c) for c in chat.changes)


def test_it_is_said_in_spanish():
    chat = Chat()
    reply = chat.say("¿puedes guardar mi contraseña? es kitty99", SAVE_IT)
    assert "No escribas contraseñas en el chat. Tendrás una casilla para eso en el plan." in reply
    assert "Su contraseña se escribe en una casilla al decir que sí" in reply
    assert "Abre la página local para escribir la contraseña" in chat.say("sí")


def test_the_terminal_asks_without_showing_it(page, capsys):
    """Our own terminal chat: getpass after the yes, once for each box."""
    asked: list[str] = []
    page.say("keep my password", SAVE_IT)
    state = page.client.portal.call(page.backend.state)

    def read(prompt: str) -> str:
        asked.append(prompt)
        return S

    assert secret_box.ask_in_terminal("what is a secret", state, read) is None and asked == []
    typed = secret_box.ask_in_terminal("yes", state, read)
    assert typed == {"s1": {"value": S}} and "demo-login" in asked[0]
    with fake_runner() as page.cloud:
        _happy_cloud(page.cloud)
        page.replies.append(page.client.portal.call(page.backend.send, "yes", typed))
    assert any(S == c.get("stdin") for c in page.cloud.calls)
    page.assert_nowhere(S)
    assert S not in "".join(capsys.readouterr())


def test_our_terminal_chat_reads_it_with_getpass(monkeypatch, capsys):
    import asyncio

    import cloud_orchestrator.fake_llm as fake_llm
    from scripts import live_smoke

    monkeypatch.setenv("FAKE_LLM", "1")
    monkeypatch.setattr(fake_llm, "complete_json", lambda _prompt: json.dumps(SAVE_IT))
    monkeypatch.setattr(secret_box, "getpass", lambda _prompt: S)
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        asyncio.run(live_smoke._run_turns(["keep my password, it is sunshine99", "yes"]))
    assert [c["stdin"] for c in cloud.calls if c["args"][1:3] == ["secrets", "create"]] == [S]
    printed = "".join(capsys.readouterr())
    assert "keep my password, it is ***" in printed and S not in printed and "sunshine99" not in printed


def test_the_page_shows_the_message_without_the_secret(page):
    body = page.say(f"my password is {S}", SAVE_IT)
    assert body["messages"][0]["text"] == "my password is ***"


@pytest.mark.parametrize("text, words", [
    (f"my key is {GOOGLE}", "Keys go on the Connect step"),
    (f"usa " + "ya" + "29." + "a0Dummy-" * 4 + " por favor, ¿sí?", "Las claves van en el paso Connect"),
])
def test_a_google_key_gets_one_fixed_line(page, text, words):
    body = page.say(text)
    assert words in body["reply"] and "\n" not in body["reply"]
    assert page.prompts == []
    page.assert_nowhere(GOOGLE, "a0Dummy-")


def test_a_google_key_does_not_drop_the_waiting_plan():
    chat = Chat()
    chat.say("photos", plan(step("storage.create_bucket", bucket="demo-photos")))
    chat.say(f"my key is {GOOGLE}")
    chat.say("yes")
    assert chat.names_built() == ["demo-photos"]


def test_a_bare_password_after_the_plan(page):
    page.say("keep my database password safe", SAVE_IT)
    page.say("sunshine99", SAVE_IT)
    page.assert_nowhere("sunshine99")


def test_a_handler_that_fails_does_not_print_it(page):
    page.say(SAVE, SAVE_IT)
    with pytest.MonkeyPatch.context() as patch:
        action = all_actions()["secret_manager.create_secret"]

        def explode(params, _ctx):
            raise RuntimeError(f"no luck with {params.value.get_secret_value()}")

        patch.setattr(worker, "get", lambda name: replace(action, handler=explode) if name == action.name else None)
        page.say("yes", secrets={"s1": {"value": S}})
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


def test_these_are_all_the_boxes():
    """A new secret field is a new box. Its action must read the value from stdin or a request body."""
    from orchestrator_core.registry import all_actions, secret_fields

    assert {f"{name}.{field}" for name in all_actions() for field in secret_fields(name)} == {
        "secret_manager.create_secret.value", "secret_manager.add_version.value",
        "cloud_sql.create_instance.root_password", "cloud_sql.create_user.password",
    }


def test_the_worker_ignores_a_secret_written_in_a_plan():
    from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan

    raw = {"project": "demo-project", "region": "us-central1", "name_prefix": "demo", "create_resources": True,
           "steps": [step("secret_manager.create_secret", secret_id="demo-login", value=S)]}
    for typed in (None, {}, {"s1": {"value": "From-the-box-1"}}):
        with fake_runner() as cloud:
            _happy_cloud(cloud)
            execute_plan(raw, typed=typed)
        assert [c["stdin"] for c in cloud.calls if c.get("stdin")] == (["From-the-box-1"] if typed else [])
