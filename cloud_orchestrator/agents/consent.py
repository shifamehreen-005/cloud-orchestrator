"""The consent rule: nothing is built without the user's yes to the plan they were shown.

`decide` is the whole rule. It looks only at what the user typed and at the plan
that was shown to them. Nothing the model writes can count as a yes.
"""

from __future__ import annotations

import re
import threading
import unicodedata
import uuid
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from cloud_orchestrator.agents.orchestrator_gate import guard_cleared
from orchestrator_core import naming, plan_facts, secrecy
from orchestrator_core.plain_words import purpose, type_name
from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.registry import get

# Session keys.
WAITING = "waiting_plan"  # The plan that was shown and may get a yes.
AGREED = "agreed_plan_hash"  # The plan the user said yes to. Used up by one run.
# What a waiting plan rests on. Put back when its build broke off and it may get a yes again.
OF_THE_OFFER = ("planned_plan", "current_plan", "plan_hash", "create_resources", "guard_status", "guard_plan_hash", "guard_message", "guard_reasons")

BUILD, CANCEL, NO_PLAN, NOT_COVERED, ASK_MODEL = "build", "cancel", "no_plan", "not_covered", "ask_model"

# The website's answer for this turn: a yes, with the plan's id and hash checked and a place to build.
# The agents never build without it. In a terminal nobody sets it, and the words alone decide.
CHECKED: ContextVar[bool] = ContextVar("checked_yes", default=True)


@dataclass(frozen=True)
class Decision:
    kind: str
    approved: list[str] = field(default_factory=list)  # Ids of the steps that need more than a plain yes.


def decide(message: str, state: Any) -> Decision:
    """What this message does. Only BUILD can lead to a build.

    BUILD needs a plan from an earlier turn that is still waiting, that has not
    changed since it was shown, and a message that is nothing but a yes. Paid
    steps and steps with their own approval must be covered by that same message,
    and it must name everyone who gets access.
    """
    state = {} if state is None else state
    plan = waiting_plan(state)
    steps = plan.steps if plan else []
    if plan and _only(_plain(message), _NO, _NO_POLITE):
        return Decision(CANCEL)
    people = plan_facts.people_to_name(steps, plan.project) if plan else {}
    covered = _yes(message, steps, people)
    if covered is None:
        return Decision(ASK_MODEL)
    if plan is None:
        asked = state.get("needs_clarification") and state.get("clarification_questions")
        return Decision(ASK_MODEL if asked else NO_PLAN)  # "yes" may answer a question.
    if not _covers(covered, steps, people):
        return Decision(NOT_COVERED)
    if not CHECKED.get():
        return Decision(ASK_MODEL)
    if not _claim(state.get(WAITING)["id"]):
        return Decision(NO_PLAN)  # A second click got here first.
    gated = {*people, *(step.id for step in [*paid_steps(steps), *own_approval_steps(steps)])}
    return Decision(BUILD, sorted(gated))


def offer(state: Any, warnings: Iterable[str] = ()) -> None:
    """Remember that the plan on the session was just shown in full, with these warnings and a way to say yes."""
    plan = session_plan(state)
    if plan is not None and guard_cleared(state) and state.get("plan_hash") == plan.plan_hash():
        state[WAITING] = {
            "id": uuid.uuid4().hex,
            "hash": plan.plan_hash(),
            "notes": list(state.get("plan_notes") or []),
            "warnings": list(warnings),
        }


def waiting_plan(state: Any) -> Plan | None:
    """The shown plan, or None when it was built, changed, cancelled or never shown."""
    waiting = state.get(WAITING) if state is not None else None
    plan = session_plan(state) if waiting else None
    return plan if plan and plan.plan_hash() == waiting["hash"] else None


def reads_as_yes(message: str, state: Any) -> bool:
    """True when `decide` could take this message as a yes to the waiting plan, whole or in part."""
    plan = waiting_plan(state)
    return bool(plan and _yes(message, plan.steps, plan_facts.people_to_name(plan.steps, plan.project)) is not None)


def is_waiting(state: Any, plan_id: str, plan_hash: str) -> bool:
    """True when this id and hash belong to the plan that waits now, so it is the one on the visitor's screen."""
    if waiting_plan(state) is None or not plan_id or not plan_hash:
        return False
    waiting = state[WAITING]
    return (waiting["id"], waiting["hash"]) == (plan_id, plan_hash)


def may_build(state: Any) -> bool:
    """The worker's last check: this exact plan got a yes and passed the guard."""
    plan = session_plan(state)
    return bool(
        plan
        and state.get("create_resources") is True
        and state.get(AGREED) == state.get("plan_hash") == plan.plan_hash()
        and guard_cleared(state)
    )


def paid_steps(steps: list[PlanStep]) -> list[PlanStep]:
    return [s for s in steps if (a := get(s.action)) and a.needs_approval and not a.destructive]


def own_approval_steps(steps: list[PlanStep]) -> list[PlanStep]:
    """Steps that must be approved by name: deletes, project roles, public access, auto-delete, open addresses."""
    return [s for s in steps if needs_own_approval(s)]


def needs_own_approval(step: PlanStep) -> bool:
    action = get(step.action)
    return bool((action and action.destructive) or plan_facts.risks(step.action, step.params))


def approval_text(step: PlanStep) -> str:
    """What approving this step allows, or "" when a plain yes is enough."""
    if not needs_own_approval(step):
        return ""
    name = next((v for k, v in step.params.items() if v and naming.is_name_param(step.action, k)), "")
    risks = [text.rstrip(".") for text in plan_facts.risks(step.action, step.params)]
    return (". ".join(risks) or purpose(step.action)) + (f" (`{name}`)" if name else "")


def _to_name(steps: list[PlanStep], people: dict[str, str]) -> tuple[list[str], list[str]]:
    """The step ids and the people an approval must name. Someone with two grants needs both steps named too."""
    given = list(people.values())
    ids = [s.id for s in steps if (given.count(people[s.id]) > 1 if s.id in people else needs_own_approval(s))]
    return ids, list(dict.fromkeys(given))


def agree_text(steps: list[PlanStep], project: str = "") -> str:
    """The exact sentence that builds this plan. `decide` accepts it."""
    people = plan_facts.people_to_name(steps, project)
    ids, names = _to_name(steps, people)

    def sentence(ids: list[str]) -> str:
        named = " and ".join([*ids, *names])
        parts = (["I accept the cost"] if paid_steps(steps) else []) + ([f"I approve {named}"] if named else [])
        return ", ".join(["yes", *([" and ".join(parts)] if parts else [])])

    text = sentence(ids)
    # Too long, or ids that are not read as names: approve them together.
    return text if _covers(_yes(text, steps, people), steps, people) else sentence(["all"])


def how_to_agree(steps: list[PlanStep], project: str = "") -> str:
    """The exact words that build this plan."""
    people = plan_facts.people_to_name(steps, project)
    paid, gated = paid_steps(steps), [s for s in steps if s.id in people or needs_own_approval(s)]
    if not paid and not gated:
        return "Reply **yes** to build it."
    # The approval names a step id or a person, so say what that step does.
    own = "{} ({}) needs its own approval: {}."
    what = " ".join(
        own.format(type_name(s.action), s.id, plan_facts.grant_text(s) if s.id in people else approval_text(s)) for s in gated
    )
    why = "This plan can cost money." if paid else ""
    ask = "To agree, type"
    return f"{f'{why} {what}'.strip()} {ask}: **{agree_text(steps, project)}**"


# --- Reading the message. Every word must be on a list; one other word means it is not a yes. ---

_YES = (
    "yes|yep|yeah|yup|ok|okay|sure|go ahead|do it|proceed|confirm|confirmed|agreed|i agree|approved?|i approve|"
    "(?:build|create|make|set up) (?:it|them|this|that|this plan|the plan)|set (?:it|them) up"
)
_POLITE = "please|now|and|then"
_NO = (
    "no|nope|stop|cancel|cancel it|cancel that|never mind|nevermind|forget it|dont|do not|dont build it|"
    "do not build it|not now"
)
_NO_POLITE = "please|thanks|thank you"
_COST = r"(?:i|we) accept the costs?"
_MAX_LENGTH = 400  # Room for our own sentence with 40 step ids, the most a plan can have.


def _plain(text: str) -> str:
    """Lower case, no accents, and no punctuation around words."""
    letters = unicodedata.normalize("NFKD", (text or "").lower())
    letters = "".join(c for c in letters if not unicodedata.combining(c))
    letters = re.sub(r"['’`*\"“”]", "", letters)
    return " ".join(re.sub(r"[,!;:]|\.+(?=\s|$)", " ", letters).split())


def _only(text: str, words: str, polite: str) -> bool:
    """True when the text is made of these words alone, with at least one that is not just polite."""
    return (
        len(text) <= _MAX_LENGTH
        and bool(re.fullmatch(rf"(?:(?:{words}|{polite})(?: |$))+", text))
        and bool(re.search(rf"(?<!\S)(?:{words})(?!\S)", text))
    )


@dataclass
class _Covered:
    named: set[str] = field(default_factory=set)  # Steps approved by name, or with "all".
    ids: set[str] = field(default_factory=set)  # Steps approved by name.
    people: set[str] = field(default_factory=set)  # Addresses, spelled exactly as in the plan.
    cost: bool = False


def _covers(covered: _Covered | None, steps: list[PlanStep], people: dict[str, str]) -> bool:
    """Accepting the cost never stands in for a step's own approval, and nothing stands in for a person's name."""
    if covered is None:
        return False
    ids, names = _to_name(steps, people)
    if not covered.people.issuperset(names) or not covered.ids.issuperset(set(ids) & set(people)):
        return False
    own = set(ids) - set(people)
    paid = {s.id for s in paid_steps(steps)}
    return own <= covered.named and (covered.cost or paid <= covered.named)


_ADDRESS = r"[^\s@]+@[^\s@]+"


def _yes(message: str, steps: list[PlanStep], people: dict[str, str] | None = None) -> _Covered | None:
    """What this yes covers, or None when it is not a plain yes. `people` are the addresses it may name."""
    if secrecy.HIDDEN in (message or ""):
        return None  # A word was hidden here, so this is not what was typed.
    text = _plain(message)
    addresses = set((people or {}).values())
    if len(text) > _MAX_LENGTH + sum(len(address) + 10 for address in addresses):
        return None
    covered = _Covered()
    # Compared as typed: a letter that only looks the same is someone else.
    typed = {word.strip("*`\"“”.!;:()<>") for word in re.split(r"[\s,]+", (message or "").lower())}

    def cost(_match: re.Match) -> str:
        covered.cost = True
        return "yes"

    def approval(match: re.Match) -> str:
        said = f" {match.group('names')} "
        for step in steps:
            named = any(f" {_plain(name)} " in said for name in (step.id, step.action) if _plain(name))
            if named:
                covered.ids.add(step.id)
            if named or re.search(r" (?:all|everything) ", said):
                covered.named.add(step.id)
        covered.people.update(a for a in addresses if a in typed and f" {_plain(a)} " in said)
        return "yes"

    names = {_plain(n) for s in steps for n in (s.id, s.action)} - {""}
    known = sorted(map(re.escape, names), key=len, reverse=True) if steps else [r"s\d+", r"[a-z_]+\.[a-z_]+"]
    known += sorted((re.escape(_plain(a)) for a in addresses), key=len, reverse=True)
    name = "|".join([*known, "all|everything", _ADDRESS])
    text = re.sub(rf"(?<!\S){_COST}(?!\S)", cost, text)
    text = re.sub(
        rf"(?<!\S)(?:(?:i|we) )?approved? (?P<names>(?:{name})(?: (?:and )?(?:{name}))*)(?!\S)",
        approval,
        text,
    )
    return covered if _only(text, _YES, _POLITE) else None


# --- One yes, one build ---

_used: set[str] = set()
_lock = threading.Lock()


def _claim(plan_id: str) -> bool:
    """True once per shown plan, also when two requests arrive together."""
    with _lock:
        if plan_id in _used:
            return False
        _used.add(plan_id)
        return True


def session_plan(state: Any) -> Plan | None:
    raw = state.get("planned_plan") if state is not None else None
    try:
        plan = Plan.model_validate(raw) if raw else None
    except ValueError:
        return None
    return plan if plan and plan.steps else None
