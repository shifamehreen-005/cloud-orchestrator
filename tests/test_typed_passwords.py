"""A password typed in the chat is thrown away before anything reads the message."""

from __future__ import annotations

import time

import pytest

from orchestrator_core import secrecy
from orchestrator_core.secrecy import hide_typed

# The reviewer's 48 ways of saying it.
PHRASES = [
    "I want the password to be {}", "I'd like the password to be {}", "make it {} for the password", "make the password {}",
    "the password needs to be {}", "let the password be {}", "password shall be {}", "please have {} as password",
    "password for admin user {}", "my password for this is going to be {}", "the password can be {}", "I'll use {} for the password",
    "{} should be the password", "{} is my password", "my old password was {}", "use this password {}",
    "use the password {} for it", "here is the password {}", "here's my password: {}", "password would be {}",
    "log in with sam and {}", "sign in: sam@example.com {}", "username sam password {}", "sam@example.com:{}", "pw={}", "pass={}",
    "my wifi password's {}", "the password, {}, is for the db", "password ({})", "password -> {}",
    "quiero que {} sea la contraseña", "la contraseña va a ser {}", "la contraseña debe ser {}", "que la contraseña sea {}",
    "mi contraseña {}", "la contraseña para entrar es {}", "ponle {} de contraseña", "ponle la contraseña {}", "contraseña = {}",
    "la clave va a ser {}", "la clave de la base es {}", "mi clave {}", "usuario sam clave {}", "clave: {}", "el pin es {}",
    "usa la clave {}", "mi contraseña nueva es {}", "con contraseña {}",
]


@pytest.mark.parametrize("value", ["sunshine99", "Tomato-77x", "sunshine"])
@pytest.mark.parametrize("phrase", PHRASES)
def test_the_reviewers_phrasings(phrase, value):
    hidden = hide_typed(phrase.format(value))
    assert value not in hidden and "***" in hidden
    assert hide_typed(hidden) == hidden


@pytest.mark.parametrize("text, secret", [
    ("the password I picked is P@ss, word1!", "word1"), ("mysql -u root -pX9kitty", "X9kitty"),
    ("my pasword is kitty", "kitty"), ("the PASS\u200bWORD: kitty", "kitty"), ("my ｐａｓｓｗｏｒｄ is kitty", "kitty"),
    ("passphrase kitty dragon river", "dragon"), ("the PIN is 4821", "4821"), ("api key kitty", "kitty"),
    ("p@ssword kitty", "kitty"), ("P4$$w0rd: kitty", "kitty"), ("psswrd kitty", "kitty"), ("p a s s w o r d kitty", "kitty"),
    ("log into it with kitty", "kitty"), ("access code kitty", "kitty"), ("el código de acceso es kitty", "kitty"),
    ("password:photos", "photos"), ("my password is called kitty99", "kitty99"), ("DB_PASS = kitty", "kitty"),
    ("contrasena kitty", "kitty"), ("inicia sesión con sam y kitty99", "kitty99"), ("signing in as sam / kitty99", "kitty99"),
])
def test_other_spellings(text, secret):
    assert secret not in hide_typed(text)


ORDINARY = [
    "I run a dorm lost-and-found. Please set up the Google Cloud backend so students can upload photos of found items, keep a "
    "record of each item, notify whoever is listening for new finds, give the app its own account, store the database password "
    "safely, and give me a page to see if it is working.",
    "I need a login page and a list of sign-ups",
    "I need a place for passwords",
    "store the database password safely, and give me a page",
    "Store the app password in Secret Manager. Plan only.",
    "I have not given you a password.",
    "a bucket called password-reset-photos",
    "let people log in with an email and a password",
    "send me an email when someone forgets their password",
    "make a secret called demo-login for my API key",
    "necesito un lugar para guardar contraseñas",
    "quiero una página de login y una lista de usuarios",
    "a small MySQL database with a user named shop and a password, in us-central1",
    "let sam@example.com read the secret with the database password",
    "reset my password by email after 30 days",
    "what is an API key?",
    "delete the login page and keep the photos",
    "the app needs a token to call another service",
    "add a Cloud SQL server with a strong password",
    "Create a VM in us-central1-a with e2-micro, project demo-project-12",
    "guarda la contraseña de la base de datos en un secreto llamado demo-clave",
]


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_messages_stay_readable(text):
    assert hide_typed(text) == text


def test_names_the_chat_already_knows_stay(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project-12")
    state = {
        "current_plan": {"steps": [{"id": "s1", "action": "storage.create_bucket", "params": {"bucket": "demo-kitty"}}]},
        "created_resources": [{"action": "secret_manager.create_secret", "resource": "demo-vault"}],
    }
    text = "put the password for demo-kitty in demo-vault, project demo-project-12"
    assert hide_typed(text, state) == text
    assert "demo-kitty" not in hide_typed(text)


def test_after_a_plan_with_a_box_a_bare_password_is_hidden():
    state = {
        "waiting_plan": {"id": "x"},
        "planned_plan": {"steps": [{"id": "s1", "action": "secret_manager.create_secret", "params": {"secret_id": "demo-key"}}]},
    }
    assert hide_typed("kitty", state) == "***"
    assert "Tomato-77x" not in hide_typed("use Tomato-77x", state)
    for text in ("yes", "yes, I accept the cost", "put it in Europe instead", "yes, I approve s1"):
        assert hide_typed(text, state) == text


def test_the_answer_to_a_question_about_it():
    state = {"needs_clarification": True, "clarification_questions": ["What password should I store?"]}
    for answer in ("sunshine99", "sunshine", "it's sunshine", "correct horse battery staple"):
        assert not set(answer.split()) & set(hide_typed(answer, state).split()) - {"it's", "correct"}
    for answer in ("yes", "no", "make one up", "what is a bucket"):
        assert hide_typed(answer, state) == answer


def test_a_google_key_leaves_its_mark():
    key = "AI" + "zaSy" + "Dummy0" * 5
    assert hide_typed(f"use {key}") == f"use {secrecy.GOOGLE_KEY}"


def test_it_is_quick():
    for text in ("password " * 880, "password " + "x" * 7900, "password " + "ab1 " * 1900, "password " + "paswurd " * 900):
        started = time.time()
        hide_typed(text)
        assert time.time() - started < 2


GOOGLE = "AI" + "zaSy" + "Dummy0" * 5
AWS = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"  # The example from Amazon's own docs.


@pytest.mark.parametrize("text", [
    "use " + GOOGLE[:12] + " " + GOOGLE[12:], "use " + GOOGLE[:12] + "\n" + GOOGLE[12:], "use " + GOOGLE[:12] + "\u200b" + GOOGLE[12:],
    "mykey" + GOOGLE, "x" + GOOGLE + " thanks", " ".join(GOOGLE),
])
def test_a_google_key_that_was_broken_up_or_stuck_to_a_word(text):
    assert secrecy.holds_key(text)
    hidden = hide_typed(text)
    assert GOOGLE[12:] not in hidden and "ummy0D" not in "".join(hidden.split())


def test_an_amazon_secret_key_without_a_label():
    assert secrecy.holds_key(f"here {AWS}") and AWS not in hide_typed(f"here {AWS}") and AWS not in secrecy.clean(f"here {AWS}")


@pytest.mark.parametrize("text", [
    "commit 5958c19cf1cd2f540549f59b20293a1b2c3d4e5f6071", "gs://demo-project-files/2026/photos/Summer/IMG_0001_large_copy_final",
    "a long name for my app with Many Words In Capitals And The Number 7 in it", "https://example.com/Some/Path/With/Many/Parts/And/Numbers/123456",
])
def test_ordinary_long_text_is_not_a_key(text):
    assert not secrecy.holds_key(text) and hide_typed(text) == text
