"""Did the user really ask to let this person in? When in doubt the answer is no, and we ask."""

from __future__ import annotations

import re
from typing import Iterable

_EMAIL = re.compile(r"[^@\s:]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_DOMAIN = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+")

_NEAR = 200  # How far around an address we look for what the user says about it.

# A new sentence, or a new request after a comma or "and".
_ASK = r"(?:please\s+)?(?:let|give|allow|add|share|grant|invite|deja|dale|da|permite|agrega|comparte|invita)\b"
_CLAUSE = re.compile(rf"[.;!?](?=\s|$)|\n|,\s*(?={_ASK})|\s(?:and|y)\s+(?={_ASK})|,?\s(?:but|pero|sino)\s", re.I)
_NOT = re.compile(
    r"\b(?:not|never|no|nobody|cannot|without|except|excluding|exclude|excluded|remove|removed|revoke|delete|block|ban|"
    r"deny|kick|stop|instead of|other than|take away|nunca|nadie|excepto|salvo|menos|sin|quit\w+|elimin\w+|borr\w+|"
    r"bloque\w+|revoc\w+|sac\w+|en lugar de|en vez de)\b|\b(?:do|does|can|should|must|is|are|wo)n['’]?t\b",
    re.I,
)
_NOT_AFTER = re.compile(
    r"\W*(?:(?:should|must|can|may|is|does|do|will|has|ya|debe|puede|tiene)\s+)?"
    r"(?:not|never|no|no longer|nunca|cannot|(?:does|do|ca|should|must|is|wo)n['’]?t)\b",
    re.I,
)
_LET_IN = re.compile(
    rf"\b(?:{_ASK}|access|can|could|should|may|needs?|permission|permit|role|admin|owner|editor|viewer|view|see|read|open|"
    r"upload|edit|use|manage|for|to|with|acceso|dar|dej\w+|permi\w+|compart\w+|agreg\w+|añad\w+|invit\w+|pued\w+|"
    r"necesita|rol|ver|leer|para|a|con)\b",
    re.I,
)
_SMALL_TALK = {
    "it", "is", "it's", "its", "his", "her", "their", "my", "the", "email", "mail", "address", "yes", "ok", "sure",
    "es", "su", "mi", "el", "correo", "dirección", "sí", "si",
}
_EVERYONE_AT = re.compile(
    r"\b(?:everyone|everybody|anyone|anybody|all|whole|todos|todas|cualquiera|toda)"
    r"(?:\s+(?:the|of|who|is|has|works?|people|users|staff|employees|company|team|in|at|from|on|with|an?|our|domain|email|"
    r"address(?:es)?|los|las|la|el|que|tiene[n]?|trabaja[n]?|personas|gente|usuarios|empleados|empresa|equipo|en|de|del|"
    r"con|una?|correo|dirección|dominio)){1,7}\s+@?$",
    re.I,
)
_GROUP_BEFORE = re.compile(r"\b(?:group|grupo|mailing list|lista de correo)(?:\s+[^\s@]+){0,3}\W*$", re.I)
_GROUP_AFTER = re.compile(r"\W{0,3}(?:(?:is|es)\s+)?(?:(?:a|an|the|my|our|un|el|mi)\s+)?(?:\w+\s+)?(?:group|grupo)\b", re.I)
_ROBOT_BEFORE = re.compile(r"\b(?:service account|cuenta de servicio)(?:\s+[^\s@]+){0,3}\W*$", re.I)


def _words(clause: str) -> Iterable[tuple[str, int, int]]:
    """Each whole word in lower case, without the punctuation around it, and where it is."""
    for match in re.finditer(r"[^\s,;]+", clause):
        word = match.group(0).strip("\"'`“”‘’()[]<>{}!?:.")
        word = re.sub(r"['’]s$", "", word)
        word = re.sub(r"^(?:mailto|user|group|domain|serviceaccount):", "", word, flags=re.I)
        if word.isascii():
            yield word.lower(), match.start(), match.end()


def _called(clause: str, start: int, end: int, address: str) -> str:
    """What the user called this address: group, serviceAccount or user."""
    before, after = clause[max(0, start - _NEAR) : start], clause[end : end + _NEAR]
    typed = clause[start:end].lower()
    if address.endswith(".gserviceaccount.com") or _ROBOT_BEFORE.search(before) or "serviceaccount:" in typed:
        return "serviceAccount"
    if _GROUP_BEFORE.search(before) or _GROUP_AFTER.match(after) or "group:" in typed:
        return "group"
    return "user"


def member_to_use(member: str, messages: Iterable[str]) -> str:
    """The member as Google Cloud wants it, or "" when the user did not ask for exactly this."""
    member = str(member or "").strip()
    kind, _, address = member.partition(":")
    wanted = address.lower()
    shape = _DOMAIN if kind == "domain" else _EMAIL
    if kind not in {"user", "group", "serviceAccount", "domain"} or not address.isascii() or not shape.fullmatch(wanted):
        return ""  # Also allUsers in any spelling: services/iam.py never opens a role to everyone.

    allowed = False
    for message in messages:
        for clause in _CLAUSE.split(message or ""):
            for word, start, end in _words(clause):
                if (word.lstrip("@") if kind == "domain" else word) != wanted:
                    continue
                before, after = clause[:start], clause[end:]
                if _NOT.search(before) or _NOT_AFTER.match(after):
                    allowed = False  # The last thing said about an address counts.
                elif kind == "domain":
                    allowed = allowed or bool(_EVERYONE_AT.search(before[-_NEAR:])) or "domain:" in clause[start:end].lower()
                elif _called(clause, start, end, wanted) != kind:
                    allowed = False
                else:
                    near = before[-_NEAR:] + " " + after[:_NEAR]
                    others = {w for w, *_ in _words(near)} - _SMALL_TALK
                    allowed = allowed or not others or bool(_LET_IN.search(near))
    return f"{kind}:{address}" if allowed else ""
