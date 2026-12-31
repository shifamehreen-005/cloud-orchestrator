"""What counts as a secret, and what must stay readable. One module decides."""

from __future__ import annotations

import json
import re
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
def test_every_way_of_saying_it_is_hidden_and_given_back(form):
    text = form.format(S)
    masked = secrecy.take("t-said", text)
    assert S not in masked and "{{secret_" in masked
    assert secrecy.fill("t-said", masked) == text
    assert S not in secrecy.clean(text) and secrecy.HIDDEN in secrecy.clean(text)
    assert secrecy.take("t-said", masked) == masked
    assert secrecy.clean(masked) == masked


@pytest.mark.parametrize("form", ["password: {}", "my password is {}", "password={}", "contraseña es {}", "the admin login is {}"])
@pytest.mark.parametrize("word", ["sunshine", "correct horse battery staple", "Tr0ub4dor&3", "p@ss,w0rd!", "123456"])
def test_ordinary_words_can_be_passwords_after_a_label(form, word):
    masked = secrecy.take("t-word", form.format(word))
    assert masked == form.format(re.search(r"\{\{.*\}\}", masked).group(0))


@pytest.mark.parametrize("key", OTHER)
def test_known_kinds_of_key_need_no_label(key):
    assert key not in secrecy.take("t-key", f"here you go {key} thanks")
    assert secrecy.clean(f"see {key}") == "see ***"


@pytest.mark.parametrize("key", GOOGLE)
def test_a_google_key_is_never_kept(key):
    masked = secrecy.take("t-google", f"my key is {key}, password: {S}")
    assert secrecy.GOOGLE_KEY in masked and key not in masked and S not in masked
    assert secrecy.kept("t-google") == ()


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
def test_ordinary_messages_do_not_change(text):
    assert secrecy.take("t-ordinary", text) == text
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


def test_the_answer_to_the_question_about_a_password():
    state = {"needs_clarification": True, "clarification_questions": ["What password should I store?"]}
    asked = secrecy.asked_for(state)
    for answer in (S, "sunshine", "it's sunshine", "correct horse battery staple"):
        assert secrecy.take("t-asked", answer, asked=asked).split()[-1].startswith("{{secret_")
    for answer in ("yes", "no", "make one up", "I don't have one", "what is a bucket"):
        assert secrecy.take("t-asked", answer, asked=asked) == answer
    state["clarification_questions"].append("Which project?")
    text = secrecy.take("t-asked", f"demo-project-12 and {S}", asked=secrecy.asked_for(state))
    assert text.startswith("demo-project-12 and {{secret_")
    assert not secrecy.asked_for({"needs_clarification": True, "clarification_questions": ["What should the secret be called?"]})


def test_values_are_wiped_and_numbers_are_not_used_again():
    first = secrecy.take("t-wipe", f"password: {S}")
    assert secrecy.take("t-wipe", f"password={S}") == "password={{secret_1}}"
    assert secrecy.gone("t-other", first) == ["secret_1"]
    secrecy.forget("t-wipe")
    with pytest.raises(secrecy.Gone):
        secrecy.fill("t-wipe", first)
    assert secrecy.take("t-wipe", "password: Another-9") == "password: {{secret_2}}"
    assert secrecy.take("t-wipe-2", "password: Another-9", seen="password: {{secret_7}}") == "password: {{secret_8}}"


def test_idle_values_are_wiped(monkeypatch):
    text = secrecy.take("t-idle", f"password: {S}")
    later = time.monotonic() + secrecy._IDLE_SECONDS + 1
    monkeypatch.setattr(secrecy.time, "monotonic", lambda: later)
    assert secrecy.gone("t-idle", text) == ["secret_1"]


def test_a_filled_yaml_value_stays_one_value():
    import yaml

    masked = secrecy.take("t-yaml", 'password "a: b #1"')
    name = re.search(r"\{\{.*\}\}", masked).group(0)
    filled = secrecy.fill("t-yaml", {"values_yaml": f"auth:\n  password: {name}\n  user: sam"})
    assert yaml.safe_load(filled["values_yaml"]) == {"auth": {"password": "a: b #1", "user": "sam"}}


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
        if path.name == "secrecy.py" or "test" in str(path.relative_to(root)):
            continue
        text = path.read_text(encoding="utf-8")
        assert "SECRET_KEYS" not in text and "passwd" not in text, path
