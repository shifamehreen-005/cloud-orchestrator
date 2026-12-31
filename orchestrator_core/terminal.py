"""What the person who runs this sees in the terminal: short lines, one emoji each. They tell, and never delete."""

from __future__ import annotations

import atexit
import json
import logging
import os
import re
import sys
import threading
import warnings
from typing import Any, Iterable, Optional, TextIO

from orchestrator_core import clean_up, costs, ledger, plain_errors, runner, secrecy, secret_box
from orchestrator_core.clean_up import COMMAND
from orchestrator_core.events import Event
from orchestrator_core.plain_words import type_name
from orchestrator_core.web_guard import is_public

logger = logging.getLogger("orchestrator_core.terminal")

FREE = "https://cloud.google.com/free"
BUDGETS = "https://console.cloud.google.com/billing/budgets"
_MOST = 10  # Names on one line. The clean-up command lists them all.
_LONGEST = 160
_JUST_LOOK = "You can still look around with the sample."
_AT_WORK = {"planner": ("🧠", "Thinking"), "guard": ("🔍", "Checking the plan")}
_ENDS = {
    "removed": ("🧹", "Removed"), "gone": ("🧹", "Already gone:"), "asked": ("⏳", "Google is still working on"),
    "not_saved": ("⚠️", "Already there, and the new password was not saved:"),
}
_RED, _PLAIN = "\x1b[1;31m", "\x1b[0m"
_UP = "\x1b[1A\x1b[2K"  # Back to the line before, and empty it.
_EACH_S = 30  # How often a wait is said again where a line can't be replaced.

_screen = threading.RLock()  # Several visitors and the waits write here at once.
_waiting: Optional[TextIO] = None  # Its last line is a wait, so the next line takes its place.
_last_wait = ("", 0)

_on_exit = False


def _quiet() -> bool:
    """Online nobody reads this terminal, and a test run stays clean."""
    return is_public() or bool(os.environ.get("PYTEST_VERSION"))


def _stream() -> TextIO:
    return sys.stderr


def red(warning: str, out: TextIO) -> str:
    """The warning, in red where the terminal can show it."""
    colour = out.isatty() and not os.environ.get("NO_COLOR")
    return f"{_RED if colour else ''}⚠️ {warning}{_PLAIN if colour else ''}"


def plain(name: str) -> str:
    """A name as it can be printed. Some characters move the cursor or turn the text around."""
    return "".join(c if c.isprintable() else " " if c.isspace() else "?" for c in name)


def _say(lines: Iterable[str], warning: str = "") -> None:
    """All lines in one write, so that no log line can land between them. The warning is red."""
    if _quiet():
        return
    out = _stream()
    text = "\n".join(lines)
    if warning:
        text += f"\n{red(warning, out)}"
    _write(f"\n{text}\n", out)


def _write(text: str, out: TextIO, wait: bool = False) -> None:
    global _waiting, _last_wait
    with _screen:
        start = _UP if _waiting is out else ""
        _waiting = out if wait and _can_replace(out) else None
        _last_wait = _last_wait if wait else ("", 0)
        try:
            out.write(start + fit(text, out))
            out.flush()
        except (OSError, ValueError):  # The terminal is gone. That must not stop a build.
            logger.debug("the terminal could not be written to")


def _can_replace(out: TextIO) -> bool:
    # With --verbose the logs write here too, and one of them could be wiped.
    return out.isatty() and os.environ.get("TERM") not in ("dumb", "linux") and not _verbose()


def _verbose() -> bool:
    return logging.getLogger().level == logging.INFO


def _wait_line(doing: str, waited: int) -> None:
    """One line that counts. In a file it is said when it changes, and then each half minute."""
    global _last_wait
    if _quiet():
        return
    out = _stream()
    with _screen:
        said, at = _last_wait
        if not _can_replace(out) and said == doing and waited - at < _EACH_S:
            return
        _last_wait = (doing, waited)
        _write(f"⏳ {plain(doing)} ({waited} s)\n", out, wait=True)


def fit(text: str, out: TextIO) -> str:
    """The text as this terminal can show it: a dash where it has no emoji."""
    simple = os.environ.get("TERM") in ("dumb", "linux")
    encoding = "ascii" if simple else getattr(out, "encoding", None) or "utf-8"
    shown = text.encode(encoding, "ignore").decode(encoding)
    return shown if shown == text else re.sub(r"(?m)^((?:\x1b\[[\d;]*m)?) +", r"\1- ", shown)


def line(emoji: str, text: str) -> None:
    if not _quiet():
        _write(f"{emoji} {text}\n", _stream())


def _no_secrets(text: str) -> str:
    return plain(str(secrecy.for_people(text, secret_box.known())))


def short(text: Any) -> str:
    """The first sentence or so of an error, without the JSON behind it and without secrets."""
    said = str(secrecy.for_people(str(text), secret_box.known())).strip()
    said = re.sub(r"^ERROR:\s*(?:\(gcloud[^)]*\)\s*)?", "", said)
    said = plain(re.split(r"\s*[\n{\[]", said, maxsplit=1)[0])
    return said if len(said) <= _LONGEST else f"{said[:_LONGEST]}..."


def problem(text: Any) -> None:
    line("❌", short(text) or "Something went wrong.")


def progress(event: Event) -> None:
    """One short line for what the agents and the worker just did. The page hears the same events."""
    data = event.data
    if event.kind == "phase" and data.get("handoff") == "start" and event.agent in _AT_WORK:
        line(*_AT_WORK[event.agent])
    elif event.kind == "step_start":
        name = plain(event.message.partition(event.action)[2].strip())
        removes = "delete" in event.action
        line("🧹" if removes else "🔧", f"{'Removing' if removes else 'Building'} {_piece(event.action, name)}")
    elif event.kind == "step_end" and not data.get("practice"):
        _step_end(event)
    elif event.kind == "info" and event.message.startswith("Removing "):
        line("🧹", plain(event.message))
    elif event.kind == "info" and data.get("waited") is not None:
        _wait_line(str(data.get("doing") or ""), int(data["waited"]))
    elif event.agent != "orchestrator":
        return  # The logs say these once more, with details.
    elif event.kind == "question":
        line("❓", "Waiting for your answer")
    elif event.kind == "plan" and not (data.get("plan") or {}).get("create_resources"):
        steps = len((data.get("plan") or {}).get("steps") or [])
        line("📋", f"Plan ready: {steps} piece{'' if steps == 1 else 's'}")
    elif event.kind == "error":
        problem(event.message)
    elif event.kind == "summary" and event.message == "plan shown":
        line("✋", "Waiting for your yes")
    elif event.kind == "summary" and event.message == "practice run":
        line("🧪", "Practice run. Nothing was built.")


def _piece(action: str, name: str) -> str:
    return f"{type_name(action)}{f': {name}' if name else ''}"


def _step_end(event: Event) -> None:
    status, outcome = event.status, str(event.data.get("outcome") or "")
    what = _piece(event.action, plain(str(event.data.get("resource") or "")))
    if status in ("failed", "not_supported", "needs_approval"):
        said = str(event.data.get("why") or "")
        _failed(f"Failed: {what}", ". ", *(plain_errors.why(said) if said else ("", "")))
    elif outcome in _ENDS:
        line(_ENDS[outcome][0], f"{_ENDS[outcome][1]} {what}")
    elif status == "exists_owned":
        line("✅", f"Already there: {what}")
    else:
        line("✅", f"Built {what}")


def _failed(what: str, joined: str, why: str, details: str) -> None:
    """Why it failed in plain words. What Google said itself is only shown with --verbose."""
    words = _no_secrets(why) if details else short(why)
    line("❌", f"{what}{joined}{words}" if words else what)
    if details and _verbose():
        line("🔎", f"Google said: {_no_secrets(details)}")


def after_clean_up(results: Iterable[clean_up.Result], book: ledger.Ledger) -> None:
    for result in results:
        name = plain(result.piece.name)
        if result.status == "gone":
            line("🧹", f"Removed {name}")
        else:
            _failed(name, ": ", *plain_errors.why_still_there(result.message, result.piece.project))
    if items := book.pieces:
        _say(_list(items), _can_cost())


def google_login() -> None:
    """Says if a build can work here, and never whose login it is."""
    if _quiet():
        return
    if missing := runner.tool_problem("gcloud"):
        return line("⚠️", f"{missing}. {_JUST_LOOK}")
    if which := runner.tool_choice("gcloud"):
        line("ℹ️", which)
    try:
        said = runner.run_gcloud(["auth", "list", "--filter=status:ACTIVE", "--quiet", "--format=json"], timeout=60)
        signed_in = said.ok and bool(json.loads(said.stdout or "[]"))
    except Exception:  # noqa: BLE001 - it only helps, so it never stops the server
        signed_in = False
    if signed_in:
        line("☁️", "Google Cloud: signed in")
    else:
        line("⚠️", f"Google Cloud: not signed in. Run: gcloud auth login, then: gcloud auth application-default login. {_JUST_LOOK}")


class _Clean(logging.Formatter):
    """A log line, with every secret in it hidden."""

    def format(self, record: logging.LogRecord) -> str:
        return str(secrecy.for_people(super().format(record), secret_box.known()))


class _OneLine(logging.Formatter):
    """That something broke, without the text, which can hold what a user typed."""

    def format(self, record: logging.LogRecord) -> str:
        global _waiting
        _waiting = None  # This line must stay.
        kind = f" ({record.exc_info[0].__name__})" if record.exc_info and record.exc_info[0] else ""
        return fit(f"❌ An error in {record.name}{kind}. Start with --verbose to see it.", _stream())


def _matters(record: logging.LogRecord) -> bool:
    """A browser that hangs up is no error. Windows logs it as one."""
    return not (record.name == "asyncio" and record.exc_info and isinstance(record.exc_info[1], ConnectionError))


def set_up_logs(verbose: bool) -> None:
    """Without --verbose only the short lines are shown: no logs, no tables and no library warnings."""
    handler = logging.StreamHandler(_stream())
    handler.setFormatter(_Clean("%(levelname)s %(name)s: %(message)s") if verbose else _OneLine())
    if not verbose:
        handler.addFilter(_matters)
    logging.basicConfig(level=logging.INFO if verbose else logging.ERROR, handlers=[handler], force=True)
    if not verbose:
        os.environ["DEVLOG"] = "0"
        warnings.simplefilter("ignore")


def start() -> None:
    _say([
        f"💸 New to Google Cloud? You can get $300 of credit for 90 days: {FREE}",
        "⏸️ Credit used up or ended? Google pauses your projects until you upgrade to a paid account.",
        "💳 Already paying? Small tests usually cost little. Anything above the free limits goes to your card.",
        f"🔔 A budget alert emails you, but it doesn't stop the spending: {BUDGETS}",
    ])


def before_build(steps: Iterable[Any]) -> None:
    """The cost of each piece, while the plan waits for a yes."""
    from orchestrator_core.messages import resource_from_step  # It is large, and the exit list has no use for it.

    steps = list(steps)
    lines = _tree(steps)
    for step in steps:
        cost = costs.cost_text(step.action)
        if not cost:
            continue  # It only takes something away.
        paid = costs.tier(step.action) not in ("free", "low")
        own = " It needs its own yes." if paid else ""
        name = resource_from_step(step.model_dump())
        lines.append(f"💰 {type_name(step.action)}{f' {name}' if name else ''}: {cost}.{own}")
    if lines:
        _say(lines, _reminder())


def _tree(steps: list[Any]) -> list[str]:
    """What gets built first, when one piece needs another."""
    from cloud_orchestrator.agents.worker_hub_agent.execute_plan import with_real_dependencies
    from orchestrator_core.dag import text_tree
    from orchestrator_core.messages import resource_from_step

    def words(step: Any) -> str:
        name = resource_from_step(step.model_dump())
        return _piece(step.action, "" if name == step.action else plain(name))

    tree = text_tree(with_real_dependencies(steps), words)
    return ["🗺️ What gets built first:", *tree] if any(line.startswith("|") for line in tree) else []


def _reminder() -> str:
    return "When you're done, remove everything so you don't keep paying."


def _list(items: list[ledger.Piece]) -> list[str]:
    names = [f"{plain(p.name)} (not sure)" if p.unsure else plain(p.name) for p in items[:_MOST]]
    more = len(items) - _MOST
    if more > 0:
        names.append(f"and {more} more")
    return [
        f"☁️ Still in your Google Cloud: {', '.join(names)}",
        f"🧹 To remove them: {COMMAND}",
    ]


def _can_cost() -> str:
    return "These can keep costing money until you remove them."


def after_build(book: ledger.Ledger) -> None:
    if items := book.pieces:
        _say(_list(items), _can_cost())
        watch_exit()


def on_exit() -> None:
    """What is still there, from this and earlier runs. Nothing is deleted here."""
    try:
        items = ledger.saved().pieces
    except ledger.Unreadable:
        _say([f"I couldn't read the list of what was built. Look at it yourself: {ledger.default_path()}"])
        return
    older = damaged()
    if items or older:
        _say([*(_list(items) if items else []), *older], _can_cost())


def damaged() -> list[str]:
    """One line for each list that could not be read and was kept. Its pieces may still run."""
    return [f"I couldn't read an older list, so I kept it. Open it, look for its pieces in Google Cloud, then delete it: {path}"
            for path in ledger.set_aside()]


def watch_exit() -> None:
    """Show the list when the program ends, also after Ctrl+C. Once, however often this is called."""
    global _on_exit
    if not _on_exit:
        _on_exit = True
        atexit.register(on_exit)
