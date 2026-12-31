"""A paid server is never made for a password that will fail."""

import pytest
from fastapi.testclient import TestClient

from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan
from orchestrator_core import secret_box
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
from test_web_ui import scripted_server, yes_to

GOOD = "DummyPass-123"
SERVER = {"id": "s1", "action": "cloud_sql.create_instance", "params": {"instance": "demo-sql"}, "depends_on": []}
USER = {"id": "s2", "action": "cloud_sql.create_user", "params": {"instance": "demo-sql", "username": "demo_app"}, "depends_on": ["s1"]}
SAFE = {"id": "s3", "action": "secret_manager.create_secret", "params": {"secret_id": "demo-key"}, "depends_on": []}
PLAN = {"project": "demo-project", "region": "us-central1", "create_resources": True}


@pytest.mark.parametrize("value, fits", [(GOOD, True), ("12345678", True), ("1234567", False), ("\U0001F600" * 4, False), ("DummyPass\t123", False), ("DummyPass\n123", False)])
def test_the_rule(value, fits):
    assert (secret_box.problem("cloud_sql.create_user", value) == "") is fits
    assert value not in secret_box.problem("cloud_sql.create_user", value)
    assert secret_box.problem("secret_manager.create_secret", value) == ""  # A saved secret can be anything.


@pytest.mark.parametrize("typed", [
    {"s1": {"root_password": GOOD}, "s2": {"password": "short"}},
    {"s1": {"root_password": "short"}, "s2": {"password": GOOD}},
])
def test_one_bad_password_stops_the_whole_plan_before_anything_runs(typed):
    with fake_runner() as cloud:
        summary = execute_plan({**PLAN, "steps": [SERVER, USER, SAFE]}, approved=["s1", "s2", "s3"], typed=typed)
    assert cloud.commands == [] and not summary["executed"]
    assert "at least 8 characters" in summary["error"] and "short" not in str(summary)


def test_the_page_says_the_shortest_length_and_the_server_checks_it_again(monkeypatch):
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        with TestClient(scripted_server(monkeypatch, [{"kind": "plan", "steps": [SERVER]}])) as page:
            shown = page.post("/api/chat", json={"message": "a database server"}).json()
            assert shown["plan_steps"][0]["secrets"][0]["min_length"] == 8
            before = len(cloud.commands)
            answer = page.post("/api/chat", json={**yes_to(shown), "secrets": {"s1": {"root_password": "tiny-7!"}}})
            assert answer.status_code == 400 and answer.json()["error"]["code"] == "bad_password"
            assert "at least 8 characters" in answer.json()["error"]["message"] and "tiny" not in answer.text
            assert len(cloud.commands) == before
            assert page.get("/api/snapshot").json()["plan_id"] == shown["plan_id"]  # The plan still waits.


def test_the_terminal_asks_again(monkeypatch, capsys):
    from orchestrator_core.plan import Plan
    from cloud_orchestrator.agents import consent

    monkeypatch.setattr(consent, "waiting_plan", lambda _state: Plan(**PLAN, steps=[SERVER]))
    monkeypatch.setattr(consent, "reads_as_yes", lambda *_a: True)
    answers = ["short", GOOD]
    assert secret_box.ask_in_terminal("yes", {}, lambda _label: answers.pop(0)) == {"s1": {"root_password": GOOD}}
    said = capsys.readouterr()
    assert "at least 8 characters" in said.out + said.err and "short" not in said.out + said.err
    always = secret_box.ask_in_terminal("yes", {}, lambda _label: "short")  # Gives up, and the worker stops it.
    assert always == {"s1": {"root_password": "short"}}
