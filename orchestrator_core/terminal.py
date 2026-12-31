"""Short money lines for the person who runs this in a terminal. They tell, and never delete."""

from __future__ import annotations

import atexit
import locale
import logging
import os
import sys
from typing import Any, Iterable, TextIO

from orchestrator_core import costs, ledger
from orchestrator_core.clean_up import COMMAND
from orchestrator_core.plain_words import type_name
from orchestrator_core.web_guard import is_public

logger = logging.getLogger("orchestrator_core.terminal")

FREE = "https://cloud.google.com/free"
BUDGETS = "https://console.cloud.google.com/billing/budgets"
_MOST = 10  # Names on one line. The clean-up command lists them all.
_RED, _PLAIN = "\x1b[1;31m", "\x1b[0m"

_on_exit = False
_language = ""


def _t(language: str, english: str, spanish: str) -> str:
    return spanish if language == "es" else english


def own_language() -> str:
    """The language of this computer, for lines that come before anyone has written anything."""
    named = os.environ.get("LC_ALL") or os.environ.get("LANG") or locale.getlocale()[0] or ""
    return "es" if named.lower().startswith(("es", "spanish")) else "en"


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
    encoding = getattr(out, "encoding", None) or "utf-8"
    try:
        out.write(f"\n{text}\n".encode(encoding, "replace").decode(encoding))
        out.flush()
    except (OSError, ValueError):  # The terminal is gone. That must not stop a build.
        logger.debug("the terminal could not be written to")


def start(language: str = "") -> None:
    language = language or own_language()
    _say([
        _t(language, f"💸 New to Google Cloud? You can get $300 of credit for 90 days: {FREE}",
           f"💸 ¿Nuevo en Google Cloud? Puedes recibir $300 de crédito por 90 días: {FREE}"),
        _t(language, "⏸️ Credit used up or ended? Google pauses your projects until you upgrade to a paid account.",
           "⏸️ ¿Se acabó tu crédito? Google pausa tus proyectos hasta que pases a una cuenta de pago."),
        _t(language, "💳 Already paying? Small tests usually cost little. Anything above the free limits goes to your card.",
           "💳 ¿Ya pagas? Las pruebas pequeñas suelen costar poco. Lo que pase los límites gratuitos va a tu tarjeta."),
        _t(language, f"🔔 A budget alert emails you, but it doesn't stop the spending: {BUDGETS}",
           f"🔔 Una alerta de presupuesto te avisa por correo, pero no detiene el gasto: {BUDGETS}"),
    ])


def before_build(steps: Iterable[Any], language: str = "en") -> None:
    """The cost of each piece, while the plan waits for a yes."""
    from orchestrator_core.messages import resource_from_step  # It is large, and the exit list has no use for it.

    lines = []
    for step in steps:
        cost = costs.cost_text(step.action, language)
        if not cost:
            continue  # It only takes something away.
        paid = costs.tier(step.action) not in ("free", "low")
        own = _t(language, " It needs its own yes.", " Necesita su propio sí.") if paid else ""
        name = resource_from_step(step.model_dump())
        lines.append(f"💰 {type_name(step.action, language)}{f' {name}' if name else ''}: {cost}.{own}")
    if lines:
        _say(lines, _reminder(language))


def _reminder(language: str) -> str:
    return _t(language, "When you're done, remove everything so you don't keep paying.",
              "Cuando termines, borra todo para no seguir pagando.")


def _list(items: list[ledger.Piece], language: str) -> list[str]:
    names = [f"{plain(p.name)} ({_t(language, 'not sure', 'sin confirmar')})" if p.unsure else plain(p.name) for p in items[:_MOST]]
    more = len(items) - _MOST
    if more > 0:
        names.append(_t(language, f"and {more} more", f"y {more} más"))
    return [
        f"☁️ {_t(language, 'Still in your Google Cloud', 'Sigue en tu Google Cloud')}: {', '.join(names)}",
        f"🧹 {_t(language, 'To remove them', 'Para quitarlo todo')}: {COMMAND}",
    ]


def _can_cost(language: str) -> str:
    return _t(language, "These can keep costing money until you remove them.", "Esto puede seguir costando dinero hasta que lo quites.")


def after_build(book: ledger.Ledger, language: str = "en") -> None:
    global _language
    _language = language
    if items := book.pieces:
        _say(_list(items, language), _can_cost(language))
        watch_exit()


def on_exit() -> None:
    """What is still there, from this and earlier runs. Nothing is deleted here."""
    language = _language or own_language()
    try:
        items = ledger.saved().pieces
    except ledger.Unreadable:
        _say([_t(language, f"I couldn't read the list of what was built. Look at it yourself: {ledger.default_path()}",
                 f"No pude leer la lista de lo que se creó. Mírala tú: {ledger.default_path()}")])
        return
    older = damaged(language)
    if items or older:
        _say([*(_list(items, language) if items else []), *older], _can_cost(language))


def damaged(language: str) -> list[str]:
    """One line for each list that could not be read and was kept. Its pieces may still run."""
    return [_t(language, f"I couldn't read an older list, so I kept it. Open it, look for its pieces in Google Cloud, then delete it: {path}",
               f"No pude leer una lista anterior, así que la guardé. Ábrela, busca sus piezas en Google Cloud y luego bórrala: {path}")
            for path in ledger.set_aside()]


def watch_exit() -> None:
    """Show the list when the program ends, also after Ctrl+C. Once, however often this is called."""
    global _on_exit
    if not _on_exit:
        _on_exit = True
        atexit.register(on_exit)
