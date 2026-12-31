"""A failed piece says in plain words what went wrong and what to do. Google's own words are only in the details."""

from __future__ import annotations

import pytest

from orchestrator_core import busy, google_code
from orchestrator_core.plain_errors import DONT_KNOW, explain
from orchestrator_core.server import resource_cards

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
