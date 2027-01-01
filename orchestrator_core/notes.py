"""The part of a result's message the user must know.

A sentence is shown unless it only repeats the status. So a new message from a
handler is seen without any change here.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from orchestrator_core import plain_errors
from orchestrator_core.built import already_gone

_FAILED = {"failed", "not_supported", "needs_approval"}
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")

# Sentences that say no more than the status, or that are meant for the planner.
_REPEATS = re.compile(
    r"(?:(?:the|this|a|vm|topic|subscription|sink|snapshot|cloud run service|service account|ttl policy|dataflow job|dataproc batch)\b"
    r"[^,;]*|it) already (?:exists|enabled|running)\b[^,;]*"
    r"|(?:created|deleted) logging sink|cloud run service (?:created|updated|deleted)|created in \S+|database deleted"
    r"|vm '[^']*' (?:created in zone .*|deleted|\w+ requested in zone .*)|snapshot '[^']*' created from disk .*"
    r"|granted \S+ to \S+|environment variables updated|ttl policy enabled|documents written|export finished|message published"
    r"|.* (?:launched|submitted|cancel requested)|dry run: .*"
    r"|this sink writes to a log bucket in the same project.*|offer an iam step .*|this action does not grant iam",
    re.I,
)

def in_words(message: str) -> str:
    """The whole message as one line."""
    text = " ".join(str(message or "").split())
    return text[:1].upper() + text[1:]


def note(item: Mapping[str, Any], project: str = "") -> str:
    """What to show next to this result, or "" when its status says it all. Never Google's own words."""
    message = " ".join(str(item.get("message") or "").split())
    if not message or already_gone(item):
        return ""
    if str(item.get("status") or "") in _FAILED:
        message = plain_errors.why(str(item["message"]), project)[0]
    else:
        message = " ".join(s for s in _SENTENCE.split(message) if not _REPEATS.fullmatch(s.rstrip(".")))
    return in_words(message)
