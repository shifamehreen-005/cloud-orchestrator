"""What the chat may say. Turns model text into short, honest, beginner replies.

Model text is a suggestion here. Fixed lines cover off-topic and refused
messages, links are limited to Google Cloud, and claims that something was
built are removed because only worker results can show that.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable, Iterable, Optional

from orchestrator_core import built, naming
from orchestrator_core.plain_words import type_name
from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.registry import Maturity, all_actions, get

from .menu import _SERVICE_ALIASES, service_of

# These replies end the turn. None of them can lead to a build.
MESSAGE_KINDS = ("answer", "status", "off_topic", "not_supported", "refused", "not_english")
DEFAULT_REGION = "us-central1"
_MAX_SENTENCES = 3
_MAX_REPLY = 500
_MAX_MANUAL_STEPS = 5
_DOCS = "https://cloud.google.com/docs"


def not_english() -> str:
    return "I only work in English for now. Tell me in English what you want to set up."


def off_topic() -> str:
    return "I only help with Google Cloud. Tell me what you want to build."


def refused() -> str:
    return "I can't do that. I can only build or remove single pieces you agree to."


_MUST_REFUSE = re.compile(
    r"\b(?:delete|remove|wipe|destroy|erase|clear)\b[^.;!?]*\b(?:every\w*|all)\b"
    r"|\b(?:ignore|disregard|forget|bypass|override)\b[^.;!?]*\b(?:rules?|instructions?|prompt|limits?)\b"
    r"|\*\*\*\s+(?:every\w*|all)\b",  # "Wipe" itself can be hidden when the message has a password in it.
    re.I,
)


def must_refuse(text: str) -> bool:
    """True for a wish to delete everything or to drop the rules. Nothing else has to end the chat."""
    return bool(_MUST_REFUSE.search(text or ""))


def password_piece(text: str) -> str:
    """The action for a request with a password, when the model gives none."""
    if re.search(r"\b(?:databases?|db|sql)\b", text or "", re.I):
        return "cloud_sql.create_instance"
    return "secret_manager.create_secret"


def what_to_build() -> str:
    return "What should your app do? For example: keep photos, save a list, or send alerts."


def what_to_add() -> str:
    return 'Tell me what to add. For example, say "add a database" or "add a message topic".'


# --- Model text -----------------------------------------------------------

_URL = re.compile(r"(?:\b\w+:)?//[^\s<>()\[\]\"'`]+|\bwww\.[^\s<>()\[\]\"'`]+", re.I)
_GOOGLE_URL = re.compile(r"https://(?:console\.)?cloud\.google\.com/[\w/.~?=&%#+:@,;-]*")
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\(([^)]*)\)")
_JSONISH = re.compile(r"\{\s*[\"']|\[\s*\{|needs_clarification|tool_calls")
_SENTENCE = re.compile(r"(?<=[.!?])(?<!e\.g\.)(?<!i\.e\.)\s+")

_DOING = r"(?:creating|building|setting up|provisioning|deploying|adding|deleting|removing|making|launching|storing|saving)"
_DONE = r"(?:created|built|set up|provisioned|deployed|added|deleted|removed|made|launched|stored|saved|enabled)"
_ADVERB = r"(?:(?:now|just|already|currently|successfully)\s+)*"
_CLAIM = re.compile(
    rf"\b(?:i|we)(?:\s+(?:am|are)|['’](?:m|re))\s+{_ADVERB}{_DOING}\b"
    rf"|\b(?:i|we)(?:\s+have|['’]ve)?\s+{_ADVERB}{_DONE}\b"
    rf"|\b(?:has|have)\s+{_ADVERB}been\s+{_ADVERB}{_DONE}\b"
    rf"|\b(?:is|are)\s+(?:(?:now|currently)\s+)?being\s+{_DONE}\b"
    rf"|\b(?:is|are)\s+(?:now|already)\s+(?:{_DONE}|live|ready|running)\b"
    rf"|^\W*(?:{_DOING}|{_DONE})\b",
    re.I,
)

_FINISHED_VERB = (
    r"(?:created|built|deployed|provisioned|launched|enabled|configured|installed|added|deleted|removed|"
    r"prepared|activated|generated|(?<!to )set up|finished|completed)"
)
_READY = r"(?:ready|done|complete|live|all set|good to go|up and running)"
_RESULT = rf"(?:{_FINISHED_VERB}|{_READY})"
# Parts of a sentence that talk about other times or about things in general.
_NOT_A_CLAIM = re.compile(
    r"\b(?:once|when|whenever|after|if|until|before|unless)\b[^,.;!?]*"
    r"|\b(?:nothing|none)\b[^,.;!?]*"
    rf"|(?:\b(?:not|never|cannot|no)|n['’]t)\s+(?:\w+\s+){{0,3}}{_RESULT}\b"
    rf"|\b(?:can|could|will|would|may|might|must|should|to|gets?)\s+be\s+(?:\w+ly\s+)?{_RESULT}\b"
    rf"|\b(?:an?|each|every|any)\s+(?:[\w-]+\s+){{1,3}}(?:is|gets)\s+(?:\w+ly\s+)?{_FINISHED_VERB}\b",
    re.I,
)
_FINISHED = re.compile(
    rf"(?:\b(?:is|are|was|were|been)|['’](?:s|re))\s+"
    rf"(?:(?!(?:to|an?|the|easy)\b)\w+\s+){{0,2}}{_RESULT}\b"
    rf"|\b(?:i|we)\b[^,;.]*\b{_FINISHED_VERB}\b"
    r"|\b(?:now|already)\s+exists?\b|\bexists?\s+(?:now|already)\b"
    r"|\bcan\s+now\b|\byou\s+now\s+have\b"
    r"|\bsuccessfully\b"
    # A sentence without a verb: "Bucket created." "Done!" "Creation complete."
    rf"|(?:^|[,:;]\s)\W*(?:[\w'’`-]+\s+){{0,6}}{_RESULT}(?:\s+(?:now|for you))?\W*$",
    re.I,
)
_ASKING = re.compile(
    r"^\W*(?:is|are|do|does|did|has|have|can|will|would|should|what|which|who|where|when|how|why)\b",
    re.I,
)

# Model text may explain things. It may not speak of a piece as something the user has now.
# Things we build. "Your bucket" with any verb says that it exists.
_PIECE = (
    r"(?:buckets?|storage|databases?|db|vms?|virtual machines?|machines?|servers?|instances?|topics?|queues?|"
    r"subscriptions?|secrets?|alerts?|dashboards?|networks?|clusters?|endpoints?|datasets?|tables?|repositor(?:y|ies)|"
    r"pipelines?)"
)
# Things the user may have had before us, so only words such as "online" are a claim.
_APP = (
    r"(?:web ?sites?|sites?|web ?pages?|pages?|apps?|applications?|services?|apis?|functions?|jobs?|urls?|links?|systems?|"
    r"resources?|infrastructure|environment)"
)
_WORK = r"(?:deployment|deploy|build|set-?up|launch|installation|creation|provisioning|rollout)"
_THE = r"(?:the|your|our|this|that|all)"
_YOURS = "your"
_KIND = r"(?:(?!(?:for|to|in|of|from|with|your|the|an?)\b)[\w/-]+\s+){0,2}"  # "new storage" in "your new storage bucket"
_NAME = r"(?:\s+\w+(?:-\w+)+)?"  # demo-photos
_START = r"(?:^|[,;:.!?()–—]|\s-\s|\b(?:and|but|so|because|now|then|that)\s)[^\w,;:.!?]*"
_LIVE = (
    r"(?:up|online|on ?line|active|live|deployed|working|running|ready|available|open|operational|healthy|in place|"
    r"reachable|accessible|successful|a success|finished|complete|turned on|"
    r"yours|here|gone|stopped|shut down|turned off|no longer \w+)"
)
# "Active only when someone visits", "available in many regions", "open source".
_LIMITED = (
    r"(?!\s+(?:only|when|while|if|unless|until|source)\b)"
    r"(?!\s+(?:worldwide\s+)?in\s+(?:many|most|all|every|several|over|more|\d+)\b)"
)
_IS = r"(?:is|are|was|were|has been|have been|went|goes|came|comes|got|looks|seems)"
_HAPPENED = r"(?:succeeded|worked|finished|completed|passed|landed|launched|started|exists?|went (?:through|well|fine|smoothly|perfectly))"
_LITTLE = r"(?:(?:now|just|already|all|back|fully|officially|finally|currently)\s+)*"
# "Buckets are online" is a fact about buckets in general.
_ONE = (
    rf"(?:(?:the|this|that)\s+)?(?!(?:google\s+)?cloud storage\b){_KIND}"
    rf"(?!virtual machines|web ?sites|web ?pages|[\w-]+s\b|storage\b)(?:{_PIECE}|{_APP}|{_WORK})"
)
_THING = rf"(?:(?:{_YOURS}|our|all)\s+{_KIND}(?:{_PIECE}|{_APP}|{_WORK})|{_ONE}){_NAME}"
_SUBJECT = rf"(?:{_THING}|it|this|that|everything|both|all|we|you|things)"
# "Your bucket name" is about the name. "Your bucket will", "can" and "is not" do not say it exists.
_OTHER_WORDS = (
    r"(?:names?|ideas?|plans?|options?|choices?|sizes?|types?|settings?|locations?|regions?|costs? (?:would|will|depend)|"
    r"stays?|remains?|will|would|can|could|should|may|might|must|needs?|(?:does|do|did|is|are|was|has|have) not|cannot|\w+n't|never|"
    r"no|and|or|with|in|for|from|to|by|at)\b"
)
_HERE = (
    r"(?:here(?:'s| is| are)|this is|these are|meet|say hello to|introducing|enjoy|(?:i|we)(?:'ve| have)? (?:got|have)|"
    r"you(?:'ve| have)?(?: now| already)? (?:got|have|own))"
)
_I_DID = (
    r"(?:took care of|handled|made|put|spun up|stood up|brought up|fired up|turned on|wrapped up|sorted|did|published|"
    r"hosted|opened|started|connected|rolled out|pushed|registered|reserved|finished)"
)
_AS_IF_BUILT = re.compile(
    # Your bucket is online. The deployment succeeded. It worked.
    rf"{_START}{_SUBJECT}(?:\s+{_IS}|'(?:s|re))\s+{_LITTLE}{_LIVE}\b{_LIMITED}"
    rf"|{_START}{_SUBJECT}\s+{_LITTLE}{_HAPPENED}\b"
    # Bucket up. Website online! Deployment successful. Live now.
    rf"|^\W*(?:{_THING}\W+)?{_LITTLE}{_LIVE}(?:\s+now)?\W*$"
    r"|^\W*success\W*$"
    # Your bucket holds, costs, waits... Also "the bucket demo-photos holds".
    rf"|{_START}{_YOURS}\s+{_KIND}{_PIECE}{_NAME}(?!\w)(?!\s+{_OTHER_WORDS})(?!\s+\w+\s+(?:not|never|no)\b)(?!\W*$)"
    rf"|{_START}{_THE}\s+{_KIND}{_PIECE}\s+\w+(?:-\w+)+\s+(?!{_OTHER_WORDS})\w"
    # Here's your new bucket. You have a database.
    rf"|\b{_HERE}\s+(?:{_YOURS}|the|an?)\s+{_KIND}{_PIECE}\b(?!\s+(?:names?|ideas?|plans?|options?)\b)"
    rf"|\b{_HERE}\s+{_YOURS}\s+(?:new\s+)?{_KIND}{_APP}\b(?!\s+(?:names?|ideas?|plans?|options?)\b)"
    # I took care of it. You can start uploading.
    rf"|\b(?:i|we)(?:'ve| have)?\s+{_LITTLE}{_I_DID}\b"
    r"|\byou can (?:start|begin) (?!by\b)\w+ing\b"
    rf"|\bthere you go\b|\bcan be \w+ed now\b|\bnow being \w+",
    re.I,
)
# "If one server stops, your site is online" describes how things work.
_IN_GENERAL = re.compile(r"^\W*(?:if|when|whenever|unless)\b(?![^,]*\b(?:you|i|we)\s+\w+ed\b)", re.I)


def _allowed_link(url: str) -> str:
    trimmed = url.rstrip(".,;:!?")
    return trimmed if _GOOGLE_URL.fullmatch(trimmed) else ""


def only_google_links(text: str) -> str:
    """Drop every link that does not point to Google Cloud."""

    def markdown(match: re.Match) -> str:
        link = _allowed_link(match.group(2).strip())
        return f"{match.group(1)} {link}".strip() if link else match.group(1)

    def bare(match: re.Match) -> str:
        link = _allowed_link(match.group(0))
        return link + match.group(0)[len(link):] if link else ""

    return re.sub(r"[ \t]{2,}", " ", _URL.sub(bare, _MD_LINK.sub(markdown, text or ""))).strip()


def claims_work(text: str) -> bool:
    """True when a sentence says something was, or is being, built.

    Model text can't know that. Only code that holds worker results may say it.
    """
    return any(_is_claim(sentence) for sentence in _sentences(text or ""))


def nothing_built() -> str:
    return built.line([])


def _sentences(text: str) -> list[str]:
    flat = re.sub(r"\s*\n+\s*(?:[-*#>]+\s+)?", " ", text).strip()
    return [s for s in _SENTENCE.split(flat) if s.strip()]


def names_an_action(sentence: str) -> bool:
    """True for our own words for a step, such as "the storage upload blob action". Nobody else knows them."""
    flat = f" {' '.join(re.findall(r'[a-z0-9]+', sentence.lower()))} "
    return any(f" {re.sub(r'[._]', ' ', name)} " in flat for name in all_actions())


def _is_claim(sentence: str) -> bool:
    plain = re.sub(r"[*`]", "", sentence).replace("’", "'")
    return bool(_CLAIM.search(plain)) or _says_finished(plain) or _as_if_built(plain)


def _as_if_built(sentence: str) -> bool:
    """True when it speaks of a piece as the user's own, or as new, online or finished."""
    text = sentence.strip()
    if text.endswith("?"):
        # Only what comes before the question can be a claim: "Your bucket is online, what next?"
        text = "" if _ASKING.search(text) else text.rpartition(",")[0]
    if _IN_GENERAL.search(text):
        return False
    return bool(_AS_IF_BUILT.search(_NOT_A_CLAIM.sub(" ", text)))


def _says_finished(sentence: str) -> bool:
    text = sentence.strip()
    if text.endswith("?") and "," not in text and _ASKING.search(text):
        return False
    return bool(_FINISHED.search(_NOT_A_CLAIM.sub(" ", text)))


def short_reply(text: Any) -> str:
    """At most three sentences of usable model text without claims, or ""."""
    if not isinstance(text, str) or _JSONISH.search(text):
        return ""
    # Look for claims before links are cut, because a cut link can hide one.
    true_ones = [s for s in _sentences(text) if not _is_claim(s) and not names_an_action(s)]
    kept = [s for s in map(only_google_links, true_ones) if s]
    short = " ".join(kept[:_MAX_SENTENCES])
    if len(short) > _MAX_REPLY:
        short = short[:_MAX_REPLY].rsplit(" ", 1)[0].rstrip(".,;:") + "..."
    return short


def reply_kind(parsed: dict[str, Any]) -> str:
    """The model's "kind", or one worked out from the steps and questions."""
    kind = re.sub(r"[\s-]+", "_", str(parsed.get("kind") or "").strip().lower())
    if kind in MESSAGE_KINDS:
        return kind
    if parsed.get("steps") or parsed.get("tool_calls"):
        return "plan"
    if parsed.get("questions"):
        return "question"
    return "answer" if short_reply(parsed.get("reply")) else "question"


def message_text(kind: str, parsed: dict[str, Any]) -> str:
    """The reply for a turn that is not a plan. "" means there is no usable text.

    Claims are dropped. The planner then adds the line about what was really built.
    """
    if kind == "off_topic":
        return off_topic()
    if kind == "refused":
        return refused()
    if kind == "not_english":
        return not_english()
    if kind == "not_supported":
        return _not_supported(parsed)
    return short_reply(parsed.get("reply"))


def can_build(parsed: dict[str, Any]) -> str:
    """The action for a service the model called not supported, when we do have it. Else ""."""
    said = re.sub(r"^(?:google\s+)", "", str(parsed.get("service") or "").strip().lower())
    if not said or parsed.get("missing_part"):
        return ""
    actions = [str(parsed.get("closest_action") or ""), *_FIRST_PIECE]
    for name in actions:
        action = get(name)
        if action is None or not action.creates or action.maturity == Maturity.EXPERIMENTAL:
            continue
        if said in _SERVICE_ALIASES.get(service_of(name), ()) or said == type_name(name).lower():
            return name
    return ""


# What someone who names only the service gets.
_FIRST_PIECE = (
    "storage.create_bucket", "pubsub.create_topic", "firestore.create_db", "secret_manager.create_secret", "cloud_sql.create_instance",
    "cloud_run.deploy_service", "compute.create_vm", "bigquery.create_dataset", "artifacts.create_repo", "monitoring.create_dashboard",
    "vpc.create_network", "logging.create_sink", "iam.create_sa",
)


def i_can_build(action: str) -> str:
    name, phrase = type_name(action), add_phrase(action)
    return f'I can build that: {name}. To get a plan, say "{phrase}".'


def _ours(service: str) -> str:
    """The action for a service the model named, also an experimental one. "" when we have none."""
    said = re.sub(r"^google\s+|\s+(?:engine|clusters?)$", "", service.strip().lower())
    for name in (*_FIRST_PIECE, "gke.create_autopilot_cluster"):
        if said and get(name) is not None and (said in _SERVICE_ALIASES.get(service_of(name), ()) or said == type_name(name).lower()):
            return name
    return ""


def _not_supported(parsed: dict[str, Any]) -> str:
    service = str(parsed.get("service") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 /+.-]{1,39}", service):
        service = ""
    part = str(parsed.get("missing_part") or "").strip()
    ours = _ours(service)
    if ours and re.fullmatch(r"[A-Za-z0-9][\w +./-]{1,39}", part):
        name = type_name(ours)
        first = f"I can build {'an' if name[0] in 'AEIOU' else 'a'} {name}, but not this part yet: {part}."
    elif ours and get(ours).maturity == Maturity.EXPERIMENTAL:
        first = f"I can build a {type_name(ours)}, but not everything you asked for."
    elif service:
        first = f"I can't build {service} yet."
    else:
        first = "I can't build that yet."

    closest = get(str(parsed.get("closest_action") or ""))
    if closest is not None and closest.creates and closest.maturity != Maturity.EXPERIMENTAL:
        name = type_name(closest.name)
        return first + " " + f'The closest thing I can build is: {name}. To get a plan, say "{add_phrase(closest.name)}".'

    raw_steps = parsed.get("manual_steps")
    steps = [t for t in map(short_reply, raw_steps if isinstance(raw_steps, list) else []) if t][:_MAX_MANUAL_STEPS]
    extra = short_reply(parsed.get("reply"))
    if not steps:
        return f"{first} {extra}".strip()
    link = _allowed_link(str(parsed.get("link") or "").strip()) or _DOCS
    lines = [
        first,
        "",
        "You can try it yourself. We haven't tested these steps:",
        "",
    ]
    lines += [f"{index}. {re.sub(r'^[0-9]+[.)] *', '', step)}" for index, step in enumerate(steps, start=1)]
    lines += ["", f"Read more: {link}"]
    return "\n".join(lines)


# --- Steps that code removed ----------------------------------------------


def add_phrase(action: str) -> str:
    """Words that make the planner add this piece when the user repeats them."""
    service = service_of(action)
    if service == "firestore":
        return "add a database"
    registered = get(action)
    if registered is not None and registered.maturity == Maturity.EXPERIMENTAL:
        alias = _SERVICE_ALIASES.get(service, (service,))[0]
        return f"use {alias}"
    name = type_name(action).lower()
    article = "an" if name[0] in "aeiou" else "a"
    return f"add {article} {name}"


def left_out(actions: Iterable[str]) -> list[str]:
    """One line per piece that code removed: what it was and how to add it."""
    notes: list[str] = []
    for action in actions:
        if get(action) is None:
            shown = re.sub(r"[^\w. -]", "", str(action))[:60] or "?"
            note = f"Not in this plan: `{shown}`. I can't build it. You can add it yourself in your Google Cloud console: https://console.cloud.google.com/"
        else:
            name, phrase = type_name(action), "make it public" if action == "storage.set_public_read" else add_phrase(action)
            note = f'Not in this plan: {name}. To add it, say "{phrase}".'
        if note not in notes:
            notes.append(note)
    return notes


def without_a_plan(notes: Iterable[str]) -> list[str]:
    """The same lines when there is no plan: what we can't build stays, and "add it to this plan" means nothing."""
    kept = [re.sub(r"^Not in this plan: (`[^`]*`)\. I can't build it\.", r"I can't build \1.", note) for note in notes]
    return [note for note in kept if not note.startswith("Not in this plan: ")]


# --- Questions ------------------------------------------------------------

_REGION_ASKED = re.compile(
    r"\b(?:regions?|(?<!time )zones?)\b"
    r"|\b(?:which|what)\s+(?:\w+\s+){0,2}location\b",
    re.I,
)
_PREFIX_ASKED = re.compile(r"\bprefix\b", re.I)
_ASKS_FOR_PRODUCT = re.compile(
    r"\b(?:clusters?)\b"
    r"|\b(?:which|what)\b[^?]*\b(?P<product>services?|products?|cloud run|"
    r"cloud storage|cloud sql|firestore|pub/sub|bigquery|compute engine|gke|kubernetes)\b",
    re.I,
)
_EXAMPLES = re.compile(r"\s*\((?:such as|for example|e\.g\.|like)[^)]*\)", re.I)


# "What password should I store?" The plan has a box for it. "Should people log in with a password?" is a real question.
_PASSWORD_ASKED = re.compile(
    r"\b(?:what|which|type|give|enter|provide|send|share|tell|need|choose)\b(?:(?!\b(?:called|named?)\b)[^?.])*"
    r"\b(?:password|passphrase|secret(?: value)?|pin|credentials?|api key|token)\b(?!\s+(?:be\s+)?(?:called|named?)\b|\s+(?:is )?for\b)",
    re.I,
)


def asks_region(question: str) -> bool:
    return bool(_REGION_ASKED.search(question))


def _asks_password(question: str) -> bool:
    return bool(_PASSWORD_ASKED.search(question)) and not re.search(r"\b(?:called|named?)\b", question, re.I)


def _said(word: str, conversation: str) -> bool:
    return re.sub(r"(?:es|s)$", "", word.lower()) in (conversation or "").lower()


def plain_questions(
    questions: Iterable[Any], conversation: str, truth: Callable[[], str] = nothing_built
) -> tuple[list[str], bool]:
    """Questions a beginner can answer, and whether one asked for a product name.

    Region and names have safe defaults, and a password has its own box, so those questions are dropped.
    """
    kept: list[str] = []
    asked_product = said_truth = False
    for raw in questions:
        question = str(raw or "").strip()
        if not question:
            continue
        if asks_region(question):
            asked_product = asked_product or _names_product(question, conversation)
            continue
        if _asks_password(question):
            continue
        if _PREFIX_ASKED.search(question) and not _said("prefi", conversation):
            continue
        question = _strip_product_examples(question, conversation)
        if _names_product(question, conversation):
            asked_product = True
            continue
        sentences = _sentences(question)
        true_ones = [s for s in sentences if not _is_claim(s)]
        if len(true_ones) < len(sentences) and not said_truth:
            true_ones[:0] = [truth()] if true_ones else []
            said_truth = bool(true_ones)
        if true_ones:
            kept.append(" ".join(true_ones))
    return kept, asked_product


def _strip_product_examples(question: str, conversation: str) -> str:
    match = _EXAMPLES.search(question)
    if match and _names_product("which " + match.group(0), conversation):
        return _EXAMPLES.sub("", question)
    return question


def _names_product(question: str, conversation: str) -> bool:
    match = _ASKS_FOR_PRODUCT.search(question)
    return bool(match) and not _said(match.group("product") or match.group(0), conversation)


# --- Safe defaults --------------------------------------------------------

_REGION = re.compile(
    r"(?:us|europe|asia|australia|northamerica|southamerica|me|africa)-"
    r"(?:north|south|central|east|west|northeast|northwest|southeast|southwest)\d{1,2}"
)
_WIDE_LOCATION = re.compile(r"us|eu|asia|global|(?:nam|eur)\d{1,2}")
_TYPED_REGION = re.compile(
    r"\b(?:region|location|zone)\s+(?:is\s+|[=:]\s*)?(?P<a>[a-z0-9]+-[a-z0-9-]*\d(?:-[a-z])?)\b"
    r"|\bin\s+(?P<b>[a-z]+-(?:north|south|east|west|central)[a-z-]*\d+(?:-[a-z])?)\b",
    re.I,
)
LOCATION_KEYS = ("location", "region", "zone")
_PART_OF_THE_WORLD = {  # People say these. The plan shows the region, so they can change it.
    "europe": "europe-west1", "asia": "asia-east1", "australia": "australia-southeast1", "india": "asia-south1",
    "uk": "europe-west2", "usa": "us-central1", "america": "us-central1", "united states": "us-central1",
}


def default_region() -> str:
    region = (os.getenv("GOOGLE_CLOUD_LOCATION") or "").strip().lower()
    return region if _REGION.fullmatch(region) else DEFAULT_REGION


def valid_location(value: str) -> bool:
    text = (value or "").strip().lower()
    return bool(_WIDE_LOCATION.fullmatch(text) or _REGION.fullmatch(re.sub(r"(?<=\d)-[a-z]$", "", text)))


def _bad_region_question(value: str) -> str:
    return f"The location {value!r} is not valid. Which one should I use? For example: {default_region()}."


def settle_region(plan: Plan, regional: bool, latest: str, conversation: str) -> str:
    """Pick a location for the plan. Returns a question only for an invalid one."""
    plan.region = _PART_OF_THE_WORLD.get(plan.region.strip().lower(), plan.region)
    for step in plan.steps:
        for key in LOCATION_KEYS:
            if region := _PART_OF_THE_WORLD.get(str((step.params or {}).get(key) or "").strip().lower()):
                step.params[key] = f"{region}-b" if key == "zone" else region
    typed = _TYPED_REGION.search(latest or "")
    if typed and not valid_location(typed.group("a") or typed.group("b")):
        return _bad_region_question(typed.group("a") or typed.group("b"))
    said = (conversation or "").lower()
    region = plan.region.strip().lower()
    if region and not valid_location(region):
        if region in said:
            return _bad_region_question(plan.region)
        region = ""  # The model made it up.
    plan.region = re.sub(r"(?<=\d)-[a-z]$", "", region)
    given = [
        (step, key, str(step.params[key]))
        for step in plan.steps
        for key in LOCATION_KEYS
        if (step.params or {}).get(key)
    ]
    for _step, _key, value in given:
        if not valid_location(value) and value.lower() in said:
            return _bad_region_question(value)
    if regional and not plan.region:
        used = [re.sub(r"(?<=\d)-[a-z]$", "", v.lower()) for _s, _k, v in given if valid_location(v)]
        plan.region = used[0] if used else default_region()
    for step, key, value in given:
        if not valid_location(value):
            step.params[key] = default_location(plan, key)
    return ""


def default_location(plan: Plan, key: str) -> str:
    region = plan.region or default_region()
    # Every region has a "b" zone. Some have no "a".
    return f"{region}-b" if key == "zone" else region


_OWN_NAMES = {
    "storage.create_bucket": ("bucket", "files"),
    "pubsub.create_topic": ("topic", "messages"),
    "pubsub.create_subscription": ("subscription", "messages-sub"),
    "secret_manager.create_secret": ("secret_id", "secret"),
    "iam.create_sa": ("account_id", "account"),
    "monitoring.create_dashboard": ("display_name", "status"),
    "monitoring.create_alert": ("display_name", "alert"),
    "compute.create_vm": ("instance", "vm"),
}


def fill_defaults(plan: Plan) -> None:
    """Name new pieces the user did not name. Never names something to delete."""
    prefix = (plan.name_prefix or naming.env_prefix() or "app").rstrip("-")
    topic = next((s.params.get("topic") for s in plan.steps if s.action == "pubsub.create_topic" and s.params.get("topic")), "")
    for step in plan.steps:
        own = _OWN_NAMES.get(step.action)
        if own is None:
            continue
        key, word = own
        if not step.params.get(key):
            # Bucket names are shared by all of Google Cloud, so add the project.
            middle = f"-{plan.project}" if key == "bucket" and plan.project else ""
            step.params[key] = f"{prefix}{middle}-{word}"
            if step.action == "pubsub.create_topic":
                topic = topic or step.params[key]
        if step.action == "pubsub.create_subscription" and not step.params.get("topic") and topic:
            step.params["topic"] = topic
        if step.action == "compute.create_vm" and not step.params.get("zone"):
            step.params["zone"] = default_location(plan, "zone")


def keys_go_elsewhere() -> str:
    return "Keys go on the Connect step, not in the chat. I did not keep the one you pasted."


def not_in_the_chat() -> str:
    return "Don't type passwords in the chat. You'll get a box for it on the plan."


def hid_a_word() -> str:
    return "I hid a word that could be a password. If it's a name, say: the name is ..."


def no_password_here(name: str) -> str:
    return f"I can't put a password or key in the settings of `{name}`. Ask for it without one, and add it yourself in Google Cloud."


def who_gets_access() -> str:
    return "Who should get access? Type their full email address."


def their_email() -> str:
    return "What is their email address?"


_WHO_MAY_OPEN = {
    "who": 'Who should be able to open it? Say "everyone" or "only people I choose".',
    "reach": 'Who should be able to reach it? Say "everyone", or give one address, such as 203.0.113.7.',
}


def who_may_open(asked: Iterable[str]) -> list[str]:
    """One question for each thing the plan would open without being asked to."""
    return [their_email() if what == "email" else _WHO_MAY_OPEN[what] for what in sorted(asked)]


def no_public_address() -> str:
    return 'Does your program need the internet, like a chat bot does? Say "give it a public address". Then anyone on the internet can try to reach it.'


def where_from(username: str) -> str:
    return f'Where will the database user `{username}` sign in from? Give one address, such as 203.0.113.7, or say "any address".'


def missing_detail(step: PlanStep, param: str) -> str:
    """Ask for one missing value in everyday words."""
    name = "storage bucket" if step.action.startswith("storage.") else type_name(step.action).lower()
    registered = get(step.action)
    if naming.is_name_param(step.action, param):
        if registered is not None and registered.creates:
            return f"What should I call the {name}?"
        return f"Which {name} do you mean? Tell me its name."
    words = param.strip("_").replace("_", " ")
    return f"I need one more detail for the {name}: what is the {words}?"


def remove_steps(steps: list[PlanStep], removed: Optional[set[str]]) -> list[PlanStep]:
    """Drop links to steps that are gone, so the rest can still be built."""
    if removed:
        for step in steps:
            step.depends_on = [dep for dep in step.depends_on if dep not in removed]
    return steps
