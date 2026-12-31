"""A failed piece says in plain words what went wrong and what to do. Google's own words are only in the details."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from orchestrator_core import busy, google_code, ledger
from orchestrator_core.messages import results_card
from orchestrator_core.notes import note
from orchestrator_core.plain_errors import DONT_KNOW, explain
from orchestrator_core.plan import PlanStep
from orchestrator_core.registry import RunContext
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.runner import RunResult
from orchestrator_core.server import resource_cards
from orchestrator_core.testing import fake_runner
from test_web_ui import TWO_PIECES, _happy_cloud, scripted_server, yes_to

ERROR = "ERROR: (gcloud.storage.buckets.create) "


@pytest.mark.parametrize("said, words, then", [
    (ERROR + "PERMISSION_DENIED: you may not make topics", "not allowed", "Ask the project owner for access"),
    (ERROR + "HTTPError 409: The requested bucket name is not available.", "already taken", "another name"),
    (ERROR + "NOT_FOUND: no such thing", "can't find", "Check the names"),
    (ERROR + "INVALID_ARGUMENT: bad size", "did not accept", "change"),
    ("ERROR: (gcloud.x) You do not currently have an active account selected.", "not signed in", "gcloud auth login"),
    (ERROR + "RESOURCE_EXHAUSTED: slow down", busy.busy_line(), ""),
    (ERROR + "PERMISSION_DENIED: This API method requires billing to be enabled.", "billing", "upgrade to a paid account"),
    (ERROR + "PERMISSION_DENIED: Cloud Pub/Sub API has not been used in project 12 before or it is disabled.", "still off", "try again"),
    (ERROR + "Quota 'CPUS' exceeded. Limit: 8.0 in region us-central1.", "limits how much you can use", "smaller"),
    ("failed to enable APIs: " + ERROR + "PERMISSION_DENIED: no", "not allowed", "Ask the project owner"),
])
def test_a_known_reason_is_said_plainly(said, words, then):
    plain, details = explain(said, "demo-project")
    assert words in plain and then in plain
    assert "ERROR" not in plain and "gcloud." not in plain and "_" not in plain
    assert details == said


@pytest.mark.parametrize("said", [ERROR + "Something odd (x9).", "RuntimeError: list index out of range", "Traceback (most recent call last):", ""])
def test_an_unknown_error_says_that_we_do_not_know(said):
    plain, details = explain(said, "demo-project")
    assert plain.startswith(DONT_KNOW) and "try again" in plain
    assert details == said


@pytest.mark.parametrize("ours", [
    "Already there, but different: its location is eu, the plan says us-central1. Nothing was changed. Use another name, or ask for it as it is now.",
    "This bucket is not in your project, or I can't see it. Nothing was changed.",
    google_code.NOT_STARTED["expired_token"],
])
def test_our_own_words_stay(ours):
    assert explain(ours, "demo-project") == (ours, "")


def test_our_sentence_in_front_of_an_error_stays():
    plain, details = explain("The server was made, but its password was not set. Remove it and try again. (RuntimeError: refused)", "p")
    assert plain == "The server was made, but its password was not set. Remove it and try again."
    assert "refused" in details


def test_our_own_refusal_is_not_called_googles():
    plain, details = explain("ERROR: PERMISSION_DENIED: Only the project you picked can be used, so nothing was run.", "p")
    assert (plain, details) == ("Only the project you picked can be used, so nothing was run.", "")


def test_a_visitor_whose_code_ran_out_is_not_sent_to_a_terminal(monkeypatch):
    monkeypatch.setattr(google_code, "visitors_own", lambda: True)
    monkeypatch.setattr("orchestrator_core.plain_errors.is_public", lambda: True)
    plain, _ = explain(ERROR + "UNAUTHENTICATED: no", "p")
    assert plain == google_code.WORDS["expired_token"]


def test_the_card_has_plain_words_and_details_without_secrets():
    raw = ERROR + "PERMISSION_DENIED: no access with password=DummyPass-123"
    state = {"worker_results": [{"action": "storage.create_bucket", "resource": "demo-a", "status": "failed", "message": raw}],
             "planned_plan": {"steps": [{"id": "s1", "action": "x", "params": {"password": "DummyPass-123"}}]}}
    [card] = resource_cards(state, [])
    assert "not allowed" in card["note"] and "ERROR" not in card["note"]
    assert "PERMISSION_DENIED" in card["details"] and "DummyPass-123" not in str(card)
    [fine] = resource_cards({"worker_results": [{"action": "storage.create_bucket", "resource": "a", "status": "created", "message": "x"}]}, [])
    assert fine["details"] == ""


RAW = ERROR + "PERMISSION_DENIED: no access with password=DummyPass-123 | see logs"


def test_the_chat_table_has_plain_words_only():
    card = results_card([{"action": "storage.create_bucket", "resource": "demo-a", "status": "failed", "message": RAW}],
                        plan={"project": "demo-project"}, success=False)
    assert "not allowed to do this" in card
    assert not any(word in card for word in ("PERMISSION_DENIED", "gcloud.storage", "DummyPass-123", "see logs"))


def test_a_skipped_step_is_said_in_words():
    assert note({"action": "x", "status": "failed", "message": "blocked by dependency 's1' (failed)"}) == "Something it needs was not built."


def _failed_build(monkeypatch, *answers):
    """The chat after a yes: the snapshot, and the same after a reload."""
    with fake_runner() as cloud:
        _happy_cloud(cloud)
        for words, error in answers:
            cloud.on(*words, returncode=1, stderr=error)
        with TestClient(scripted_server(monkeypatch, [TWO_PIECES])) as client:
            shown = client.post("/api/chat", json={"message": "a place for photos and a mailbox"}).json()
            now = client.post("/api/chat", json=yes_to(shown)).json()
            return now, client.get("/api/snapshot").json()


def test_the_chat_after_a_failed_build_is_plain_also_after_a_reload(monkeypatch):
    now, later = _failed_build(monkeypatch, (("gcloud", "pubsub", "topics", "create"), RAW))
    told = [now["reply"], *(str(m) for m in now["messages"]), *(str(m) for m in later["messages"])]
    assert "not allowed to do this" in now["reply"] and "not allowed to do this" in str(later["messages"])
    for text in told:
        assert "PERMISSION_DENIED" not in text and "gcloud.storage" not in text and "blocked by" not in text
    failed = {r["action"]: r for r in later["results"]}["pubsub.create_topic"]
    assert "PERMISSION_DENIED" in failed["details"] and "DummyPass-123" not in str(later)
    assert failed["nothing_made"] is True


@pytest.mark.parametrize("error, sure", [
    (ERROR + "PERMISSION_DENIED: no", True),
    (ERROR + "INVALID_ARGUMENT: bad name", True),
    (ERROR + "INTERNAL: something broke", False),
    ("Create request issued for: [demo-found]\n" + ERROR + "PERMISSION_DENIED: no", False),
])
def test_only_a_clear_no_means_that_nothing_was_made(monkeypatch, error, sure):
    now, _ = _failed_build(monkeypatch, (("gcloud", "pubsub", "topics", "create"), error))
    failed = {r["action"]: r for r in now["results"]}["pubsub.create_topic"]
    assert failed["status"] == "failed" and failed["nothing_made"] is sure


def _step(*heard, action="iam.grant_project_role"):
    step = ledger.Ledger().step(action, PlanStep(id="s1", action=action, params={}), RunContext(project="demo-project", region="us-central1"))
    for args, result in heard:
        step.after(args, result)
    failed = ActionResult(action, Status.FAILED, "x", "no")
    step.finish(failed)
    return failed.details.get("nothing_made", False)


def test_a_step_that_also_changed_something_is_not_sure():
    look, grant, other = ["gcloud", "projects", "get-iam-policy", "p"], ["gcloud", "projects", "add-iam-policy-binding", "p"], ["gcloud", "x", "update", "y"]
    ok = lambda args: (args, RunResult(args, 0, "{}", ""))  # noqa: E731
    no = lambda args: (args, RunResult(args, 1, "", ERROR + "PERMISSION_DENIED: no"))  # noqa: E731
    assert _step(ok(look), no(grant)) is True
    assert _step(ok(other), no(grant)) is False
    assert _step((other, None), no(grant)) is False  # It broke off.
    assert _step(no(look)) is False  # Only a look was refused. What else the step did, we did not hear.
    assert _step() is False


def test_when_the_services_stay_off_no_step_ran(monkeypatch):
    now, _ = _failed_build(monkeypatch, (("gcloud", "services", "enable"), ERROR + "PERMISSION_DENIED: no"))
    assert now["results"] and all(r["nothing_made"] for r in now["results"] if r["status"] == "failed")
    assert "PERMISSION_DENIED" not in now["reply"]
