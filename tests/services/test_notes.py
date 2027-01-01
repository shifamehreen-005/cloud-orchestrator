"""Every message a handler writes about something already there is shown to the person."""

from __future__ import annotations

import pytest

from orchestrator_core import notes
from test_matches_the_plan import CASES, _run


@pytest.mark.parametrize("matching", [True, False])
@pytest.mark.parametrize("case", CASES)
def test_what_is_already_there_is_said(case, matching, monkeypatch):
    result, _words, _changes = _run(case, matching, monkeypatch)
    item = {"action": result.action, "status": result.status.value, "resource": result.resource, "message": result.message}
    said = notes.note(item)
    if not matching:
        assert said.startswith("Already there, but different: ") and "Nothing was changed." in said
