"""A password is noticed however it is spelled. A name stays, and nobody is told off for one."""

from __future__ import annotations

import time

import pytest

from orchestrator_core.secrecy import hide_typed, talks_of_a_password, why_hidden

SPELLINGS = [
    "the pword is {}", "paswrod {}", "the p.w. is {}", "my p.w is {}", "passw {}", "psswd {}", "pasvord {}", "pas: {}", "la contra es {}", "mi contra {}",
    "mi contra: {}", "contra: {}", "passwrod is {}", "pssword {}", "passwor {}", "pasword {}", "passowrd {}", "apssword {}", "psasword {}", "passwords {}",
    "pass wrd {}", "contaseña {}", "contrsaeña {}", "la cotraseña es {}", "mi contrseña es {}", "la contrasna es {}", "contrasenya {}", "passwort: {}",
    "clabe {}", "la calve es {}", "the pass is {}", "with pass {}", "pass {}", "the pin is {}", "pword={}", "set up a postgres database, the pword is {}",
    "necesito una base postgres, la contra es {}", "make a postgres database, paswrod {}", "paswd {}", "pasahrase {}", "passcdoe {}", "la clvae es {}",
]
NOT_ONE = [
    "in the past Kitty paid", "scan the passport of Kitty", "a list of each passenger Kitty has", "more contrast for Kitty", "estoy en contra de Kitty",
    "todo está en mi contra, dice Kitty", "lucha contra Kitty", "pass the message to Kitty", "pass it on to Kitty", "pass Kitty's photos along", "I want to pass Kitty a note",
    "un contraste para Kitty", "un contrato con Kitty", "la clase de Kitty", "the postcode of Kitty", "a crossword for Kitty", "paraphrase what Kitty said",
    "el pasaporte de Kitty", "the passage Kitty read", "a passing note from Kitty", "a boarding pass for Kitty", "la palabra clave es Kitty", "a compass for Kitty",
]


@pytest.mark.parametrize("value", ["sunshine99", "kitty"])
@pytest.mark.parametrize("form", SPELLINGS)
def test_a_misspelled_or_shortened_word_for_password_is_noticed(form, value):
    hidden = hide_typed(form.format(value))
    assert value not in hidden and hide_typed(hidden) == hidden


@pytest.mark.parametrize("text", NOT_ONE)
def test_ordinary_words_that_look_like_it_are_not(text):
    assert not talks_of_a_password(text)
    assert hide_typed(text) == text


# The reviewer's 20 ordinary messages, and the wordings of the brief.
ORDINARY = [
    "Let the marketing team see the Q3 sales photos in demo-shop-photos", "I want a login page for my bakery Sweet Crumbs in Lisbon",
    "store the Stripe API key safely and call the bucket demo-receipts", "create a Postgres database for my Django app with a user named django_app and a password",
    "make a VM called demo-web with 2 CPUs, login by SSH", "I forgot the admin password for my WordPress site, can you help",
    "put the OpenAI key in Secret Manager as demo-openai", "students log in with their @uni.edu email", "what's the difference between a token and a key?",
    "add a pub/sub topic for new sign-ups", "let ana@example.com read the secret demo-login", "rotate the password every 90 days",
    "make the primary key user_id in the BigQuery table orders", "Set up Cloud SQL MySQL 8 for a Laravel login system, budget 20 dollars",
    "quiero guardar la clave de Stripe en un secreto", "crea una base Postgres con un usuario llamado tienda y contraseña",
    "necesito un login para mi panadería", "borra el secreto demo-login", "la palabra clave es rapidez, quiero algo barato", "keep a log on every order from Shopify",
    "delete the secret demo-login", "delete the secret rosebud", "delete the key prod2key", "create a secret rosebud", "create a user sam99 with a password", "use the login rosebud",
    "open the secret demo-login", "a secret called rosebud", "a bucket named Rosebud and a password", "the name is rosebud", "the name is prod2key", "el nombre es rosebud",
    "borra el secreto rosebud", "crea el usuario tienda99 con contraseña", "se llama rosebud y tiene contraseña",
]


@pytest.mark.parametrize("text", ORDINARY)
def test_names_stay_readable_and_nobody_is_told_off(text):
    assert hide_typed(text) == text and why_hidden(hide_typed(text)) == ""


@pytest.mark.parametrize("text", [
    "delete the secret demo-login, my password is {}", "create a user sam, password {}", "create a user sam with password {}", "my password is called {}",
    "the name of my password is {}", "call my password {}", "a user named sam and the password {}", "log in as sam with {}", "use {} as the login",
    "use the api key {}", "the login is {}", "creds are admin and {}", "root/{} are the credentials", "the secret is {}", "store this secret: {}", "the token's {}",
    "create a secret demo-key and put {} in it", "the user called sam uses {} to log in", "create a secret called demo-key with the value {}",
])
def test_a_password_next_to_a_name_is_still_hidden(text):
    for value in ("sunshine99", "rosebud", "Tomato-77x"):
        assert value not in hide_typed(text.format(value)), text


@pytest.mark.parametrize("text", [
    "photos is my password", "make photos the password", "password: my photos 22", "password — photos", "password “photos”", "fotos es mi contraseña",
    "store photos99 in secret manager", "store rosebud in secret manager", "guarda rosebud en secret manager",
])
def test_a_password_made_of_ordinary_words_is_hidden(text):
    hidden = hide_typed(text)
    assert "***" in hidden and "photos" not in hidden and "fotos" not in hidden and "rosebud" not in hidden


@pytest.mark.parametrize("text", ["what is the password?", "here is my password", "this is the password", "make it the password", "password: not shown here"])
def test_sentences_about_a_password_stay(text):
    assert hide_typed(text) == text


GIVEN = [
    "my password is {}", "password: {}", "the password needs to be {}", "I'll use {} for the password", "make {} the password", "{} should be the password",
    "mi contraseña es {}", "ponle {} de contraseña", "quiero que {} sea la contraseña", "log in with sam and {}", "api key {}", "the pword is {}", "pass={}",
]


@pytest.mark.parametrize("text", GIVEN)
def test_a_word_given_as_a_password_is_called_one(text):
    for value in ("sunshine99", "rosebud"):
        assert why_hidden(hide_typed(text.format(value))) == "given"


def test_a_key_with_no_words_around_it_is_called_one():
    assert why_hidden(hide_typed("here you go gh" + "p_" + "Dummy0" * 6)) == "given"


@pytest.mark.parametrize("text", [
    "I need a password for my bakery Rosebud Buns", "store the database password for Rosebud", "una contraseña para mi panadería Rosebud",
])
def test_a_word_hidden_for_safety_is_only_asked_about(text):
    hidden = hide_typed(text)
    assert "Rosebud" not in hidden and why_hidden(hidden) == "word"


def test_the_answer_we_ask_for_works_when_a_password_was_asked_for():
    asked = {"needs_clarification": True, "clarification_questions": ["What password should I store?"]}
    assert hide_typed("the name is rosebud", asked) == "the name is rosebud"
    assert why_hidden(hide_typed("rosebud", asked), asked) == "given"


def test_a_bare_word_while_a_box_waits_is_only_asked_about():
    state = {"waiting_plan": {"id": "x"}, "planned_plan": {"steps": [{"id": "s1", "action": "secret_manager.create_secret", "params": {}}]}}
    assert why_hidden(hide_typed("rosebud", state), state) == "word"


def test_long_messages_are_quick():
    words = " ".join(f"contra{n}sen pas{n}word" for n in range(400))
    for text in (words, "delete the secret " * 440, "the name is " * 660, "call the login " * 500):
        started = time.time()
        why_hidden(hide_typed(text))
        assert time.time() - started < 2
