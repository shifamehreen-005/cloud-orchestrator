"""The visitor's own Gemini key: held for one request, used in a header to Google, then dropped.

This is the one place that opens a connection to Gemini. Each question gets a client of its own, which is
closed after the answer, so no client can carry a key into another request. Online the server's own key or
Google login is never used. No error that leaves this module has Google's words in it.
https://googleapis.github.io/python-genai/#create-a-client
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterator, Optional

from orchestrator_core.busy import GoogleBusy
from orchestrator_core.web_guard import is_public

logger = logging.getLogger("orchestrator_core.gemini_key")

HEADER = "x-gemini-key"
WORDS = {
    "no_key": "Add your Gemini key first.",
    "bad_key": "That Gemini key didn't work. Check it and paste it again.",
    "no_quota": "Your Gemini key has run out of uses for now. Try again later, or use another key.",
}
STATUS = {"no_quota": 429}  # The others are 400.
NOT_CHECKED = "We couldn't check your key just now. Try again in a minute."
CHECK_MS = 20_000
_KEY = re.compile(r"[\x21-\x7e]{20,500}")


DOCS = "https://github.com/shifamehreen-005/cloud-orchestrator/blob/main/docs/run-it-yourself.md"
NOT_CONNECTED, NO_MODEL, NO_ANSWER = "not_connected", "no_model", "no_answer"
OWN_WORDS = {
    NOT_CONNECTED: "Gemini isn't connected on this computer.",
    NO_MODEL: "Gemini doesn't know the model in your settings. Take `MODEL` out of `.env` to use the usual one, then start the program again.",
    NO_ANSWER: "Gemini didn't answer just now.",
}
_THEN = {
    NOT_CONNECTED: f" It reads your request, so nothing can be planned yet. [How to connect it]({DOCS}#connect-your-google-cloud)",
    NO_ANSWER: " Your message is fine. Send it again in a minute.",
}


class NoAnswer(GoogleBusy):
    """Gemini gave no answer, and it is not the user's wording. `words` says what it is."""

    def __init__(self, kind: str, code: Any = "") -> None:
        super().__init__(f"Gemini did not answer ({kind} {code or ''})")  # busy.retry reads the code.
        self.kind, self.words = kind, OWN_WORDS[kind] + _THEN.get(kind, "")


class Problem(GoogleBusy):
    """Something is wrong with the key. The planner lets a GoogleBusy pass, and never puts it in a prompt."""


class Held:
    """The key of one request. It is emptied when the request ends, also for a thread that still runs."""

    __slots__ = ("key", "problem", "worked")

    def __init__(self, key: str) -> None:
        self.key, self.problem = key, ""
        self.worked = False  # Google took it.


_held: ContextVar[Optional[Held]] = ContextVar("gemini_key", default=None)


@contextmanager
def holding(key: str) -> Iterator[Held]:
    """Keep this key for one request. Afterwards `problem` says what was wrong with it, or "". """
    held = Held(key)
    mark = _held.set(held if key else None)
    try:
        yield held
    finally:
        _held.reset(mark)
        held.key = ""


def wrong_with(key: str) -> str:
    """The code for a key we don't even try, or "". On your own computer no key is fine."""
    if not key:
        return "no_key" if is_public() else ""
    return "" if _KEY.fullmatch(key) else "bad_key"


def ask(model: str, prompt: str) -> str:
    """One question to Gemini, with the visitor's key. Without one, this computer's own settings, never online."""
    from google.genai import types

    from cloud_orchestrator.models import thinking_level

    level = thinking_level(model)
    config = types.GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel(level.upper()))) if level else None
    began = time.monotonic()
    response = _call(lambda client: client.models.generate_content(model=model, contents=prompt, config=config))
    used = getattr(response, "usage_metadata", None)
    tokens = [getattr(used, f"{part}_token_count", None) for part in ("prompt", "thoughts", "candidates")]
    logger.info("gemini: %s thinking=%s took %.1f s, tokens in/thought/out: %s/%s/%s", model, level or "default", time.monotonic() - began, *tokens)
    return str(getattr(response, "text", None) or "").strip()


def check(model: str) -> dict[str, Any]:
    """Whether Google takes the held key. Reads the model's card, which uses nothing up."""
    from cloud_orchestrator.models import fake_llm_enabled

    if fake_llm_enabled():
        return {"ok": True, "message": ""}
    try:
        _call(lambda client: client.models.get(model=model), timeout=CHECK_MS)
    except Exception:
        held = _held.get()
        words = WORDS.get(held.problem if held else "", "")
        return {"ok": False, "message": words or NOT_CHECKED, **({} if words else {"not_checked": True})}
    return {"ok": True, "message": ""}


def own_problem(model: str) -> str:
    """What is wrong with this computer's own Gemini access, or "". Uses nothing up."""
    from cloud_orchestrator.models import fake_llm_enabled

    if fake_llm_enabled():
        return ""
    try:
        _call(lambda client: client.models.get(model=model))
    except NoAnswer as error:
        return error.kind
    except Exception:
        return NO_ANSWER
    return ""


def _own_kind(error: Exception) -> str:
    """What is wrong when this computer's own settings are used. Google's words stay out of it."""
    from google.auth.exceptions import GoogleAuthError, TransportError

    code = getattr(error, "code", None)
    if code == 404:
        return NO_MODEL
    if code in (401, 403) or (code == 400 and "API_KEY_INVALID" in str(getattr(error, "details", ""))):
        return NOT_CONNECTED
    # Google's client says a missing key or project with a ValueError.
    return NOT_CONNECTED if isinstance(error, (GoogleAuthError, ValueError)) and not isinstance(error, TransportError) else NO_ANSWER


_own: tuple[Any, Any] = (None, None)  # What it was made from, and the client.
_own_lock = threading.Lock()


def _own_client(make: Callable[[], Any]) -> Any:
    """The connection of the computer's own login, kept because signing in again takes seconds.

    A visitor's key never comes here: it gets a client that is closed after the request.
    """
    global _own
    settings = {k: v for k, v in os.environ.items() if k.startswith(("GOOGLE_", "GEMINI_", "CLOUDSDK_"))}
    with _own_lock:
        if _own[0] != (make, settings):
            _own = ((make, settings), make())
        return _own[1]


def _call(work: Callable[[Any], Any], timeout: Optional[int] = None) -> Any:
    from google import genai

    held = _held.get()
    if held is None and not is_public():
        try:
            return work(_own_client(genai.Client))
        except Exception as error:
            code = getattr(error, "code", None)
            logger.info("gemini: %s %s", type(error).__name__, code or "")
            safe = NoAnswer(_own_kind(error), code if isinstance(code, int) else "")
        raise safe
    if held is None or not held.key:
        raise Problem("no_key")
    try:
        # vertexai is said here, or the server's settings could send the key to Google Cloud instead.
        with genai.Client(vertexai=False, api_key=held.key, http_options={"timeout": timeout}) as client:
            answer = work(client)
        held.problem, held.worked = "", True
        return answer
    except Exception as error:
        held.problem, safe = _read(error)
    raise safe  # Out here, so that Google's error, which may repeat the key, is not attached to it.


def _read(error: Exception) -> tuple[str, Exception]:
    """What was wrong with the key, if that was it, and an error that is safe to log or show."""
    code = getattr(error, "code", None)
    if code in (401, 403) or (code == 400 and "API_KEY_INVALID" in str(getattr(error, "details", ""))):
        return "bad_key", Problem("bad_key")
    if code == 429:
        return "no_quota", Problem("429")  # busy.retry reads the number and tries again.
    logger.info("gemini: %s %s", type(error).__name__, code or "")
    return "", NoAnswer(NO_ANSWER, code if isinstance(code, int) else "")
