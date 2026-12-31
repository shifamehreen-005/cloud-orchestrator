"""On the owner's own computer one Gemini connection is kept. Signing in again took about 6 seconds a message."""

from __future__ import annotations

import pytest
from google import genai

from orchestrator_core import gemini_key


@pytest.fixture
def made(monkeypatch):
    clients = []

    class Client:
        def __init__(self, **kwargs):
            clients.append(kwargs)

    monkeypatch.setattr(genai, "Client", Client)
    monkeypatch.delenv("PUBLIC", raising=False)
    return clients


def test_local_messages_share_one_connection(made):
    first, second = gemini_key._call(lambda client: client), gemini_key._call(lambda client: client)
    assert first is second and made == [{}]


def test_other_settings_get_their_own_connection(made, monkeypatch):
    gemini_key._call(lambda client: client)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "another-project")
    gemini_key._call(lambda client: client)
    assert len(made) == 2


def test_online_never_uses_the_kept_connection(made, monkeypatch):
    gemini_key._call(lambda client: client)
    monkeypatch.setenv("PUBLIC", "1")
    with pytest.raises(gemini_key.Problem):
        gemini_key._call(lambda client: client)
