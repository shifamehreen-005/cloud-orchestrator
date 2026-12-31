"""What counts as a secret, and what must stay readable. One module decides."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from orchestrator_core import secrecy

S = "DummyPass-123"
# Built from pieces, so secret scanners do not take them for real ones.
GOOGLE = ["AI" + "zaSy" + "Dummy0" * 5, "A" + "Q." + "Dummy_0" * 4, "ya" + "29." + "a0Dummy-" * 4]
OTHER = [
    "gh" + "p_" + "Dummy0" * 6,
    "xo" + "xb-" + "123456-Dummy0Dummy0",
    "AK" + "IA" + "DUMMY0DUMMY0DUMM",
    "-----BEGIN " + "PRIVATE KEY-----\nRHVtbXkw\nRHVtbXkx\n-----END " + "PRIVATE KEY-----",
]

SAID = [
    "password: {}", "password={}", "Password = {}", "my password is {}", "my password is: {}.", "passwd {}", "pwd={}",
    "the admin login is {}", "contraseña es {}", "la contraseña es {}, gracias", "mi contraseña: {}", "la clave es {}",
    "contraseña {}", "use postgres://bob:{}@db.example/x please", "charts at https://bob:{}@charts.example/x",
    "Authorization: Bearer {}", "send Bearer {} with it", "Authorization: Basic {}", "DB_PASS={}", "adminPassword={}",
    "apiKey: {}", "api_key={}", "api key {} please", "client_secret: {}", "private_key={}", "javascriptKey: {}",
    "credentials: {}", "token={}", "--password={}", "--root-password {}", 'the password is "{}"', "password `{}`",
    "https://x.example/a?token={}&b=1", '{{"password": "{}", "user": "sam"}}', "auth:\n  password: {}\n  user: sam\n",
    "auth:\n  adminPassword: |\n    {}\n  user: sam\n", "the password for the main database is {}", "{} is my password",
    "use {} as the password", "usa {} como contraseña", "set the password to {}", "secretKey: '{}'",
]


@pytest.mark.parametrize("form", SAID)
def test_every_way_of_saying_it_is_hidden(form):
    text = form.format(S)
    hidden = secrecy.hide_typed(text)
    assert S not in hidden and secrecy.HIDDEN in hidden
    assert S not in secrecy.clean(text) and secrecy.HIDDEN in secrecy.clean(text)
    assert secrecy.hide_typed(hidden) == hidden


@pytest.mark.parametrize("form", ["password: {}", "my password is {}", "password={}", "contraseña es {}", "the admin login is {}"])
@pytest.mark.parametrize("word", ["sunshine", "horse battery staple", "Tr0ub4dor&3", "p@ss,w0rd!", "123456"])
def test_ordinary_words_can_be_passwords_after_a_label(form, word):
    assert secrecy.hide_typed(form.format(word)) == form.format("***")


@pytest.mark.parametrize("key", OTHER)
def test_known_kinds_of_key_need_no_label(key):
    assert key not in secrecy.hide_typed(f"here you go {key} thanks")
    assert secrecy.clean(f"see {key}") == "see ***"


@pytest.mark.parametrize("key", GOOGLE)
def test_a_google_key_leaves_a_mark(key):
    hidden = secrecy.hide_typed(f"my key is {key}, password: {S}")
    assert secrecy.GOOGLE_KEY in hidden and key not in hidden and S not in hidden


ORDINARY = [
    "secret_id: demo-login",
    "a bucket called password-reset-photos",
    "I need a place for passwords",
    "Store the app password in Secret Manager. Plan only.",
    "store the database password safely, and give me a page",
    "I have not given you a password.",
    "my site is https://acme.com:8080/login and it needs a login page",
    "Create a VM in us-central1-a with e2-micro, project demo-project-12",
    "let sam@example.com read the bucket demo-photos-2",
    "the password is stored in the app and the token is expired",
    "necesito un lugar para guardar contraseñas",
    "ordering_key: orders-7 and max_tokens: 500",
    "palabra clave: gatos",
    "The secret [demo-key2] was not found",
    "reset my password by email on day 30",
]


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_text_is_not_cleaned(text):
    assert secrecy.clean(text) == text


@pytest.mark.parametrize(
    "name",
    ["password", "DB_PASSWD", "pwd", "DB_PASS", "secret", "authToken", "apiKey", "API_KEY", "x-api-key", "client_secret",
     "private_key", "javascriptKey", "credentials", "root_password", "secret_value", "contraseña", "apikey", "passwords"],
)
def test_names_that_hold_a_secret(name):
    nested = {"a": [{"b": {name: S}}], "text": json.dumps({name: S}), "yaml": f"x: 1\n{name}: {S}\n"}
    assert S not in json.dumps(secrecy.clean(nested))
    assert S in secrecy.collect(nested)


@pytest.mark.parametrize(
    "name", ["secret_id", "secret_name", "ordering_key", "max_tokens", "key", "passenger", "compass", "monkey", "description",
             "secret_manager.create_secret", "public_key", "threshold_value"],
)
def test_names_that_do_not(name):
    assert secrecy.clean({name: "demo-login"}) == {name: "demo-login"}


def test_empty_values_and_switches_stay():
    same = {"password": "", "token": None, "needs_password": True, "n": 5}
    assert secrecy.clean(same) == same


def test_command_lines_and_named_values():
    assert secrecy.clean(["--password", S, "--user", "sam"]) == ["--password", "***", "--user", "sam"]
    assert S not in str(secrecy.clean([{"name": "DB_PASS", "value": S}, {"key": "password", "stringValue": S}]))


def test_a_known_value_is_hidden_in_every_shape():
    odd = 'pa"ss wörd/9'
    text = " ".join([odd, json.dumps(odd), json.dumps({"x": odd}), __import__("urllib.parse").parse.quote(odd, safe="")])
    cleaned = secrecy.clean(text, (odd,))
    assert "ss w" not in cleaned and "ss%20" not in cleaned
    assert secrecy.clean("a demo is in demonstration", ("demo",)) == "a *** is in demonstration"


@pytest.mark.parametrize(
    "value",
    [f"auth:\n  password: {S}", "auth:\n  password: my long PASS phrase\n  b: 1", "# the password banana\na: 1\nb: 2",
     "password: [banana, apple]\nx: 1", '{"passwords": {"sam": "banana"}}', "remember the password banana", [f"password={S}"],
     {"a": {"clientSecret": "banana"}}, "a: 1\nb: [\npassword banana", "Q" + "a1" * 20],
)
def test_a_plan_never_shows_it(value):
    shown = json.dumps(secrecy.show(value))
    assert not any(word in shown for word in (S, "banana", "phrase", "Qa1"))


def test_a_plan_still_shows_ordinary_text():
    for value in ("Hello world", "replicas: 2\nimage: nginx", "gs://demo-photos/File1.txt", "password", ["a", "b"], 5):
        assert secrecy.show(value) == value


def test_reading_is_quick():
    for text in ("password " * 900, "a.b-c_d" * 1200, "password for a b c d e " * 350, "://" * 2700, "- x: y\n" * 1100, "eyJ" * 2700):
        started = time.time()
        secrecy.clean(text)
        assert time.time() - started < 2, text[:20]


def test_no_other_file_has_its_own_list():
    root = Path(__file__).resolve().parents[1]
    for path in [*root.glob("orchestrator_core/*.py"), *root.glob("cloud_orchestrator/**/*.py")]:
        if path.name == "secrecy.py" or ".venv" in path.parts or "test" in str(path.relative_to(root)):
            continue
        text = path.read_text(encoding="utf-8")
        assert "SECRET_KEYS" not in text and "passwd" not in text, path
