"""The second nets around a password: each one is tested alone, so none can go quiet."""

from __future__ import annotations

import base64
import html
import json
from urllib.parse import quote, quote_plus

import pytest
from fastapi.testclient import TestClient

from orchestrator_core import plan_facts, secret_box, secrecy
from orchestrator_core.plan import PlanStep
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
from test_web_ui import scripted_server, yes_to

HARD = "Zq9'kit\"ty &7/7\\ü"
SAFE = {"id": "s1", "action": "secret_manager.create_secret", "params": {"secret_id": "demo-login"}, "depends_on": []}


def _b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


FORMS = {
    "plain": str, "python": repr, "python inside python": lambda v: repr(repr(v)), "bytes": lambda v: repr(v.encode()), "json": json.dumps,
    "json in json": lambda v: json.dumps(json.dumps(v)), "json with letters": lambda v: json.dumps(v, ensure_ascii=False), "url": lambda v: quote(v, safe=""),
    "url path": quote, "url form": quote_plus, "url small": lambda v: quote(v, safe="").replace("%2F", "%2f").replace("%5C", "%5c").replace("%C3%BC", "%c3%bc"),
    "html": html.escape, "shell": lambda v: v.replace("'", "'\"'\"'"), "shell backslash": lambda v: v.replace("'", "'\\''"),
    "base64": _b64, "base64 without its end": lambda v: _b64(v).rstrip("="), "base64 for urls": lambda v: base64.urlsafe_b64encode(v.encode()).decode(),
    "base64 of a login": lambda v: _b64("sam:" + v), "base64 of a login 2": lambda v: _b64("root:" + v + "\n"), "base64 of a login 3": lambda v: _b64("admin1:" + v),
    "hex": lambda v: v.encode().hex(), "upper": str.upper, "lower": str.lower,
}


@pytest.mark.parametrize("value", [HARD, "DummyPass-123", "correct horse battery"])
@pytest.mark.parametrize("form", FORMS)
def test_a_changed_form_of_the_password_is_hidden(form, value):
    changed = FORMS[form](value)
    said = secrecy.clean(f"ERROR: bad value [{changed}] was refused", [value])
    assert "***" in said and "was refused" in said
    for i in range(len(changed) - 7):
        assert changed[i:i + 8] not in said, said


def test_ordinary_words_around_a_short_password_stay():
    assert secrecy.clean("the cat created a category", ["cat"]) == "the *** created a category"


@pytest.mark.parametrize("form", ["python", "json", "url", "base64", "upper"])
def test_an_error_that_repeats_it_is_clean_in_the_whole_answer(monkeypatch, form):
    changed = FORMS[form](HARD)
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        cloud.on("gcloud", "secrets", "create", returncode=1, stderr=f"ERROR: bad value {changed} here")
        with TestClient(scripted_server(monkeypatch, [{"kind": "plan", "steps": [SAFE]}])) as page:
            shown = page.post("/api/chat", json={"message": "keep my password"}).json()
            answer = page.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"value": HARD}}})
            assert answer.json()["results"][0]["status"] == "failed"
            for text in (answer.text, page.get("/api/snapshot").text):
                assert changed not in text and json.dumps(changed)[1:-1] not in text and "kit" not in text.lower()


def test_the_values_are_wiped_after_the_turn():
    values = {"s1": {"value": "DummyPass-123"}}
    with secret_box.holding(values):
        assert secret_box.known() == ("DummyPass-123",)
    assert values == {} and secret_box.typed() is None


def test_the_server_cleans_the_reply_by_itself(monkeypatch):
    """Even when an agent repeats the password."""
    from orchestrator_core.server import AdkChatBackend

    async def leaky(self, text, secrets=None):
        return "I used DummyPass-123 for it."

    with fake_runner() as cloud:
        _happy_cloud(cloud)
        with TestClient(scripted_server(monkeypatch, [{"kind": "plan", "steps": [SAFE]}])) as page:
            shown = page.post("/api/chat", json={"message": "keep my password"}).json()
            monkeypatch.setattr(AdkChatBackend, "send", leaky)
            answer = page.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"value": "DummyPass-123"}}})
            assert answer.json()["reply"] == "I used *** for it." and "DummyPass-123" not in answer.text
            assert "DummyPass-123" not in page.get("/api/snapshot").text


def test_only_an_account_this_plan_makes_needs_no_name():
    member = "serviceAccount:demo-app@demo-project.iam.gserviceaccount.com"
    grant = PlanStep(id="s2", action="iam.grant_resource_role", params={"member": member, "role": "roles/viewer", "resource_type": "bucket", "resource": "demo-a"})
    for action, named in (("iam.create_sa", False), ("iam.delete_sa", True)):
        maker = PlanStep(id="s1", action=action, params={"account_id": "demo-app"})
        assert ("s2" in plan_facts.people_to_name([maker, grant], "demo-project")) is named


@pytest.mark.parametrize("value", ["created", "Demo-Login", "failed", "demo-login "])
def test_a_password_that_is_the_pieces_name_or_a_status_is_refused_before_the_yes_counts(monkeypatch, value):
    """Hiding it would hide the name or the status too, and so point at it."""
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        with TestClient(scripted_server(monkeypatch, [{"kind": "plan", "steps": [SAFE]}])) as page:
            shown = page.post("/api/chat", json={"message": "keep my password"}).json()
            before = len(cloud.commands)
            answer = page.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"value": value}}})
            assert answer.status_code == 400 and "too easy to guess" in answer.json()["error"]["message"]
            assert value not in answer.text and len(cloud.commands) == before
