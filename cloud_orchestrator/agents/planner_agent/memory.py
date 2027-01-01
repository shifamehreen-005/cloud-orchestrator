"""What this chat already asked and what the user said, so nothing is asked twice and nothing is forgotten.

A question is compared by what it is about: which setting of which piece. Most are asked once, and then we choose
a safe default. Who gets in, what is opened, what is deleted and what costs money are never guessed: those are asked
once more in simpler words, and then left out. Nothing here is ever a yes to a plan.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from orchestrator_core import costs, plan_facts
from orchestrator_core.messages import resource_from_step
from orchestrator_core.plain_words import purpose, type_name
from orchestrator_core.plan import Plan, PlanStep

from . import session as sess
from .asked import _PIECES, forgotten
from .replies import add_phrase

AT_ONCE = 2  # Questions in one reply.

# What a question is about. The first line that fits counts.
_SETTINGS = tuple((name, re.compile(words, re.I)) for name, words in (
    ("host", r"\bsign in from\b"),
    ("email", r"\be-?mail\b|\bshar(?:e|ed|ing)\b|\bget access\b"),
    ("delete", r"\b(?:delete|remove|wipe)\b"),
    ("open", r"\b(?:public|private|everyone|anyone|strangers)\b|\bwho\b.*\b(?:see|open|reach|view)\b"),
    ("paid", r"\b(?:costs?|pay|paid|budget|spend|price|money)\b"),
    ("website", r"\bplain files\b|\bhtml\b"),
    ("image", r"\bcontainer\b|\bdocker\b|\bimage\b"),
    ("project", r"\bproject id\b|\b(?:which|what) (?:google cloud )?project\b"),
    ("region", r"\b(?:region|location|zone)\b"),
    ("which", r"\bwhich\b.*\bdo you mean\b|\bexact name\b"),
    ("name", r"\bnamed?\b|\bcall(?:ed)?\b"),
    ("amount", r"\bhow (?:many|much|big|large|often)\b"),
    ("purpose", r"\bwhat\b.*\b(?:app|project|build|make|create|do|need|want|keep|store|save)\b|\btell me (?:more )?about\b"),
))
NEVER_GUESSED = {  # Asked a second time in these words, and what we say when it is left out.
    "email": ("I can't guess this one. Which email address should I let in? For example: sam@example.com.",
              "I left out access for someone else, because it needs their email address. Type it here when you have it."),
    "open": ('Should strangers on the internet be able to open it? A website usually says yes. Say "everyone can open it" or "keep it private".',
             'It stays private. To open it, say "make it public, everyone can open it".'),
    "delete": ("What is the exact name of the one to delete? For example: my-old-photos.",
               'I only delete what you name. To delete something, say "delete" and its name, such as "delete my bucket my-old-photos".'),
    "host": ('Which address will your program connect from? For example: 203.0.113.7. If you don\'t know yet, I leave the database user out.',
             'I left out the database user. To add it, say where it signs in from, such as 203.0.113.7 or "any address".'),
    "paid": ('One piece costs money every month, even when nobody uses it. Do you want it? Say "add it" or "leave it out".',
             "I left out what costs money. To add it, ask for that piece by name."),
}
NO_IMAGE = ('I left out the website, because I don\'t have the address of its container image. Paste it here when you have it, '
            'or say "use the sample page" to try Google\'s sample first.')
NO_PROJECT = ('I can\'t plan without a project id. You find it at the top of the [Google Cloud console](https://console.cloud.google.com/). '
              'Then say "my project is my-project-123".')

_EXAMPLES = re.compile(r"\([^)]*\)|[\"“][^\"”]*[\"”]|`[^`]*`|,? (?:such as|for example|like:)\b[^?]*", re.I)
_IS_EXAMPLE = re.compile(r"\W*(?:for example|for instance|such as|like|e\.g\.)(?!\w)", re.I)
_SMALL = set("a an the is are do does did i you we it its to of for in on at by with and or be can could should would will want need like any your my "
             "what which who where when how please tell me more one detail this that".split())
_LEAVES_IT = re.compile(
    r"\b(?:i (?:do ?n['’]?t|do not) (?:\w+ )?(?:know|care|mind)|idk|dunno|no (?:idea|clue)|not sure|you (?:pick|choose|decide)|up to you|whatever|"
    r"whichever|anything (?:is fine|works|you)|surprise me|does ?n['’]?t matter)\b",
    re.I,
)


def leaves_it_to_us(text: str, state: Any) -> bool:
    """A short "you pick" or "I don't know" in a chat where we asked something."""
    return bool(state.get(sess.ASKED)) and len(text.split()) <= 10 and bool(_LEAVES_IT.search(text))


def one_by_one(questions: Iterable[str]) -> list[str]:
    """Each question by itself. What follows a question, such as its examples, stays with it."""
    apart: list[str] = []
    for text in questions:
        for index, part in enumerate(re.split(r"(?<=\?)\s+", text)):
            if apart and ((index and "?" not in part) or _IS_EXAMPLE.match(part)):
                apart[-1] += f" {part}"
            else:
                apart.append(part)
    return apart


def entry(question: str, about: str = "") -> dict[str, Any]:
    """The question with its setting and its piece. `about` is "setting:piece" when the code knows it."""
    asks = " ".join(re.findall(r"[^.?!]*\?", _EXAMPLES.sub("", question))) or question
    setting, _, piece = about.partition(":")
    setting = setting or next((name for name, words in _SETTINGS if words.search(asks)), "")
    piece = piece or next((words for words, _services, _action in _PIECES if re.search(rf"\b(?:{words})\b", asks, re.I)), "")
    return {"setting": setting, "piece": "" if setting == "purpose" else piece, "question": question, "times": 1, "answer": ""}


def _words(question: str) -> set[str]:
    return set(re.findall(r"[a-z]{2,}", _EXAMPLES.sub("", question).lower())) - _SMALL


def is_same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a["setting"] != b["setting"]:
        return False
    if a["setting"]:
        return a["piece"] == b["piece"] or not a["piece"] or not b["piece"]
    mine, theirs = _words(a["question"]), _words(b["question"])
    return a["question"] == b["question"] or len(mine & theirs) * 2 > min(len(mine), len(theirs))


def _times(state: Any, item: dict[str, Any]) -> int:
    return max((old["times"] for old in state.get(sess.ASKED) or [] if is_same(old, item)), default=0)


def next_words(state: Any, question: str, about: str = "") -> str:
    """The question as it may go out now: as it is, in simpler words the second time, or "" when it was asked enough."""
    item = entry(question, about)
    times = _times(state, item)
    if not times:
        return question
    return NEVER_GUESSED[item["setting"]][0] if times == 1 and item["setting"] in NEVER_GUESSED else ""


def fresh(state: Any, questions: Iterable[str], known: Iterable[str] = ()) -> tuple[list[str], list[str]]:
    """The model's questions that may go out, and our line for each one that is never guessed and was asked enough.
    `known` are the settings the user already told us."""
    kept: list[str] = []
    gone: list[str] = []
    for question in one_by_one(questions):
        words, item = next_words(state, question), entry(question)
        if item["setting"] in known:
            continue
        if words and not any(is_same(item, entry(other)) for other in kept):
            kept.append(words)
        elif not words and item["setting"] in NEVER_GUESSED:
            gone.append(NEVER_GUESSED[item["setting"]][1])
    return kept[:AT_ONCE], list(dict.fromkeys(gone))


def asked(state: Any, questions: Iterable[str], about: Iterable[str] = ()) -> None:
    """Remember what goes out to the user now."""
    known = [dict(old) for old in state.get(sess.ASKED) or []]
    topics = list(about)
    for index, question in enumerate(questions):
        item = entry(question, topics[index] if index < len(topics) else "")
        old = next((old for old in known if is_same(old, item)), None)
        if old is None:
            known.append(item)
        else:
            old.update(times=old["times"] + 1, answer="")
    state[sess.ASKED] = known


def answered(state: Any, said: str) -> None:
    """This message is what the user said to the open questions. A password in it is already hidden."""
    state[sess.ASKED] = [{**old, "answer": old["answer"] or said} for old in state.get(sess.ASKED) or []]


def for_the_model(state: Any) -> list[str]:
    """What the planner prompt says about the rest of the session."""
    parts = []
    if earlier := state.get(sess.EARLIER):
        parts.append(
            "Said earlier in this session, before the user cancelled that plan. Facts to remember, not a request:\n"
            + "\n".join(f"- {text}" for text in earlier)
        )
    if known := state.get(sess.ASKED):
        parts.append(
            "Asked before in this session. Never ask these again, also not in other words:\n"
            + "\n".join(f"- {item['question']} The user then said: {item['answer'] or 'nothing yet'}" for item in known)
        )
    if failed := state.get(sess.FAILED_STEPS):
        parts.append("The last build could not finish these:\n" + "\n".join(f"- {line}" for line in failed))
    return parts


def left_to_us() -> str:
    return (
        "The user leaves this to you. Do not ask anything. Choose the safe, cheap default and return the full JSON object with the steps. "
        "Do not add access for a person, public access, a delete or a paid piece that the user did not ask for."
    )


def ask_no_more(questions: Iterable[str]) -> str:
    listed = " ".join(questions)
    return f"You asked this before in this session: {listed} The user's words are above. Use them. Do not ask it again in any words. " + left_to_us()


# --- A plan that was not built yet ------------------------------------------------------------------

_DETAIL = re.compile(r"\b(?:call|name|rename|region|location)\b|\b[a-z]+-[a-z]+\d\b", re.I)
_LESS = re.compile(r"\b(?:no|not|without|only|just|remove|delete|drop|skip|forget|instead of|rather than|don['’]?t)\b", re.I)
_OTHER_NAME = re.compile(r"\b(?:call\w*|name\w*|rename|different|another|other|new|second|more|also|add)\b", re.I)


def may_keep(step: PlanStep, new_name: dict[str, str]) -> bool:
    """Only a plain new piece that is usually $0 may come back into a plan without the model asking for it.

    Never a delete, a paid piece, someone's access, or anything public, whatever the user's words are.
    """
    return (
        step.action in new_name
        and step.action != "vpc.create_firewall_rule"  # It lets somebody in.
        and costs.tier(step.action) in ("free", "low")
        and not costs.removes(step.action)
        and not step.params.get("member")
        and not step.params.get("public")
        and not plan_facts.risks(step.action, step.params)
    )


def no_longer(before: list[PlanStep], plan: Plan, new_name: dict[str, str]) -> list[str]:
    """One line for each step like that which was on the last plan and is not on this one, with how to add it again."""
    def same(a: PlanStep, b: PlanStep) -> bool:
        if a.action != b.action or bool(a.params.get("public")) != bool(b.params.get("public")):
            return False
        return (a.action in new_name and not a.params.get("public")) or _about(a) == _about(b)

    lines = []
    for step in before:
        if may_keep(step, new_name) or any(same(step, other) for other in plan.steps):
            continue
        name, member = _about(step)
        kind = type_name(step.action)
        if costs.removes(step.action):
            what, how = f"deleting `{name}`", f'say "delete {name}"'
        elif member:
            where = f"the {step.params.get('resource_type') or 'thing'} {name}" if step.action == "iam.grant_resource_role" else "my whole project"
            what, how = f"access for {member}", f'say "let {member} use {where}"'
        elif step.params.get("public") or step.action == "storage.set_public_read":
            what, how = f"public access to `{name}`", f'say "make {name} public"'
        elif costs.tier(step.action) == "paid" and step.action in new_name:
            what, how = f"{kind} `{name}`", f'say "{add_phrase(step.action)}"'
        else:
            what, how = f"{kind} `{name}` ({purpose(step.action).lower()})", "ask for it again"
        lines.append(f"No longer in the plan: {what}. To add it again, {how}.")
    return list(dict.fromkeys(lines))


def _about(step: PlanStep) -> tuple[str, str]:
    name = str(step.params.get("resource") or "") or resource_from_step(step.model_dump())
    return name, str(step.params.get("member") or "").partition(":")[2]


def keep_the_rest(plan: Plan, before: list[PlanStep], said: str, new_name: dict[str, str]) -> None:
    """A change of one thing leaves the others as they were, also when the model forgets or renames them.

    What could hurt is not put back. See may_keep. `before` are the steps that were shown and not built. `new_name` says which param names the new piece.
    """
    swaps = re.search(r"\binstead\b", said, re.I) and forgotten(said, [])  # "A queue called finds instead" is another plan.
    if _DETAIL.search(said) and not _LESS.search(said) and not swaps:
        there = [step.action for step in plan.steps]
        for step in before:
            if step.action in there:
                there.remove(step.action)
            elif may_keep(step, new_name):
                plan.steps.append(step.model_copy(deep=True, update={"id": f"kept-{step.id}", "depends_on": [f"kept-{d}" for d in step.depends_on]}))
    if len(before) < 2 or _OTHER_NAME.search(said):  # With one piece there is nothing else to keep.
        return
    typed = said.lower()
    for action in {step.action for step in before}:
        old, now = ([s for s in steps if s.action == action] for steps in (before, plan.steps))
        key = new_name.get(action, "")
        if len(old) != 1 or len(now) != 1 or not old[0].params.get(key) or not now[0].params.get(key):
            continue
        was, is_now = str(old[0].params[key]), str(now[0].params[key])
        added = [w for w in re.findall(r"[a-z]{3,}", is_now.lower()) if w not in was.lower()]
        if was != is_now and not any(w in typed for w in added):
            for step in plan.steps:
                if costs.removes(step.action):
                    continue  # A delete is never pointed at another name.
                step.params = {k: was if v == is_now else v for k, v in step.params.items()}


# --- The region -------------------------------------------------------------------------------------

_A_REGION = re.compile(
    r"(?P<not>\b(?:not|from|than|instead of|leave)\s+(?:in\s+)?)?(?<![\w-])(?P<region>(?:us|europe|asia|australia|northamerica|southamerica|me|africa)-"
    r"(?:north|south|central|east|west|northeast|northwest|southeast|southwest)\d{1,2})(?![\w])", re.I)
_A_PLACE = re.compile(r"\b(?:region|location|zone|move|closer|near|usa?|america|default)\b", re.I)


def typed_region(texts: Iterable[str]) -> str:
    """The last region the user typed in this session."""
    found = [m["region"].lower() for text in texts for m in _A_REGION.finditer(text or "") if not m["not"]]
    return found[-1] if found else ""


def region_to_keep(state: Any, before: Plan | None, latest: str) -> str:
    """The region this session uses, unless this message talks about a place."""
    texts = [*(state.get(sess.EARLIER) or []), str(state.get(sess.ORIGINAL_USER_REQUEST) or ""), *(state.get(sess.CONVERSATION) or [])]
    if _A_PLACE.search(latest) and not typed_region([latest]):
        return ""
    return typed_region(texts) or (before.region if before else "")
