"""What kind of "no" Google gave, read from the error's own type or status code.

Never from words somewhere in the text: a secret can be called "login-not-found", and gcloud adds
"This command is authenticated as ... active account ..." to its 401, 403 and 404 answers.
The shapes are the ones gcloud 526 builds in googlecloudsdk/api_lib/util/exceptions.py,
api_lib/storage/errors.py and api_lib/compute/utils.py, and bq in utils/bq_error_utils.py.
Status names: https://cloud.google.com/apis/design/errors#handling_errors
"""

from __future__ import annotations

import re
from typing import Union

from orchestrator_core.runner import RunResult

NOT_FOUND = "not_found"
DENIED = "denied"
SIGNED_OUT = "signed_out"
ALREADY_EXISTS = "already_exists"
BAD_ARGUMENT = "bad_argument"
UNKNOWN = "unknown"

_STATUS = {
    "NOT_FOUND": NOT_FOUND, "PERMISSION_DENIED": DENIED, "UNAUTHENTICATED": SIGNED_OUT,
    "ALREADY_EXISTS": ALREADY_EXISTS, "INVALID_ARGUMENT": BAD_ARGUMENT,
}
_CODE = {"404": NOT_FOUND, "403": DENIED, "401": SIGNED_OUT, "409": ALREADY_EXISTS, "400": BAD_ARGUMENT}

_START = re.compile(r"^ERROR: (?:\([\w.-]+\) )?", re.M)
_NAMED = re.compile(r"([A-Z]+(?:_[A-Z]+)+|UNAUTHENTICATED|UNAVAILABLE)(?::|\s*$)")
_NUMBERED = re.compile(r"(?:HTTPError |HttpError |ResponseError: code=|\[)(\d{3})\b")
_A_PROJECT = re.compile(r"(?:requested )?project\b(?! instance)", re.I)
# Answers without a status word. Each pattern is matched from the start of a line, names and all.
_SHAPES = [(re.compile(pattern), what) for pattern, what in (
    (r"There was no instance found at .* or you are not authorized", DENIED),
    (r"\[.*\] does not have permission to access ", DENIED),
    (r"Required '[\w.]+' permission for ", DENIED),
    (r"BigQuery error in \w+ operation: Access Denied:", DENIED),
    (r"There was a problem refreshing your current auth tokens", SIGNED_OUT),
    (r"You do not currently have an active account selected", SIGNED_OUT),
    (r"Your current active account \[.*\] does not have any valid credentials", SIGNED_OUT),
    (r"Reauthentication (?:failed|required)", SIGNED_OUT),
    (r"[A-Z]\w* instance \[[^\]]*\] not found(?::|$)", NOT_FOUND),
    (r"gs://\S+ not found: 404\.", NOT_FOUND),
    (r"The following URLs matched no objects or files:", NOT_FOUND),
    (r"One or more URLs matched no objects", NOT_FOUND),
    (r"Cannot find service \[", NOT_FOUND),
    (r"Service \[[^\]]*\] could not be found", NOT_FOUND),
    (r"Error from server \(NotFound\):", NOT_FOUND),  # kubectl
    (r"The resource '(?:https://\S+/)?projects/[^/']+/[^']+' was not found", NOT_FOUND),
    (r"BigQuery error in \w+ operation: Not found: (?:Dataset|Table)\b", NOT_FOUND),
    (r"BigQuery error in \w+ operation: Already Exists:", ALREADY_EXISTS),
    (r"(?:Resource in projects|[A-Z]\w* instance) \[[^\]]*\] is the subject of a conflict", ALREADY_EXISTS),
    (r"The resource '[^']+' already exists", ALREADY_EXISTS),
    (r"argument [\w-]+.*: ", BAD_ARGUMENT),
    (r"unrecognized arguments:", BAD_ARGUMENT),
    (r"Invalid choice: ", BAD_ARGUMENT),  # This version of gcloud does not know the command.
    (r"Invalid value for ", BAD_ARGUMENT),
)]


def _line(text: str) -> str:
    """The kind this one line says, or ""."""
    if found := _NAMED.match(text):
        what = _STATUS.get(found[1], UNKNOWN)
        return UNKNOWN if what == NOT_FOUND and _A_PROJECT.match(text[found.end():].strip()) else what
    if found := _NUMBERED.match(text):
        return _CODE.get(found[1], UNKNOWN)
    return next((what for pattern, what in _SHAPES if pattern.match(text)), "")


def kind(said: Union[RunResult, str]) -> str:
    """One of the kinds above. UNKNOWN covers everything we can't be sure of."""
    text = said if isinstance(said, str) else f"{said.stderr or ''}\n{said.stdout or ''}"
    if start := _START.search(text):
        text = text[start.start():]
    lines = [re.sub(r"^(?:- )?", "", _START.sub("", line.strip())) for line in text.splitlines() if line.strip()]
    if lines and lines[0].startswith("Operation ["):
        return UNKNOWN  # Google had begun, whatever the reason it gives.
    seen = [what for what in map(_line, lines) if what]
    return next((what for what in (SIGNED_OUT, DENIED) if what in seen), seen[0] if seen else UNKNOWN)


def not_found(said: Union[RunResult, str]) -> bool:
    """True only when Google clearly says it isn't there. No access is never "not there"."""
    if isinstance(said, RunResult) and said.ok:
        return False
    return kind(said) == NOT_FOUND


# What gcloud prints once Google took the create. A "no" after it is about watching, or a later part.
_BEGAN = re.compile(r"request issued for|^Waiting for |^Created \[|\bin progress for\b", re.M | re.I)


def refused(said: RunResult) -> bool:
    """True when Google said no to a create before it began, so nothing was made."""
    if said.ok:
        return False
    if _BEGAN.search(_START.split(said.stderr or "", maxsplit=1)[0]):
        return False
    return kind(said) in {DENIED, ALREADY_EXISTS, BAD_ARGUMENT}
