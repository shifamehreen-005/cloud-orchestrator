"""Every message a handler writes about something already there can be read in English and in Spanish."""

from __future__ import annotations

import re

import pytest

from orchestrator_core import notes
from test_matches_the_plan import CASES, _run

ENGLISH = re.compile(r"\b(?:the plan says|already|could not|nothing was|use another|its|this|turned|public address)\b", re.I)


@pytest.mark.parametrize("matching", [True, False])
@pytest.mark.parametrize("case", CASES)
def test_what_is_already_there_is_said_in_both_languages(case, matching, monkeypatch):
    result, _words, _changes = _run(case, matching, monkeypatch)
    item = {"action": result.action, "status": result.status.value, "resource": result.resource, "message": result.message}
    english, spanish = notes.note(item), notes.note(item, "es")
    if not matching:
        assert english.startswith("Already there, but different: ") and "Nothing was changed." in english
        assert spanish.startswith("Ya existe, pero es distinto: ") and "No se cambió nada." in spanish
    assert not ENGLISH.search(spanish), spanish
    assert bool(english) == bool(spanish)
