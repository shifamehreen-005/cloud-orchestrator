"""Did the user really ask to open this to the whole internet? When in doubt the answer is no.

Only the user's own words count, never the model's, like the rule for addresses in access.py.
"""

from __future__ import annotations

import re
from typing import Iterable

from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.plan_facts import _is_open_range

from .access import _CLAUSE, _NOT, member_to_use
from .state_questions import ACCESS, asked_about

# What a message talks about. "Public photos" say nothing about a computer.
_KIND = {
    "files": re.compile(r"\b(?:buckets?|storage|folders?|files?|photos?|pictures?|videos?|documents?)\b", re.I),
    "web": re.compile(r"\b(?:web\w*|sites?|pages?|apps?|docker|containers?|blog|shop)\b", re.I),
    "vm": re.compile(r"\b(?:vms?|computers?|machines?|servers?|bots?|games?)\b", re.I),
    "network": re.compile(r"\b(?:networks?|firewalls?|ports?)\b", re.I),
}
_FITS = {
    "storage.set_public_read": {"files", "web"},
    "cloud_run.deploy_service": {"web", "files"},
    "compute.create_vm": {"vm"},
    "vpc.create_firewall_rule": {"vm", "web", "network"},
    "cloud_sql.set_authorized_network": {"network"},
}

_ALL = r"(?:every(?:one|body)|any(?:one|body)|the (?:whole |entire )?(?:world|internet)|the public)"
# "Everyone in my club" is not the internet.
_A_GROUP = r"(?!\s+(?:in|at|from|of|on|with|who)\s+(?!the (?:whole )?(?:world|internet|link)\b|visits?\b|has the link\b))"
_USE = r"(?:see|open|view|visit|access|reach|read|use|join|download|connect|play|watch)"
_SAID = re.compile(
    r"\bpublic(?:ly)?\b(?!\s+(?:librar\w+|keys?|schools?|transport\w*|health|speaking|parks?))"
    rf"|\b(?:for|to|with|let|so|that|allow|by|want)\s+{_ALL}\b{_A_GROUP}"
    rf"|(?<!does )(?<!has )(?<!is )\b{_ALL}\b{_A_GROUP}(?:\s+on the internet)?\s+(?:to\s+|(?:can|could|should|may|must|will)\s+(?:be able to\s+)?)?{_USE}\b"
    rf"|^\W*(?:to |for )?{_ALL}(?:\s+(?:on the internet|in the world|please))?\W*$",
    re.I,
)
_CLOSED = re.compile(
    r"\bprivate(?!\s+(?:key|network))\b"
    r"|\b(?:only|just)\s+(?:for\s+|to\s+|by\s+)?(?:me|us|my|our|people|some(?!\s+(?:\w+\s+)?files?\b)|those|the people|friends?|family|him|her|them)\b",
    re.I,
)
_PERSON = re.compile(
    r"(?<![\w-])(?:friends?|mom|dad|parents?|brother|sister|wife|husband|partner|cousin|boss|manager|teacher|student|classmates?|"
    r"co-?workers?|teammates?|roommate|client|someone|somebody|him|her|them|(?:in|with|let|give|only|just) (?:my|our|the) (?:family|class|team|club|group))(?![\w-])"
    r"|\bgive\s+(?!it\b|me\b|the\b|a\b|an\b|public\b)\w+\s+(?:\w+\s+){0,2}access\b|\bshare\b(?:.(?!\b(?:everyone|everybody|anyone|anybody)\b))*\bwith\s+\w+",
    re.I,
)


def _kinds(text: str) -> set[str]:
    return {kind for kind, words in _KIND.items() if words.search(text)}


def _kinds_near(clause: str, said: re.Match | None) -> set[str]:
    """The kinds in the same part of the clause: "public photos and a computer" opens only the photos."""
    if said is None:
        return _kinds(clause)
    parts, start = [], 0
    for cut in [*re.finditer(r",|\s(?:and|plus)\s", clause), None]:
        end = cut.start() if cut else len(clause)
        parts.append((clause[start:end], end))
        start = cut.end() if cut else end
    index = next(i for i, (_text, end) in enumerate(parts) if said.start() < end or i == len(parts) - 1)
    return next((kinds for text, _end in reversed(parts[: index + 1]) if (kinds := _kinds(text))), set())


def asked_for(action: str, messages: Iterable[str]) -> bool:
    """True when the last thing the user said about this kind of piece is that the whole internet may open it."""
    fits = _FITS.get(action, set())
    allowed, about = False, set()
    for message in messages:
        about = _kinds(message) or about  # "Make it public" is about what came just before.
        for clause in _CLAUSE.split(message or ""):
            clause = clause or ""
            said = _SAID.search(clause)
            if fits.isdisjoint(_kinds_near(clause, said) or about or fits):
                continue
            if _CLOSED.search(clause) or (said and _NOT.search(clause)):
                allowed = False
            elif said and asked_about(clause) != ACCESS:  # "Is it public?" is a question.
                allowed = True
    return allowed


def said_who(message: str) -> bool:
    """True when this message says who may open it: everyone, or only some."""
    return wants_private([message]) or any(asked_for(action, [message]) for action in _FITS)


def wants_private(messages: Iterable[str]) -> bool:
    return any(_CLOSED.search(message) or (_SAID.search(message) and _NOT.search(message)) for message in list(messages)[-1:])


def _only_some(messages: list[str]) -> bool:
    """True after "only people I choose"."""
    return any((said := _CLOSED.search(message)) and "priv" not in said.group(0).lower() for message in messages[-1:])


def names_a_person(messages: Iterable[str]) -> bool:
    """True when the user talks about letting a person or a small group in."""
    return any(_PERSON.search(message or "") for message in messages)


def typed_people(messages: list[str]) -> list[str]:
    typed = dict.fromkeys(a.rstrip(".") for m in messages for a in re.findall(r"[^\s@,;:<>()]+@[\w-]+(?:\.[\w-]+)+", m or ""))
    return [member for address in typed if (member := member_to_use(f"user:{address}", messages))]


def open_ranges(step: PlanStep) -> list[str]:
    """The address ranges in this step that let in everybody."""
    ranges = (step.params or {}).get("source_ranges") or (step.params or {}).get("network") or []
    return [r for r in map(str, ranges if isinstance(ranges, (list, tuple)) else [ranges]) if _is_open_range(r)]


def settle(plan: Plan, messages: list[str]) -> tuple[set[str], bool]:
    """Close every step the user did not ask to open. Returns the questions to ask, "email", "who" or "reach",
    and whether a machine was closed."""
    ask: set[str] = set()
    closed_vm = False
    steps: list[PlanStep] = []
    for step in plan.steps:
        params = step.params or {}
        if step.action == "storage.set_public_read" and not asked_for(step.action, messages):
            people = typed_people(messages)
            if people:
                for index, member in enumerate(people):
                    steps.append(PlanStep(id=step.id if not index else f"{step.id}-{index}", action="iam.grant_resource_role", depends_on=step.depends_on, params={
                        "resource_type": "bucket", "resource": params.get("bucket", ""), "member": member, "role": "roles/storage.objectViewer"}))
                continue
            ask.add("email" if names_a_person(messages) or _only_some(messages) else "who")
        elif params.get("public") and not asked_for(step.action, messages):
            params["public"] = False
            if step.action == "compute.create_vm":
                closed_vm = True
            elif not wants_private(messages):
                ask.add("who")
        else:
            untyped = [r for r in open_ranges(step) if not any(r in (m or "") for m in messages)]
            if untyped and not asked_for(step.action, messages):
                ask.add("reach")
        steps.append(step)
    plan.steps = steps
    return ask, closed_vm
