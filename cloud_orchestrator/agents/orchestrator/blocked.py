"""Why a plan is blocked, in everyday words, and what to do about it."""

from __future__ import annotations

import re
from typing import Any

from orchestrator_core import google_code
from orchestrator_core.busy import busy_line, is_busy
from orchestrator_core.web_guard import is_public

TOLD_NO_SPEND = "told_no_spend"  # Session key.
_AGAIN = "Then send your request again."
_BILLING = "https://console.cloud.google.com/billing"

# (what the check says, why, what to do). The first match wins.
_REASONS: tuple[tuple[str, str, str], ...] = (
    (
        r"no google cloud login",
        "You are not signed in to Google Cloud.",
        "Run `gcloud auth login` and `gcloud auth application-default login` in your terminal.",
    ),
    (
        r"is not in ALLOWED_PROJECTS",
        "Project `{project}` is not on the allowed list.",
        "Add it to `ALLOWED_PROJECTS`, or use a project on the list.",
    ),
    (
        r"ALLOWED_PROJECTS contains invalid",
        "The allowed project list has a project id that is not valid.",
        "Fix `ALLOWED_PROJECTS` in your settings.",
    ),
    (
        r"NAME_PREFIX",
        "A name in this plan does not start with your chosen prefix.",
        "Use a name that starts with `NAME_PREFIX`.",
    ),
    (
        r"billing is not enabled",
        "Google has paused billing on this project.",
        f"If your free trial ended, upgrade to a paid account, then try again: {_BILLING}",
    ),
    (
        r"no permission to read",
        "Your account can't read project `{project}`.",
        "Ask the project owner for access, or use your own project.",
    ),
    (
        r"does not exist or is not visible",
        "I can't find project `{project}`.",
        "Check the project id.",
    ),
    (
        r"lifecycleState is",
        "Project `{project}` is not active.",
        "Restore it, or use another project.",
    ),
    (
        r"budget .* exceeded",
        "Your budget for this project is used up.",
        "Raise the budget, or remove things you no longer need.",
    ),
    (
        r"exceeds remaining",
        "Google Cloud limits how much you can use, and this plan needs more.",
        "Ask for something smaller, or try another location.",
    ),
)


def blocked_code(status: str, message: str) -> str:
    """no_billing, or "" for every other reason. The page shows its own words and a link for it."""
    return "no_billing" if status == "BLOCK" and re.search(r"billing is not enabled", message, re.I) else ""


def blocked_words(status: str, message: str, project: str) -> tuple[str, str]:
    """(why, what to do next) for a plan that can't be built now."""
    if status != "BLOCK":
        why = "The safety check did not run, so this plan can't be built yet."
        return why, "Send your request again."
    if google_code.NOT_ONLINE in message:
        return message.replace("; ", " "), "Ask for the plan without it, or run the program on your own computer."
    if "ALLOWED_PROJECTS" in message and is_public():
        # A visitor can't change our settings.
        return "This project isn't available here.", "Pick another one."
    for pattern, why, then in _REASONS:
        if re.search(pattern, message, re.I):
            # The billing line already says to try again.
            return why.format(project=project), then if _BILLING in then else f"{then} {_AGAIN}"
    if is_busy(message):
        return busy_line(), "Wait a minute, then send your request again."
    why = "The project check did not pass."
    return f"{why} {message}".strip(), f"Fix this. {_AGAIN}"


# The plan already says these, or they are not a warning.
_NOT_A_WARNING = re.compile(
    r"^Plan is plan-only|^PAID steps:|is destructive and needs explicit approval|^No live quota reading|is unlimited\.$"
    r"|fits in remaining|quota cannot be read|^No verified live quota|planned usage is not a region map"
    r"|^planned value for|reporting every (?:needed )?API|^Quota is unknown"
)
_NO_SPEND = "I can't see how much this project has spent."
_WARNINGS: tuple[tuple[str, str], ...] = (
    (r"I couldn't check billing", "I couldn't check billing."),
    (r"No budget covers", "No budget watches this project, so nothing warns you if the cost grows. [Set a budget alert](https://console.cloud.google.com/billing/budgets)"),
    (r"Budget (?P<name>.+) is near its limit: (?P<spent>\S+) / (?P<limit>[\d.]*\d)",
     "Your budget `{name}` is almost used up: {spent} of {limit}."),
    (r"Could not list budgets|Budget list did not return|spend is not in the Budget API|billing account id could not",
     _NO_SPEND),
    (r"fits, but usage would reach (?P<used>[\d.e+]+) of (?P<limit>[\d.e+]*\d)",
     "This brings you close to a Google Cloud limit: {used} of {limit}."),
)


def warning_words(reasons: list[str]) -> list[str]:
    """What the guard warned about, for the user to read before the yes. Unknown reasons are shown as they are."""
    said: list[str] = []
    for reason in map(str, reasons):
        if _NOT_A_WARNING.search(reason):
            continue
        for pattern, words in _WARNINGS:
            if match := re.search(pattern, reason):
                reason = words.format(**match.groupdict())
                break
        if reason and reason not in said:
            said.append(reason)
    return said


def told_once(reasons: list[str], state: Any) -> list[str]:
    """The guard's reasons without the line about the spending, when this chat has already said it."""
    if _NO_SPEND not in warning_words(reasons):
        return reasons
    if not state.get(TOLD_NO_SPEND):
        state[TOLD_NO_SPEND] = True
        return reasons
    return [reason for reason in reasons if _NO_SPEND not in warning_words([reason])]
