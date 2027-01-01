"""Whether this computer is ready: the Google Cloud login, and Gemini. The terminal and the page say the same.

Never used online, where every visitor brings a key and a code. No answer holds the account.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from orchestrator_core import gemini_key, runner
from orchestrator_core.gemini_key import DOCS  # noqa: F401 - where both of them send the user

SIGN_IN = "gcloud auth login"
SIGN_IN_GEMINI = "gcloud auth application-default login"
SET_UP = (r".venv\Scripts\python scripts\setup_cloud.py" if sys.platform == "win32" else ".venv/bin/python scripts/setup_cloud.py") + " --project YOUR_PROJECT_ID --name-prefix demo"


def google() -> bool:
    try:
        said = runner.run_gcloud(["auth", "list", "--filter=status:ACTIVE", "--quiet", "--format=json"], timeout=60)
        return said.ok and bool(json.loads(said.stdout or "[]"))
    except Exception:  # noqa: BLE001 - it only helps, so it never stops the server
        return False


def _gemini_command() -> str:
    """With Vertex AI Gemini uses a Google login. Otherwise nothing was set up yet, or the key is wrong."""
    return SIGN_IN_GEMINI if (os.environ.get("GOOGLE_GENAI_USE_VERTEXAI") or "").strip().lower() in ("1", "true") else SET_UP


def status() -> dict[str, Any]:
    """`message` and `command` are about the first thing that is missing."""
    from cloud_orchestrator.models import model_name

    signed_in, problem = google(), gemini_key.own_problem(model_name())
    message = command = ""
    if missing := runner.tool_problem("gcloud"):
        signed_in, message = False, f"{missing}."
    elif not signed_in:
        message, command = "You are not signed in to Google Cloud on this computer.", SIGN_IN
    elif problem:
        message = gemini_key.OWN_WORDS[problem]
        command = _gemini_command() if problem == gemini_key.NOT_CONNECTED else ""
    return {"ready": signed_in and not problem, "google": signed_in, "gemini": not problem, "message": message, "command": command}
