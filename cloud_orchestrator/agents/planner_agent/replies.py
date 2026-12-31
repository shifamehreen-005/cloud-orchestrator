"""What the chat may say. Turns model text into short, honest, beginner replies.

Model text is a suggestion here. Fixed lines cover off-topic and refused
messages, links are limited to Google Cloud, and claims that something was
built are removed because only worker results can show that.
"""

from __future__ import annotations

import os
import re
from typing import Any, Iterable, Optional

from orchestrator_core import naming
from orchestrator_core.plain_words import type_name
from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.registry import Maturity, get

from .menu import _SERVICE_ALIASES, service_of

# These replies end the turn. None of them can lead to a build.
MESSAGE_KINDS = ("answer", "off_topic", "not_supported", "refused")
DEFAULT_REGION = "us-central1"
_MAX_SENTENCES = 3
_MAX_REPLY = 500
_MAX_MANUAL_STEPS = 5
_DOCS = "https://cloud.google.com/docs"


def _t(language: str, english: str, spanish: str) -> str:
    return spanish if language == "es" else english


def off_topic(language: str) -> str:
    return _t(
        language,
        "I only help with Google Cloud. Tell me what you want to build.",
        "Solo ayudo con Google Cloud. Dime qué quieres construir.",
    )


def refused(language: str) -> str:
    return _t(
        language,
        "I can't do that. I can only build or remove single pieces you agree to.",
        "No puedo hacer eso. Solo puedo crear o quitar piezas sueltas que tú aceptes.",
    )


def what_to_build(language: str) -> str:
    return _t(
        language,
        "What should your app do? For example: keep photos, save a list, or send alerts.",
        "¿Qué debe hacer tu app? Por ejemplo: guardar fotos, guardar una lista o enviar avisos.",
    )


# --- Model text -----------------------------------------------------------

_URL = re.compile(r"(?:\b\w+:)?//[^\s<>()\[\]\"'`]+|\bwww\.[^\s<>()\[\]\"'`]+", re.I)
_GOOGLE_URL = re.compile(r"https://(?:console\.)?cloud\.google\.com/[\w/.~?=&%#+:@,;-]*")
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\(([^)]*)\)")
_JSONISH = re.compile(r"\{\s*[\"']|\[\s*\{|needs_clarification|tool_calls")
_SENTENCE = re.compile(r"(?<=[.!?])(?<!e\.g\.)(?<!i\.e\.)\s+")

_DOING = r"(?:creating|building|setting up|provisioning|deploying|adding|deleting|removing|making|launching|storing|saving)"
_DONE = r"(?:created|built|set up|provisioned|deployed|added|deleted|removed|made|launched|stored|saved|enabled)"
_HACIENDO = r"(?:creando|construyendo|configurando|desplegando|agregando|añadiendo|borrando|eliminando|guardando)"
_HECHO = r"(?:cread|construid|configurad|desplegad|agregad|añadid|borrad|eliminad|guardad)[oa]s?"
_ADVERB = r"(?:(?:now|just|already|currently|successfully|ya|ahora)\s+)*"
_CLAIM = re.compile(
    rf"\b(?:i|we)(?:\s+(?:am|are)|['’](?:m|re))\s+{_ADVERB}{_DOING}\b"
    rf"|\b(?:i|we)(?:\s+have|['’]ve)?\s+{_ADVERB}{_DONE}\b"
    rf"|\b(?:has|have)\s+{_ADVERB}been\s+{_ADVERB}{_DONE}\b"
    rf"|\b(?:is|are)\s+(?:(?:now|currently)\s+)?being\s+{_DONE}\b"
    rf"|\b(?:is|are)\s+(?:now|already)\s+(?:{_DONE}|live|ready|running)\b"
    rf"|^\W*(?:{_DOING}|{_DONE})\b"
    rf"|\b(?:estoy|estamos)\s+{_ADVERB}{_HACIENDO}\b"
    rf"|\b(?:he|hemos|ha|han)\s+{_ADVERB}(?:sido\s+)?{_HECHO}\b"
    rf"|\bse\s+(?:creó|crearon|construyó|configuró|desplegó|borró|eliminó|guardó)\b"
    rf"|\b(?:creé|construí|configuré|desplegué|agregué|añadí|borré|eliminé|guardé)\b"
    rf"|^\W*(?:{_HACIENDO}|{_HECHO})\b",
    re.I,
)

_FINISHED_VERB = (
    r"(?:created|built|deployed|provisioned|launched|enabled|configured|installed|added|deleted|removed|"
    r"prepared|activated|generated|(?<!to )set up|finished|completed)"
)
_READY = (
    r"(?:ready|done|complete|live|all set|good to go|up and running|"
    r"list[oa]s?|hech[oa]s?|terminad[oa]s?|complet[oa]s?|en marcha|funcionando)"
)
_RESULT = rf"(?:{_FINISHED_VERB}|{_READY}|{_HECHO})"
# Parts of a sentence that talk about other times or about things in general.
_NOT_A_CLAIM = re.compile(
    r"\b(?:once|when|whenever|after|if|until|before|unless|cuando|si|una vez que|después de que|hasta que|antes de que)\b[^,.;!?]*"
    r"|\b(?:nothing|none|nada|ninguno)\b[^,.;!?]*"
    rf"|(?:\b(?:not|never|cannot|no)|n['’]t)\s+(?:\w+\s+){{0,3}}{_RESULT}\b"
    rf"|\b(?:can|could|will|would|may|might|must|should|to|gets?|puede|podría)\s+(?:be|ser|estar)\s+(?:\w+ly\s+)?{_RESULT}\b"
    rf"|\b(?:an?|each|every|any|una?|cada)\s+(?:[\w-]+\s+){{1,3}}(?:is|gets|es|se)\s+(?:\w+ly\s+)?(?:{_FINISHED_VERB}|{_HECHO})\b",
    re.I,
)
_FINISHED = re.compile(
    rf"(?:\b(?:is|are|was|were|been|está|están|fue|fueron|quedó|quedaron|ya)|['’](?:s|re))\s+"
    rf"(?:(?!(?:to|an?|the|easy|la|el|una?)\b)\w+\s+){{0,2}}{_RESULT}\b"
    rf"|\b(?:i|we)\b[^,;.]*\b{_FINISHED_VERB}\b"
    r"|\b(?:now|already|ya)\s+(?:exists?|existen?)\b|\bexists?\s+(?:now|already)\b"
    r"|\bcan\s+now\b|\bya\s+puedes?\b|\byou\s+now\s+have\b|\b(?:ya|ahora)\s+tienes\b"
    r"|\bsuccessfully\b|\bcon éxito\b|\bcorrectamente\b"
    # A sentence without a verb: "Bucket created." "Done!" "Creation complete."
    # Not after "lista", which is also the Spanish word for a list.
    rf"|(?:^|[,:;]\s)\W*(?:[\w'’`-]+\s+){{0,6}}{_RESULT}(?<!lista)(?<!listas)(?:\s+(?:now|for you))?\W*$",
    re.I,
)
_ASKING = re.compile(
    r"^\W*(?:is|are|do|does|did|has|have|can|will|would|should|what|which|who|where|when|how|why|"
    r"es|está|están|tienes?|qué|cuál(?:es)?|quién(?:es)?|dónde|cuándo|cómo)\b",
    re.I,
)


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
    return any(
        _CLAIM.search(sentence) or _says_finished(sentence)
        for sentence in _SENTENCE.split((text or "").replace("\n", " \n"))
    )


def _says_finished(sentence: str) -> bool:
    text = sentence.strip()
    if text.endswith("?") and "," not in text and _ASKING.search(text):
        return False
    return bool(_FINISHED.search(_NOT_A_CLAIM.sub(" ", text)))


def short_reply(text: Any) -> str:
    """At most three sentences of usable model text, or ""."""
    if not isinstance(text, str) or _JSONISH.search(text):
        return ""
    flat = re.sub(r"\s*\n+\s*(?:[-*#>]+\s+)?", " ", only_google_links(text)).strip()
    kept = [s for s in _SENTENCE.split(flat) if s.strip() and not claims_work(s)]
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


def message_text(kind: str, parsed: dict[str, Any], language: str) -> str:
    """The whole reply for a turn that is not a plan. "" means ask instead."""
    if kind == "off_topic":
        return off_topic(language)
    if kind == "refused":
        return refused(language)
    if kind == "not_supported":
        return _not_supported(parsed, language)
    return short_reply(parsed.get("reply"))


def _not_supported(parsed: dict[str, Any], language: str) -> str:
    service = str(parsed.get("service") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 /+.-]{1,39}", service):
        service = ""
    if service:
        first = _t(language, f"I can't build {service} yet.", f"Todavía no puedo crear {service}.")
    else:
        first = _t(language, "I can't build that yet.", "Todavía no puedo crear eso.")

    closest = get(str(parsed.get("closest_action") or ""))
    if closest is not None and closest.creates and closest.maturity != Maturity.EXPERIMENTAL:
        name = type_name(closest.name, language)
        return first + " " + _t(
            language,
            f'The closest thing I can build is: {name}. To get a plan, say "{add_phrase(closest.name, language)}".',
            f'Lo más parecido que puedo crear es: {name}. Para ver un plan, di "{add_phrase(closest.name, language)}".',
        )

    raw_steps = parsed.get("manual_steps")
    steps = [
        text
        for text in (short_reply(item) for item in (raw_steps if isinstance(raw_steps, list) else []))
        if text
    ][:_MAX_MANUAL_STEPS]
    if not steps:
        extra = short_reply(parsed.get("reply"))
        return f"{first} {extra}".strip()
    link = _allowed_link(str(parsed.get("link") or "").strip()) or _DOCS
    lines = [
        first,
        "",
        _t(language, "You can try it yourself. We haven't tested these steps:",
           "Puedes intentarlo tú. No hemos probado estos pasos:"),
        "",
    ]
    lines += [f"{index}. {re.sub(r'^[0-9]+[.)] *', '', step)}" for index, step in enumerate(steps, start=1)]
    lines += ["", _t(language, f"Read more: {link}", f"Más información: {link}")]
    return "\n".join(lines)


# --- Steps that code removed ----------------------------------------------


def add_phrase(action: str, language: str) -> str:
    """Words that make the planner add this piece when the user repeats them."""
    service = service_of(action)
    if service == "firestore":
        return _t(language, "add a database", "agrega una base de datos")
    registered = get(action)
    if registered is not None and registered.maturity == Maturity.EXPERIMENTAL:
        alias = _SERVICE_ALIASES.get(service, (service,))[0]
        return _t(language, f"use {alias}", f"usa {alias}")
    name = type_name(action, language).lower()
    article = "an" if name[0] in "aeiou" else "a"
    return _t(language, f"add {article} {name}", f"agrega {name}")


def left_out(actions: Iterable[str], language: str) -> list[str]:
    """One line per piece that code removed: what it was and how to add it."""
    notes: list[str] = []
    for action in actions:
        if get(action) is None:
            shown = re.sub(r"[^\w. -]", "", str(action))[:60] or "?"
            note = _t(
                language,
                f"I left out `{shown}` because I can't build it. You can add it yourself in your Google Cloud console: https://console.cloud.google.com/",
                f"Dejé fuera `{shown}` porque no puedo crearlo. Puedes agregarlo tú en la consola de Google Cloud: https://console.cloud.google.com/",
            )
        else:
            name, phrase = type_name(action, language), add_phrase(action, language)
            note = _t(
                language,
                f'I left out one piece: {name}. To add it, say "{phrase}".',
                f'Dejé fuera una pieza: {name}. Para agregarla, di "{phrase}".',
            )
        if note not in notes:
            notes.append(note)
    return notes


# --- Questions ------------------------------------------------------------

_REGION_ASKED = re.compile(
    r"\b(?:regions?|regiones|región|(?<!time )zones?|zonas?)\b"
    r"|\b(?:which|what|qué|cuál)\s+(?:\w+\s+){0,2}(?:location|ubicación)\b",
    re.I,
)
_PREFIX_ASKED = re.compile(r"\b(?:prefix|prefijo)\b", re.I)
_ASKS_FOR_PRODUCT = re.compile(
    r"\b(?:clusters?|clúster(?:es)?)\b"
    r"|\b(?:which|what|qué|cuál(?:es)?)\b[^?]*\b(?P<product>services?|products?|servicios?|productos?|cloud run|"
    r"cloud storage|cloud sql|firestore|pub/sub|bigquery|compute engine|gke|kubernetes)\b",
    re.I,
)
_EXAMPLES = re.compile(r"\s*\((?:such as|for example|e\.g\.|like|como|por ejemplo)[^)]*\)", re.I)


def asks_region(question: str) -> bool:
    return bool(_REGION_ASKED.search(question))


def _said(word: str, conversation: str) -> bool:
    return re.sub(r"(?:es|s)$", "", word.lower()) in (conversation or "").lower()


def plain_questions(questions: Iterable[Any], conversation: str) -> tuple[list[str], bool]:
    """Questions a beginner can answer, and whether one asked for a product name.

    Region and names have safe defaults, so those questions are dropped.
    """
    kept: list[str] = []
    asked_product = False
    for raw in questions:
        question = str(raw or "").strip()
        if not question:
            continue
        if asks_region(question):
            asked_product = asked_product or _names_product(question, conversation)
            continue
        if _PREFIX_ASKED.search(question) and not _said("prefi", conversation):
            continue
        question = _strip_product_examples(question, conversation)
        if _names_product(question, conversation):
            asked_product = True
            continue
        sentences = [s for s in _SENTENCE.split(question) if not claims_work(s)]
        if sentences:
            kept.append(" ".join(sentences))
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
    r"\b(?:region|región|location|zone|zona|ubicación)\s+(?:is\s+|es\s+|[=:]\s*)?(?P<a>[a-z0-9]+-[a-z0-9-]*\d(?:-[a-z])?)\b"
    r"|\b(?:in|en)\s+(?P<b>[a-z]+-(?:north|south|east|west|central)[a-z-]*\d+(?:-[a-z])?)\b",
    re.I,
)
LOCATION_KEYS = ("location", "region", "zone")


def default_region() -> str:
    region = (os.getenv("GOOGLE_CLOUD_LOCATION") or "").strip().lower()
    return region if _REGION.fullmatch(region) else DEFAULT_REGION


def valid_location(value: str) -> bool:
    text = (value or "").strip().lower()
    return bool(_WIDE_LOCATION.fullmatch(text) or _REGION.fullmatch(re.sub(r"(?<=\d)-[a-z]$", "", text)))


def _bad_region_question(value: str, language: str) -> str:
    return _t(
        language,
        f"The location {value!r} is not valid. Which one should I use? For example: {default_region()}.",
        f"La ubicación {value!r} no es válida. ¿Cuál debo usar? Por ejemplo: {default_region()}.",
    )


def settle_region(plan: Plan, regional: bool, latest: str, conversation: str, language: str) -> str:
    """Pick a location for the plan. Returns a question only for an invalid one."""
    typed = _TYPED_REGION.search(latest or "")
    if typed and not valid_location(typed.group("a") or typed.group("b")):
        return _bad_region_question(typed.group("a") or typed.group("b"), language)
    said = (conversation or "").lower()
    region = plan.region.strip().lower()
    if region and not valid_location(region):
        if region in said:
            return _bad_region_question(plan.region, language)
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
            return _bad_region_question(value, language)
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


def missing_detail(step: PlanStep, param: str, language: str) -> str:
    """Ask for one missing value in everyday words."""
    name = type_name(step.action, language).lower()
    registered = get(step.action)
    if naming.is_name_param(step.action, param):
        if registered is not None and registered.creates:
            return _t(language, f"What should I call the {name}?", f"¿Qué nombre le pongo? Pieza: {name}.")
        return _t(language, f"Which {name} do you mean? Tell me its name.", f"¿A cuál te refieres? Dime su nombre. Pieza: {name}.")
    words = param.strip("_").replace("_", " ")
    return _t(
        language,
        f"I need one more detail for the {name}: what is the {words}?",
        f"Necesito un dato más ({name}): ¿cuál es el valor de «{words}»?",
    )


def remove_steps(steps: list[PlanStep], removed: Optional[set[str]]) -> list[PlanStep]:
    """Drop links to steps that are gone, so the rest can still be built."""
    if removed:
        for step in steps:
            step.depends_on = [dep for dep in step.depends_on if dep not in removed]
    return steps
