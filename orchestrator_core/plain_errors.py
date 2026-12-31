"""Why a step failed, in plain words, and what to do next.

The kind of error comes from google_errors, never from a guess. What we can't tell is said to be unknown.
Google's own words come along as details.
"""

from __future__ import annotations

import re

from orchestrator_core import busy, google_code, google_errors
from orchestrator_core.web_guard import is_public

DONT_KNOW = "This didn't work, and we don't know why."
NEEDED = "Something it needs was not built."
_LIMIT = "Google Cloud limits how much you can use, and this needs more. Ask for something smaller, or try another location."
_SERVICE_OFF = "A Google service this needs is still off in this project. Turning it on can take a few minutes, so try again then."

# What a tool or a program wrote, not one of our sentences.
_RAW = re.compile(
    r"\bERROR: |\(gcloud\.|BigQuery error in |Error from server|Traceback \(|\bHttpError\b|HTTPError \d|\b[A-Z][A-Za-z]*(?:Error|Exception)\b: |validation errors? for ")
_OURS_FIRST = re.compile(r"(?P<ours>.*?[.!?]) \((?P<raw>.+)\)\s*", re.S)
_OUR_REFUSAL = re.compile(rf"ERROR: PERMISSION_DENIED: (?P<why>.*(?:{re.escape(google_code.NOT_ONLINE)}\.|so nothing was run\.))\s*")

_KINDS = {
    google_errors.DENIED: "Google says this account is not allowed to do this. Ask the project owner for access, or use your own project.",
    google_errors.ALREADY_EXISTS: "This name is already taken. Ask for another name.",
    google_errors.NOT_FOUND: "Google can't find something this needs. Check the names in the plan, then try again.",
    google_errors.BAD_ARGUMENT: "Google did not accept one of the settings. Ask for a change, then try again.",
}
# Sentences Google uses. They come with PERMISSION_DENIED or with no known kind.
_SAID = (
    (re.compile(r"billing (?:to|must) be enabled|billing is not enabled|billing account for the owning project is disabled", re.I), "billing"),
    (re.compile(r"\bSERVICE_DISABLED\b|\bAPI has not been used in project\b|\bAPI \[[\w.-]+\] not enabled on project\b"), "service"),
    (re.compile(r"\bQuota '[^']+' exceeded\b|\bQUOTA_EXCEEDED\b"), "limit"),
)


def _blocked(reason: str, project: str) -> str:
    """The words the plan uses when the same thing stops it before the yes."""
    from cloud_orchestrator.agents.orchestrator.blocked import blocked_words

    return " ".join(blocked_words("BLOCK", reason, project)).replace("Then send your request again.", "Then try again.")


def _reason(raw: str, project: str) -> str:
    start = raw.find("ERROR: ")
    kind = google_errors.kind(raw[max(start, 0):])
    if kind == google_errors.SIGNED_OUT:
        return google_code.WORDS["expired_token"] if is_public() or google_code.visitors_own() else _blocked("no google cloud login", project)
    if kind in (google_errors.DENIED, google_errors.UNKNOWN):
        said = next((name for pattern, name in _SAID if pattern.search(raw)), "")
        if said == "billing":
            return _blocked("billing is not enabled", project)
        if said:
            return _SERVICE_OFF if said == "service" else _LIMIT
    if kind == google_errors.UNKNOWN and busy.is_busy(raw):
        return busy.busy_line()
    return _KINDS.get(kind, f"{DONT_KNOW} You can try again.")


def is_raw(message: str) -> bool:
    return bool(_RAW.search(message)) or google_errors.kind(message) != google_errors.UNKNOWN


def explain(message: str, project: str = "") -> tuple[str, str]:
    """(plain words, details) for a step that failed. Our own sentences stay, and have no details."""
    if ours := _OUR_REFUSAL.fullmatch(message):
        return ours["why"], ""
    if message.strip() and not is_raw(message):
        return message, ""
    if (mixed := _OURS_FIRST.fullmatch(message)) and not is_raw(mixed["ours"]):
        return mixed["ours"], message
    return _reason(message, project), message


def why(message: str, project: str = "") -> tuple[str, str]:
    """Like explain, also for a step that never ran because one it needs failed."""
    return (NEEDED, "") if message.startswith("blocked by ") else explain(message, project)


def why_still_there(message: str, project: str = "") -> tuple[str, str]:
    """The same for a piece that could not be removed."""
    _, by_google, raw = message.partition("Google said no: ")
    return explain(raw, project) if by_google else (message, "")
