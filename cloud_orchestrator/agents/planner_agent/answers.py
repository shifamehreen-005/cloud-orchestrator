"""Real answers, written by code, to questions about the user's own things: how to do it, and what it costs.

The model's words are not used here, because it cannot know what the user has. Prices come from
orchestrator_core/costs.py. The planner adds the line about what was really built.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

from orchestrator_core import built, costs
from orchestrator_core.messages import console_url
from orchestrator_core.plain_words import type_name

from .replies import add_phrase
from .state_questions import _plain

BILLING = "https://console.cloud.google.com/billing"
_PAGES = {
    "storage": "https://cloud.google.com/storage/pricing",
    "firestore": "https://cloud.google.com/firestore/pricing",
    "cloud_run": "https://cloud.google.com/run/pricing",
    "pubsub": "https://cloud.google.com/pubsub/pricing",
    "secret_manager": "https://cloud.google.com/secret-manager/pricing",
    "cloud_sql": "https://cloud.google.com/sql/docs/mysql/pricing",
    "compute": "https://cloud.google.com/compute/pricing",
}


# --- What it costs ---------------------------------------------------------------
# All of these read lower case text.

_PRICE = re.compile(
    r"\bhow much\b.*\b(?:costs?|pay|paying|charged?|spen[dt]\w*|owe|is|are|will)\b"
    r"|\bwhat(?:'s| is| does| will)\b.*\b(?:costs?|price|bill)\b|\b(?:price|cost) (?:of|for)\b|\bmy bill\b"
)
_MY_BILL = re.compile(
    r"\b(?:my|our) (?:bill|costs?)\b|\b(?:i|we) (?:\w+ )?(?:pay|paying|spend|spending|spent|owe|charged)\b"
    r"|\bam i (?:paying|spending)\b|\b(?:cost|charge) (?:me|us)\b"
)
_PRICED = (  # The words people use, and the pieces they could mean.
    (r"sql|mysql|postgres\w*", ("cloud_sql.create_instance",)),
    (r"databases?|db", ("firestore.create_db", "cloud_sql.create_instance")),
    (r"buckets?|storage|photos?|files?", ("storage.create_bucket",)),
    (r"vms?|computers?|servers?|machines?", ("compute.create_vm",)),
    (r"websites?|sites?|apps?|cloud run", ("cloud_run.deploy_service",)),
    (r"queues?|topics?|messages?", ("pubsub.create_topic",)),
    (r"secrets?", ("secret_manager.create_secret",)),
)


def _pieces_named(text: str) -> tuple[str, ...]:
    return next((actions for words, actions in _PRICED if re.search(rf"\b(?:{words})\b", text)), ())


def _price_link(action: str) -> str:
    page = _PAGES.get(action.partition(".")[0], "https://cloud.google.com/pricing/list")
    return f"[see the price]({page})"


def _prices(actions: Iterable[str]) -> str:
    actions = list(actions)
    lines = [f"{type_name(a)}: {costs.cost_text(a)} ({_price_link(a)})." for a in actions]
    if "firestore.create_db" in actions:
        lines.insert(1, "If your project already has a database, a second one can cost money.")
    phrase = add_phrase(actions[0])
    lines.append(f'To see a plan with its cost first, say "{phrase}".')
    return " ".join(lines)


def _bill(pieces: list[Mapping[str, Any]], waiting: list[Any]) -> str:
    here = [p for p in built.there(pieces) if costs.tier(str(p.get("action"))) != "unknown"]
    paid = [p for p in here if costs.tier(str(p.get("action"))) == "paid"]
    parts = [f"I can't see your bill from here. [Open your billing page]({BILLING}) to see it."]
    for piece in paid:
        action = str(piece["action"])
        parts.append(f"`{piece.get('resource')}` ({type_name(action)}): {costs.cost_text(action)} ({_price_link(action)}).")
    if paid:
        name = paid[0].get("resource")
        parts.append(f'To stop paying for it, say "delete {name}".')
    elif here:
        parts.append("What you built in this chat is usually $0 for a small test.")
    if waiting and (line := costs.cost_line(waiting)):
        parts.append("The plan that waits for your yes: " + line)
    return " ".join(parts)


def about_cost(text: str, pieces: list[Mapping[str, Any]], waiting: list[Any], *, general: bool) -> str:
    """Our price notes, or what we know about the user's own bill. "" when it asks neither, or asks in general."""
    said = _plain(text)
    if not _PRICE.search(said):
        return ""
    if named := _pieces_named(said):
        return "" if general else _prices(named)
    return _bill(pieces, waiting) if _MY_BILL.search(said) else ""


# --- How to do it ----------------------------------------------------------------

_HOW = re.compile(r"\bhow (?:to|(?:do|can|should) i)\b|\bwhere (?:do|can) i\b")
_FILES = r"(?:buckets?|files?|photos?|pictures?|images?|videos?)"
_RECORDS = r"(?:databases?|db|records?|list)"
_HOWTO = (  # name, the words that ask for it
    ("website", r"\b(?:put|get|publish|host|launch|deploy)\b.*\b(?:website|site|web page)\b"),
    ("upload", rf"\b(?:upload|put|add|save|store)\b.*\b{_FILES}\b"),
    ("download", rf"\bdownload\b.*\b{_FILES}\b"),
    ("share", rf"\b(?:share|give|let|invite)\b.*\b(?:{_FILES}|access)\b"),
    ("records", rf"\b(?:see|view|open|read|add|save|put|find)\b.*\b{_RECORDS}\b"),
    ("files", rf"\b(?:see|view|open|find)\b.*\b{_FILES}\b"),
    ("machine", r"\b(?:connect|log ?in|sign in|get into|open|use)\b.*\b(?:vm|machine|computer|server)\b"),
    ("address", r"\b(?:see|open|find|visit)\b.*\b(?:website|site|app|url)\b"),
    ("secret", r"\b(?:see|view|read|open|find|change)\b.*\b(?:secret|password)\b"),
    ("message", r"\b(?:send|publish)\b.*\b(?:message|topic|queue)\b"),
    ("delete", r"\b(?:delete|remove|get rid of)\b"),
)
_WHERE = {  # The console page, and the piece from this chat it would show.
    "upload": "storage.create_bucket", "download": "storage.create_bucket", "files": "storage.create_bucket",
    "records": "firestore.create_db", "machine": "compute.create_vm", "address": "cloud_run.deploy_service",
    "secret": "secret_manager.create_secret", "message": "pubsub.create_topic",
}
_STEPS = {
    "upload": (
        "Open {page}.",
        "Choose Upload, then Upload files.",
        "Pick your files and wait until each one says it is done.",
    ),
    "download": (
        "Open {page}.",
        "Tick the files you want.",
        "Choose Download.",
    ),
    "files": (
        "Open {page}.",
        "Click a file to see it.",
    ),
    "share": (
        'Say who it is for, with their email address, such as "let sam@example.com see my bucket".',
        "Read the plan I show you. It says what that person can do.",
        "Type the words it gives you to agree.",
    ),
    "records": (
        "Open {page}.",
        "Click a collection on the left. Each one is a list.",
        "Click a record to see it, or choose Add document to add one.",
    ),
    "machine": (
        "Open {page}.",
        "Find your machine and click SSH next to it.",
        "A window opens where you type commands.",
    ),
    "address": (
        "Open {page}.",
        "The web address is at the top, next to URL. Click it.",
    ),
    "secret": (
        "Open {page}.",
        "To see it, click the three dots next to the newest version, then View secret value.",
        "To change it, choose New version.",
    ),
    "message": (
        "Open {page}.",
        "Open the Messages tab and choose Publish message.",
        "Type your message and choose Publish.",
    ),
    "delete": (
        'Say "delete" and its name, such as "delete my bucket demo-photos".',
        "Read the plan I show you. A delete can't be undone.",
        "Type the words it gives you to agree.",
    ),
}
WEBSITE = "website"


def how_to(text: str) -> str:
    """What the user wants to know how to do, from the list above, or ""."""
    said = _plain(text)
    if not _HOW.search(said):
        return ""
    return next((name for name, words in _HOWTO if re.search(words, said)), "")


def steps(name: str, pieces: list[Mapping[str, Any]], project: str) -> str:
    """Short steps for `how_to`, on the page of the user's own piece when this chat built exactly one."""
    page = ""
    if action := _WHERE.get(name):
        mine = {str(p.get("resource") or "") for p in built.there(pieces) if p.get("action") == action}
        only = mine.pop() if len(mine) == 1 and action not in ("compute.create_vm", "cloud_run.deploy_service") else ""
        kind = type_name(action).lower()
        label = f"`{only}`" if only else f"this page and click your {kind}"
        page = f"[{label}]({console_url(action, only, project)})"
    lines = _STEPS[name]
    return "\n".join(f"{index}. {line.format(page=page)}" for index, line in enumerate(lines, start=1))


# --- A website ---------------------------------------------------------------------

_PLAIN_FILES = re.compile(r"\b(?:plain|html|css|files?|static)\b")
_CONTAINER = re.compile(r"\b(?:containers?|docker\w*|image)\b")


WEBSITE_QUESTION = (
    "I can help with that. Is your website plain files, such as HTML, or an app in a container image? "
    'Say "plain files" or "a container".'
)
WEBSITE_FILES = (
    "A bucket can show your files as a website. Do this:\n\n"
    '1. Say "add a storage bucket", and say yes to the plan.\n'
    "2. Open the bucket with the link you get, and upload your files.\n"
    '3. Say "make my bucket public, everyone can open it".\n'
    "4. Your page is then at `https://storage.googleapis.com/BUCKET-NAME/index.html`, with your bucket's name in it.\n\n"
    "For your own web address, read [Google's guide](https://cloud.google.com/storage/docs/hosting-static-website)."
)
IMAGE_QUESTION = "What is the name of your container image? For example: `us-docker.pkg.dev/my-project/my-app/site`."


def website_next(text: str) -> str:
    """"files", "container" or "" from a short answer to WEBSITE_QUESTION."""
    said = _plain(text)
    files, container = bool(_PLAIN_FILES.search(said)), bool(_CONTAINER.search(said))
    if len(said.split()) > 8 or "/" in said or files == container:
        return ""  # More than an answer, such as the image's own name. The model reads it.
    return "files" if files else "container"
