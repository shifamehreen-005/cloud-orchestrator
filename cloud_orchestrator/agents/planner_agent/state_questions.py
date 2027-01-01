"""Spot a question about what is there now, or about who can get in.

Only worker results can answer the first kind, and nothing here can answer the
second. So the planner answers both with fixed lines, never with model text.
`is_general` turns it around: only a general question gets the model's answer.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

STATE, ACCESS = "state", "access"

# How, why and when things happen is a general question.
_GENERAL = re.compile(
    r"\b(?:how|why|when|what does|what is an?|free tier|free trial|google cloud)\b",
    re.I,
)
_CLAUSE = re.compile(r"(?:[^.?!;,\n]|[.?!;](?!\s|$))+[.?!;,\n]?")

_SUBJECT = (
    r"(?:it|that|this|(?:there\s+)?anything|everything|all|they|these|those|we|you|things|(?:my|our|your|the)(?:\s+[\w-]+){1,4}?|[\w]+(?:-[\w]+)+)"
)
_SOON = r"(?:\s+(?:all|now|already|still|yet|really|actually|fully|just|even|being|been|get|got|gotten|set))*"
_IS_NOW = (
    r"(?:ready|done|finished|complete|completed|live|online|up|running|working|deployed|built|created|made|there|deleted|removed|"
    r"gone|active|successful|saved|launched|published|in place|set|(?:on|off)(?=\s*$))(?!\s+(?:up\s+)?(?:with|for)\b)"
)
_DID = (
    r"(?:exists?|work|worked|finish|finished|complete|completed|succeed|succeeded|fail|failed|build|built|make|made|create|"
    r"created|deploy|deployed|delete|deleted|remove|removed|launch|launched|start|started|run|set up|go through)(?!\s+(?:with|for)\b)"
)
_STATE_WORDS = (
    rf"(?:is|are|was|were|isn't|aren't|wasn't)\s+{_SUBJECT}{_SOON}\s+{_IS_NOW}\b",
    rf"(?:if|whether)\s+{_SUBJECT}(?:'s|'re|\s+(?:is|are|was|were)){_SOON}\s+{_IS_NOW}\b",
    rf"(?:does|do|did|didn't|doesn't|has|have|haven't|hasn't)\s+{_SUBJECT}{_SOON}\s+{_DID}\b",
    rf"(?:if|whether)\s+{_SUBJECT}{_SOON}\s+{_DID}\b",
    rf"what(?:'ve|\s+(?:did|have|has))\s+(?:you|we|i){_SOON}\s+{_DID}\b",
    rf"what\s+(?:you|we|i)(?:'ve|\s+have)?{_SOON}\s+(?:built|made|created|deployed|deleted|removed)\b",
    r"what\s+do\s+(?:i|we)\s+have(?:\s+(?:now|so far|already|running|there))*\s*$",
    rf"what(?:'s|\s+is|\s+was|\s+has been|\s+got){_SOON}\s+(?:running|live|built|created|made|there|deployed|deleted|removed|done)\b",
    r"(?:do|did)\s+(?:i|we)\s+(?:still\s+|already\s+)?have\s+(?:an?|any|the|my)\b(?!.*\bto\b)",
    r"what\s+[\w ]{2,30}\s+do\s+(?:i|we)\s+have\s*$",
    r"where(?:'s|\s+is|\s+are)\s+(?:it|my|the)\b",
    r"(?:what's\s+|what is\s+)?(?:the\s+)?(?:current\s+)?status\b",
    r"any (?:progress|updates?|news)\s*$",
    r"(?:list|show)\s+(?:all\s+)?(?:my|the)\s+(?:resources|pieces)\b",
)
_GET_IN = r"(?:see|open|read|view|access|use|edit|change|delete|reach|get (?:in|into|to)|look at|download)"
_PEOPLE = r"(?:any(?:one|body)|every(?:one|body)|some(?:one|body)|people|others|other people|strangers|the public|only i|just me|\S+@\S+|my\s+\w+)"
_ACCESS_WORDS = (
    r"who(?:'s|\s+(?:all\s+)?(?:has|have|had|got|gets|is|are))\b.*\b(?:access|allowed|permissions?)\b",
    rf"who(?:\s+else)?\s+(?:can|could|is able to|may)\s+{_GET_IN}\b",
    rf"(?:is|are)\s+{_SUBJECT}{_SOON}\s+(?:public|private|shared|visible|exposed|open to|secure|locked)\b",
    rf"(?:can|could)\s+{_PEOPLE}\s+{_GET_IN}\b",
    r"(?:does|do|did)\b(?!.*\bneed\b).*\bhave\s+(?:any\s+)?access\b",
)
# The question has to start the sentence. "Give me a page to see if it is working" asks for a page.
_LEAD = (
    r"^\W*(?:(?:so|and|ok|okay|hey|hi|also|but|then|now|please|can you|could you|do you know|tell me|show me|check)\s+)*"
)


_READ = tuple(  # What it asks about, and the words. Access goes first.
    (about, re.compile(rf"{_LEAD}(?:{'|'.join(patterns)})", re.I)) for about, patterns in ((ACCESS, _ACCESS_WORDS), (STATE, _STATE_WORDS))
)


def asked_about(text: str) -> str:
    """STATE, ACCESS or "". Each part of the message is read by itself."""
    found = ""
    for clause in _CLAUSE.findall((text or "").replace("’", "'")):
        if _GENERAL.search(clause):
            continue
        words = clause.rstrip("?!.,; \n")
        about = next((about for about, pattern in _READ if pattern.search(words)), "")
        if about == ACCESS:
            return about
        found = found or about
    return found


# --- General, or about the user's own things --------------------------------
#
# The model's answer is shown for a general question only: what something is, how to do it, which to
# choose, what it costs in general. The list says what is general. Whatever is not on it gets the fixed answer.

_WEIGHED = (
    r"(?:cheap(?:er|est)?|bett?er|best|eas(?:y|ier|iest)|simpl(?:er|est)|fast(?:er|est)?|saf(?:er|est)|expensive|"
    r"free|the same|different)"
)
_NOT_A_THING = (  # "What is running" asks about now. "What is Cloud Run" does not.
    r"(?:in|on|up|at|inside|left|new|wrong|next|missing|broken|down|ok|okay|open|public|private|shared|visible|safe|doing|"
    r"happening|going|running|costing|\w+ed\s*$|everything|everybody|everyone|it|that|this|there|here)"
)
_GENERAL_WORDS = (
    r"what(?:'s|\s+is|\s+are)\s+(?:an?|the (?:difference|best|cheapest|easiest|simplest|safest|fastest|right|free|point|purpose|meaning))\b",
    rf"what(?:'s|\s+is|\s+are)\s+(?!{_NOT_A_THING}\b)[\w./+-]+(?:\s+(?!{_NOT_A_THING}\b)[\w./+-]+){{0,2}}\s*$",
    r"what an?\s+[\w -]{2,30}\s+(?:is|are|does|do|means?|costs?)\s*$",
    r"what (?:does|do)\s+(?:an?\s+|the free tier\s*)?(?:[\w./+-]+\s+){0,3}?(?:mean|do|cost|costs|include|cover|support|stand for|look like)\b",
    r"what does an? [\w -]{2,30} need\b",
    r"what should i know\b",
    r"what (?:do|would|should|can|could) (?:i|you|one) (?:need|use|choose|pick|do|build|make|store|create|add|recommend|suggest|help)\b",
    r"what (?:kinds?|types?|sorts?) of\b",
    r"what happens (?:if|when) (?:i|you|an?)\b",
    rf"which(?:\s+[\w-]+){{0,3}}\s+(?:is|are)\s+(?:the\s+)?{_WEIGHED}\b",
    r"which(?:\s+[\w-]+){0,3}\s+(?:should|would|do|can) (?:i|you) (?:use|choose|pick|need|recommend|suggest|get)\b",
    r"how (?:to|(?:do|can|could|should|would) (?:i|you|one))\b(?!.*\b(?:if|whether|that|what is|what's|which is)\b)",
    r"how (?:does|do|is|are) (?:an?\s+)?[\w./+-]+(?:\s+[\w./+-]+){0,2}\s+(?:work|differ|different|made|built|billed|charged|priced)\b",
    r"how (?:much|many|long|big|often|fast|safe|hard|expensive)\s+(?:[\w-]+\s+)?(?:does|do|would|can|should)\b",
    r"how (?:much|big|fast|safe|hard|expensive|long) (?:is|are) an?\b",
    rf"why (?:is|are)\s+(?:it|they|an?\s+[\w-]+|[\w-]+)\s+(?:called|so\s+{_WEIGHED}|{_WEIGHED})\b",
    r"why (?:would|should|do|does) (?:i|you|an?|google)\b",
    r"why (?:use|not use|choose)\b",
    r"when (?:should|would|do) (?:i|you) (?:use|need|choose|pick|want|pay)\b",
    r"can (?:i|you) (?:also\s+)?(?:store|use|host|run|connect|choose|pick|mix|explain)\b(?!\s+(?:it|this|that)\b)",
    r"(?:do|will|would) i (?:need|have) (?:an?|to (?:pay|use|have|know|install|choose|pick|code))\b",
    r"should i (?:use|choose|pick|get|make)\b",
    r"is there (?:an?|any)\s+(?:free|cheaper|better|easier|simpler|safer|way to|limit|difference|trial)\b",
    rf"(?:is|are)\s+(?:it|an?\s+[\w -]{{2,30}}?|[\w-]+(?:\s+[\w-]+)?)\s+(?:set up for free|(?:more |too |very |really )?{_WEIGHED})\s*(?:$|than\b|for an?\b|to use\b)",
    r"(?:does|do) (?:it|an?\s+[\w -]{2,30}?) (?:work with|cost|need|support|come with|include)\b",
    r"(?:does|do|is|can) google(?: cloud)? (?:offer|charge|have|give|let|support|free|expensive|cheap)\b(?!\s+(?:it|this|that)\b)",
    r"(?:explain|define|compare|recommend|describe an?|(?:the )?difference between)\s+\S",
    r"(?:more )?about (?:an?|google|cloud|buckets|databases|servers|queues|secrets|bigquery|firestore|kubernetes|pub/?sub|docker)\b",
    r"(?:help me understand|teach me)\b",
    r"more\s*$",
)
_THINGS = (
    r"(?:buckets?|servers?|sites?|websites?|pages?|databases?|db|apps?|vms?|machines?|photos?|files?|secrets?|passwords?|plan|"
    r"topics?|queues?|services?|users?|accounts?|projects?|links?|address|build|things?|whole)"
)
# About the user's own things, other people, now, or what happened.
_YOURS = re.compile(
    r"\S+@\S+|(?<![\w'-])(?:my|mine|our|ours|your|yours|his|her|hers|their|theirs|he|she|him|they(?! called)|them|we|us|"
    r"did|didn't|has|hasn't|had|was|wasn't|were|weren't|happened|already|yet|now|still|so far|today|yesterday|earlier|just|"
    r"do i have(?! to)|have (?:you|we|they|i)|\w+'ve|who|who's|whose|are there|there are|exists?|spent|spending|owe|"
    r"strangers?|people|others|everything|(?:any|every|no)(?:one|body)|friends?|boss|team|"
    rf"(?:this|that|these|those)\s+[\w-]+|the\s+(?:[\w-]+\s+)?{_THINGS})(?![\w'-])"
)
_IT_NOW = re.compile(r"(?<![\w'-])(?:is|does|can|will|are|isn't) (?:it|that|this)(?![\w'-])|(?<![\w'-])(?:it's|that's|it is|that is)(?![\w'-])")
_IT_IS_FINE = re.compile(  # "It" is the thing that was just explained, or a price.
    rf"(?:how (?:to|(?:do|can|could|should|would) (?:i|you|one))\b|how does it work\s*$|what does it (?:do|mean|cost)\b|how much (?:does|is|would) it|"
    rf"why is it called\b|is it (?:set up for free|(?:more |too |very |really )?(?:expensive|cheap|free))\s*$|does it (?:cost|work with)\b)"
)
_FILLER = re.compile(
    r"\W*(?:hi|hello|hey|please|thanks|thank you|ok|okay|"
    r"(?:i|we)(?:'m| am| want| need|'d like| would like)\b.*)?\W*"
)
_NEXT_QUESTION = (
    r"(?:is|isn't|are|was|were|does|did|do|can|could|has|have|who|what|when|where|how|why|which)"
)
_PARTS = re.compile(rf"[.?!;:]+(?:\s+|$)|\n+|\s*,\s*(?={_NEXT_QUESTION}\b)|,?\s+(?:and|but|or|so)\s+(?={_NEXT_QUESTION}\b)")
_ABOUT_ACCESS = re.compile(
    r"\b(?:access\w*|permi\w+|allow\w*|who|see|sees|seen|look|get in|gets in|log ?in|open|public|private|shared?|visible|strangers?|"
    r"safe|secure|(?:any|every|no)(?:one|body)|people|friends?)\b|@"
)
_ASKS = re.compile(
    r"(?:is|isn't|are|aren't|was|were|did|didn't|does|has|have|who|who's|whose|where|when|what's|what is|what are|what did|"
    r"how is|how are|why|which|everything|so|can (?:any|every|some)(?:one|body)|can (?:strangers|people|others))\b"
)
_LEAD_IN = re.compile(_LEAD, re.I)


_LONG = 600  # A longer message is not one plain question.


def _plain(text: str) -> str:
    """Lower case, without accents, with a straight apostrophe."""
    apart = unicodedata.normalize("NFKD", text.replace("’", "'"))
    return "".join(c for c in apart if not unicodedata.combining(c)).lower()


def _after_lead(part: str) -> str:
    return part[_LEAD_IN.match(part).end():].strip(" ,\"'")


_IS_GENERAL = re.compile("|".join(f"(?:{p})" for p in _GENERAL_WORDS))


def is_general(text: str, names: Iterable[str] = ()) -> bool:
    """True only when every part of the message is a general question. `names` are the names from this chat."""
    whole = re.sub(r"[ \t]+", " ", _plain(text or ""))
    if len(whole) > _LONG:
        return False
    if any(re.search(rf"(?<![\w-]){re.escape(_plain(name))}(?![\w-])", whole) for name in names if name):
        return False
    general = False
    for part in _PARTS.split(whole):
        part = part.strip()
        words = _after_lead(part)
        if _YOURS.search(part):
            return False
        if _IS_GENERAL.match(words):
            if _IT_NOW.search(words) and not _IT_IS_FINE.match(words):
                return False
            general = True
        elif not _FILLER.fullmatch(part):
            return False
    return general


def read(text: str, names: Iterable[str] = ()) -> str:
    """What the fixed answer is about: STATE, ACCESS, or "" for a general question."""
    about = asked_about(text)
    if about or is_general(text, names):
        return about
    return ACCESS if _ABOUT_ACCESS.search(_plain(text or "")) else STATE


_STARTS = re.compile(r"(?:what|how|which|when|why|is|are|do|does|will|can)\b")


def sounds_like_one(text: str) -> bool:
    """A question, also when it is typed without a question mark."""
    return "?" in (text or "") or bool(_STARTS.match(_after_lead(_plain(text or "").strip())))


def is_question(text: str) -> bool:
    """True for a question, not a request to build something such as "can you make a page?"."""
    return "?" in (text or "") and bool(_ASKS.match(_after_lead(_plain(text).strip())))
