"""Removes the pieces on the ledger, and nothing else.

For each piece, newest first: look at it, make sure it is the one we made, delete it with
the same action the chat uses, then look again. Only "not found" counts as gone. Anything
we can't read, or that was made at another time, is left alone and named.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from orchestrator_core import pieces, runner
from orchestrator_core.console import console_url
from orchestrator_core.events import emit
from orchestrator_core.ledger import Ledger, Piece, parent_id
from orchestrator_core.plain_words import type_name
from orchestrator_core.registry import RunContext, discover, get
from orchestrator_core.results import redact

logger = logging.getLogger("orchestrator_core.clean_up")

COMMAND = "python scripts/cleanup.py"
SLACK_S = 300  # How far this computer's clock and Google's may differ.

_IN_USE = re.compile(r"not empty|still in use|being used|\b409\b|in use by", re.I)


class NotOnTheList(Exception):
    """Someone asked for a piece this session did not make."""


@dataclass(frozen=True)
class Result:
    """`status` is gone, failed or by_hand. `outcome` says more: removed, gone (it already was),
    asked (Google is not done), left (not touched), failed or by_hand."""

    piece: Piece
    outcome: str
    message: str

    @property
    def status(self) -> str:
        return {"removed": "gone", "gone": "gone", "by_hand": "by_hand"}.get(self.outcome, "failed")


def _t(language: str, english: str, spanish: str) -> str:
    return spanish if language == "es" else english


def _words(key: str, language: str) -> str:
    return _t(language, *{
        "removed": ("Removed.", "Quitado."),
        "gone": ("It was already gone.", "Ya no estaba."),
        "over": ("It has finished, so nothing is running.", "Ya terminó, así que no queda nada en marcha."),
        "asked": ("Asked Google to remove it. It isn't finished yet, so check again in a few minutes.",
                  "Le pedí a Google que lo quite. Aún no termina, así que revisa en unos minutos."),
        "unsure": ("I couldn't check this one, so I left it alone. Look at it in Google Cloud.",
                   "No pude revisar esta pieza, así que no la toqué. Mírala en Google Cloud."),
        "not_proven": ("I'm not sure I made this one, so I left it alone. Look at it in Google Cloud.",
                       "No sé si esta la hice yo, así que no la toqué. Mírala en Google Cloud."),
        "partly": ("Partly set up. It's in your cloud all the same.", "Quedó a medias. Aun así está en tu nube."),
        "not_sure": ("Not sure it was made. Check Google Cloud.", "No sé si se creó. Revisa Google Cloud."),
        "other": ("This is not the one I made, so I left it alone.", "Esta no es la que yo hice, así que no la toqué."),
        "project": ("This project is not on the allowed list, so I left it alone.",
                    "Este proyecto no está en la lista permitida, así que no la toqué."),
        "practice": ("Practice mode is on, so nothing was removed.", "El modo de práctica está activo, así que no se quitó nada."),
        "by_hand": ("I can't remove this one. Delete it in Google Cloud.", "No puedo quitar esta pieza. Bórrala en Google Cloud."),
        "files": ("It still has files I didn't put there, so I left it. Delete it in Google Cloud if you don't need them.",
                  "Todavía tiene archivos que yo no puse, así que no la toqué. Bórrala en Google Cloud si no los necesitas."),
        "in_use": ("Something else still uses it, so Google kept it. Delete that first, in Google Cloud.",
                   "Otra cosa todavía la usa, así que Google la dejó. Borra eso primero en Google Cloud."),
        "crash": ("I couldn't remove this one. Look at it in Google Cloud.", "No pude quitar esta pieza. Mírala en Google Cloud."),
    }[key])


def _holder(piece: Piece, held: Mapping[str, Piece]) -> Optional[Piece]:
    """The piece this one goes away with, when it has no delete of its own and we made both."""
    if pieces.KINDS.get(piece.action, pieces.Kind()).delete:
        return None
    return held.get(parent_id(piece))


def _by_hand(piece: Piece, held: Mapping[str, Piece]) -> bool:
    kind = pieces.KINDS.get(piece.action, pieces.Kind())
    return _holder(piece, held) is None and not (kind.delete and piece.where)


def standing(book: Ledger, language: str = "en") -> list[dict[str, Any]]:
    """The pieces this session made that are still there, for the page."""
    items = book.pieces
    held = {piece.id: piece for piece in items}
    rows = []
    for piece in items:
        holder, by_hand = _holder(piece, held), _by_hand(piece, held)
        note = _words("by_hand", language) if by_hand else ""
        if piece.left:
            note = f'{_words("partly" if piece.left == "partly" else "not_sure", language)} {note}'.strip()
        if holder:
            note = _t(language, f"Goes away with {holder.name}.", f"Se va junto con {holder.name}.")
        rows.append({
            "id": piece.id, "action": piece.action, "label": type_name(piece.action, language), "name": piece.name,
            "cost": piece.cost, "console_url": console_url(piece.action, piece.name, piece.project, piece.region),
            "can_remove": not by_hand, "note": note, "left": piece.left,  # partly, unsure or "".
        })
    return rows


def _made_at(now: Mapping[str, Any], path: str) -> Optional[float]:
    value: Any = now
    for key in path.split("."):
        value = value.get(key) if isinstance(value, Mapping) else None
    text = str(value or "")
    if text.isdigit():
        return int(text) / 1000  # BigQuery counts milliseconds.
    try:
        when = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()


def look(piece: Piece) -> str:
    """ours, other, unsure, gone or over."""
    kind = pieces.KINDS[piece.action]
    command = pieces.look_command(piece.action, piece.where, piece.project)
    if command is None:
        return "unsure"
    shown = runner.run(command)
    if not shown.ok:
        return "gone" if pieces.says_not_there(shown) else "unsure"
    try:
        now = json.loads(shown.stdout or "")
    except ValueError:
        return "unsure"
    if not isinstance(now, dict) or not now:
        return "unsure"
    if kind.made:
        made = _made_at(now, kind.made)
        if made is None:
            return "unsure"
        if not piece.started - SLACK_S <= made <= piece.made + SLACK_S:
            return "other"
    if kind.same and not kind.same(now, {**piece.where, "project": piece.project}):
        return "other"
    return "over" if kind.over and kind.over(now) else "ours"


def _why_not(piece: Piece, message: str, language: str) -> str:
    if _IN_USE.search(message):
        return _words("files" if piece.action == "storage.create_bucket" else "in_use", language)
    first = next((line.strip() for line in str(redact(message)).splitlines() if line.strip()), "")[:200]
    said = _t(language, "Google said no", "Google dijo que no")
    return f"{said}: {first}" if first else _words("crash", language)


def _remove(piece: Piece, language: str) -> Result:
    def result(outcome: str, words: str = "") -> Result:
        return Result(piece, outcome, _words(words or outcome, language))

    allowed = {item.strip() for item in os.environ.get("ALLOWED_PROJECTS", "").split(",") if item.strip()}
    if allowed and piece.project not in allowed:
        return result("left", "project")
    try:
        seen = look(piece)
    except Exception as error:  # noqa: BLE001 - a check that breaks is not a yes
        logger.warning("could not check %s: %s", piece.action, type(error).__name__)
        seen = "unsure"
    if seen in ("unsure", "other"):
        return result("left", seen)
    if seen in ("gone", "over"):
        return result("gone", seen)
    if piece.left == "unsure" and not piece.fresh:
        return result("left", "not_proven")

    name = pieces.KINDS[piece.action].delete
    action = get(name)
    try:
        params = action.params.model_validate(pieces.delete_params(piece.action, piece.where))
        done = action.handler(params, RunContext(piece.project, piece.region, approved=frozenset({name})))
        if not done.ok:
            return Result(piece, "failed", _why_not(piece, done.message, language))
        after = look(piece)
    except Exception as error:  # noqa: BLE001 - the other pieces still get their turn
        logger.warning("%s broke off: %s", name, type(error).__name__)
        return result("failed", "crash")
    return result("removed") if after in ("gone", "over") else result("asked")


def clean_up(book: Ledger, ids: Iterable[str], language: str = "en") -> list[Result]:
    """Removes these pieces, newest first. What is gone comes off the list, the rest stays on it."""
    discover()
    wanted, items = set(ids), book.pieces
    held = {piece.id: piece for piece in items}
    if wanted - set(held):
        raise NotOnTheList
    # What goes away with a piece we remove is reported too.
    doing = [p for p in reversed(items) if p.id in wanted or ((holder := _holder(p, held)) and holder.id in wanted)]
    if os.environ.get("DRY_RUN", "").strip().lower() in {"1", "true", "yes", "on"}:
        return [Result(piece, "left", _words("practice", language)) for piece in doing]

    done: dict[str, Result] = {}
    for piece in doing:
        holder = _holder(piece, held)
        if holder and holder.id in wanted:
            continue  # Known once its holder is done.
        if holder or _by_hand(piece, held):
            done[piece.id] = Result(piece, "by_hand", _words("by_hand", language))
            continue
        emit("info", "worker", _t(language, f"Removing {piece.name}", f"Quitando {piece.name}"))
        done[piece.id] = _remove(piece, language)
        if done[piece.id].status == "gone":
            book.drop([piece.id])
    for piece in doing:
        if piece.id not in done:
            holder = done[_holder(piece, held).id]
            done[piece.id] = Result(piece, holder.outcome, holder.message)
            if holder.status == "gone":
                book.drop([piece.id])
    return [done[piece.id] for piece in doing]
