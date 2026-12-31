"""Removes the pieces on the ledger, and nothing else.

For each piece, newest first: look at it, compare its mark or Google's own id with the one on the
ledger, delete it with the same action the chat uses, then look again. Only "not found" counts as
gone, and not even that when the create was cut off and Google may still be making it. A name or a time is no proof, so a piece without a proof is never deleted here. It is named,
with a link, and the user looks at it.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Optional

from orchestrator_core import google_code, google_errors, pieces, runner
from orchestrator_core.console import console_url
from orchestrator_core.events import emit
from orchestrator_core.ledger import Ledger, Piece, parent_place, place
from orchestrator_core.plain_words import type_name
from orchestrator_core.registry import RunContext, discover, get
from orchestrator_core.results import redact

logger = logging.getLogger("orchestrator_core.clean_up")

COMMAND = "python scripts/cleanup.py"

_IN_USE = re.compile(r"not empty|still in use|being used|\b409\b|in use by", re.I)


class NotOnTheList(Exception):
    """Someone asked for a piece this session did not make."""


@dataclass(frozen=True)
class Result:
    """`status` is gone, failed or by_hand. `outcome` says more: removed, gone (it already was), checked
    (the user looked), asked (Google is not done), left (not touched), failed or by_hand."""

    piece: Piece
    outcome: str
    message: str
    warning: str = ""  # Said in red.
    seen: bool = False  # Google showed it in this look.

    @property
    def status(self) -> str:
        return {"removed": "gone", "gone": "gone", "checked": "gone", "by_hand": "by_hand"}.get(self.outcome, "failed")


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
        "not_yet": ("I can't see it, but Google may still be making it, so I kept it on the list. Look in Google Cloud again in a few minutes.",
                    "No la veo, pero puede que Google aún la esté creando, así que la dejé en la lista. Mira en Google Cloud otra vez en unos minutos."),
        "no_mark": ("My mark is not on this one, so I can't tell if I made it, and I left it alone. Look at it in Google Cloud.",
                    "Esta no tiene mi marca, así que no sé si la hice yo y no la toqué. Mírala en Google Cloud."),
        "checked": ("You checked it, so it's off the list.", "Tú lo revisaste, así que la quité de la lista."),
        "still_there": ("I can still see it in Google Cloud, so it stays on the list.", "Todavía la veo en Google Cloud, así que sigue en la lista."),
        "no_word": ("I know I made this one, so it stays on the list until Google says it is gone. Press Remove everything to check.",
                    "Sé que esta la hice yo, así que sigue en la lista hasta que Google diga que ya no está. Usa la limpieza para revisar."),
        "maybe_costs": ("If it was made, it can cost money until you delete it.", "Si se creó, puede costar dinero hasta que la borres."),
        "not_proven": ("Check this one yourself. I can't prove that I made it, so I left it alone.",
                       "Revisa esta pieza tú. No puedo probar que la hice yo, así que no la toqué."),
        "shared": ("It also runs a model I didn't put there, so I left it alone. Look at it in Google Cloud.",
                   "También ejecuta un modelo que yo no puse, así que no lo toqué. Míralo en Google Cloud."),
        "partly": ("Partly set up. It's in your cloud all the same.", "Quedó a medias. Aun así está en tu nube."),
        "not_sure": ("Not sure it was made. Check Google Cloud.", "No sé si se creó. Revisa Google Cloud."),
        "other": ("This is not the one I made, so I left it alone.", "Esta no es la que yo hice, así que no la toqué."),
        "project": ("This project is not on the allowed list, so I left it alone.",
                    "Este proyecto no está en la lista permitida, así que no la toqué."),
        "practice": ("Practice mode is on, so nothing was removed.", "El modo de práctica está activo, así que no se quitó nada."),
        "by_hand": ("Check this one yourself. I can't remove it, so delete it in Google Cloud.",
                    "Revisa esta pieza tú. No puedo quitarla, así que bórrala en Google Cloud."),
        "costs": ("It can cost money until you delete it.", "Puede costar dinero hasta que la borres."),
        "files": ("It still has files I didn't put there, so I left it. Delete it in Google Cloud if you don't need them.",
                  "Todavía tiene archivos que yo no puse, así que no la toqué. Bórrala en Google Cloud si no los necesitas."),
        "in_use": ("Something else still uses it, so Google kept it. Delete that first, in Google Cloud.",
                   "Otra cosa todavía la usa, así que Google la dejó. Borra eso primero en Google Cloud."),
        "crash": ("I couldn't remove this one. Look at it in Google Cloud.", "No pude quitar esta pieza. Mírala en Google Cloud."),
    }[key])


def _by_place(items: Iterable[Piece]) -> dict[str, Piece]:
    """The newest piece at each place. One we are sure of goes before one we are not."""
    return {place(piece): piece for piece in sorted(items, key=lambda p: not p.unsure)}


def _holder(piece: Piece, held: Mapping[str, Piece]) -> Optional[Piece]:
    """The piece this one goes away with, when we made both."""
    kind = pieces.KINDS.get(piece.action, pieces.Kind())
    if kind.delete and not kind.goes_along:
        return None
    return held.get(parent_place(piece))


def _provable(piece: Piece) -> bool:
    return pieces.can_prove(piece.action, piece.where, piece.proof)


def _can_remove(piece: Piece, held: Mapping[str, Piece]) -> bool:
    holder = _holder(piece, held)
    return _provable(holder) if holder and not _provable(piece) else _provable(piece)


def _why_by_hand(piece: Piece) -> str:
    return "not_proven" if pieces.KINDS.get(piece.action, pieces.Kind()).delete else "by_hand"


def _warning(piece: Piece, language: str) -> str:
    """The red line for a piece that is not removed."""
    if piece.cost in ("free", "low"):
        return ""
    return _words("maybe_costs" if piece.may_appear else "costs", language)


def standing(book: Ledger, language: str = "en") -> list[dict[str, Any]]:
    """The pieces this session made that are still there, for the page. One nobody is sure of is on it too."""
    items = book.pieces
    held = _by_place(items)
    rows = []
    for piece in items:
        holder, can = _holder(piece, held), _can_remove(piece, held)
        notes = []
        if piece.left:
            notes.append(_words("partly" if piece.left == "partly" else "not_sure", language))
        if holder and can:
            notes = [*(notes if piece.unsure else []), _t(language, f"Goes away with {holder.name}.", f"Se va junto con {holder.name}.")]
        elif not can:
            notes.append(_words(_why_by_hand(piece), language))
        rows.append({
            "id": piece.id, "action": piece.action, "label": type_name(piece.action, language), "name": piece.name,
            "cost": piece.cost, "console_url": console_url(piece.action, piece.name, piece.project, piece.region),
            "can_remove": can, "note": " ".join(notes), "left": "unsure" if piece.unsure else piece.left,
            "can_say_gone": piece.unsure,
            # Nothing here will remove it, or it may not be there yet, so this one is said in red.
            "warning": _warning(piece, language) if not can or piece.may_appear else "",
        })
    return rows


def _look(piece: Piece) -> tuple[str, Any]:
    """gone, unsure, or there, and what Google shows."""
    command = pieces.look_command(piece.action, piece.where, piece.project)
    if command is None:
        return "unsure", None
    answer = runner.run(command)
    if not answer.ok:
        return ("gone" if google_errors.not_found(answer) else "unsure"), None
    now = pieces.parsed(answer.stdout)
    return ("there", now) if isinstance(now, dict) and now else ("unsure", None)


def shown(piece: Piece) -> Any:
    """What Google shows for this piece now, or None."""
    return _look(piece)[1]


def _judge(piece: Piece) -> tuple[str, Any]:
    kind = pieces.KINDS.get(piece.action, pieces.Kind())
    seen, now = _look(piece)
    if seen == "gone" and piece.may_appear and not kind.absent:
        return "not_yet", now
    if seen != "there":
        return seen, now  # A model can't be on an endpoint that is gone.
    if kind.absent and kind.absent(now, piece.where):
        return "not_yet" if piece.may_appear else "gone", now
    if kind.over and kind.over(now):
        return "over", now
    if not _provable(piece):
        return "not_proven", now
    if not pieces.proved(piece.action, piece.where, piece.proof, now):
        lost = not piece.proof.get("id") and not kind.itself and not pieces.says_mark(piece.action, now)
        return "no_mark" if lost else "other", now  # A label can be taken off a piece that is ours.
    if piece.unsure and kind.untouched and not kind.untouched(now):
        return "not_proven", now  # Our command may have changed one that somebody else made.
    return "ours", now


def look(piece: Piece) -> str:
    """ours, other (somebody else's, under the same name), no_mark, not_proven, unsure, not_yet, gone or over."""
    return _judge(piece)[0]


class _OnlyThisOne(runner.Watcher):
    """Google refuses the delete when the piece was changed or replaced after our look."""

    def __init__(self, flag: str) -> None:
        self.flag = flag

    def before(self, args: list[str]) -> list[str]:
        return [*args, self.flag] if {"delete", "rm"} & set(args[:4]) else args


def _why_not(piece: Piece, message: str, language: str) -> str:
    if _IN_USE.search(message):
        return _words("files" if piece.action == "storage.create_bucket" else "in_use", language)
    first = next((line.strip() for line in str(redact(message)).splitlines() if line.strip()), "")[:200]
    said = _t(language, "Google said no", "Google dijo que no")
    return f"{said}: {first}" if first else _words("crash", language)


def _not_now(piece: Piece) -> str:
    """Why the visitor's code can't be used for this piece, or ""."""
    if not google_code.visitors_own():
        return ""
    if google_code.ran_out():
        return google_code.WORDS["expired_token"]
    if not google_code.is_here():
        return google_code.WORDS["no_token"]
    if piece.project != google_code.default_project():
        return f"It is in {piece.project}. Pick that project on the Connect step, then try again."
    return ""


def _remove(piece: Piece, language: str, mine: Iterable[str] = ()) -> Result:
    """`mine` holds the ids of what we put in this piece ourselves."""
    seen = ""

    def result(outcome: str, words: str = "") -> Result:
        red = _warning(piece, language) if outcome != "gone" and seen in ("no_mark", "not_yet") else ""
        return Result(piece, outcome, _words(words or outcome, language), red, seen == "ours")

    if words := _not_now(piece):
        return Result(piece, "left", words)
    allowed = {item.strip() for item in google_code.allowed_projects().split(",") if item.strip()}
    if allowed and piece.project not in allowed:
        return result("left", "project")
    try:
        seen, now = _judge(piece)
    except Exception as error:  # noqa: BLE001 - a check that breaks is not a yes
        logger.warning("could not check %s: %s", piece.action, type(error).__name__)
        seen, now = "unsure", None
    if seen in ("unsure", "other", "no_mark", "not_proven", "not_yet"):
        return result("left", seen)
    if seen in ("gone", "over"):
        return result("gone", seen)
    kind = pieces.KINDS[piece.action]
    if kind.strangers and kind.strangers(now) - set(mine):
        return result("left", "shared")
    flag, field = kind.guard
    only = str(now.get(field) or "") if flag else ""
    if flag and not only:
        return result("left", "unsure")  # Without it the delete could take a newer one.

    name = kind.delete
    action = get(name)
    try:
        params = action.params.model_validate(pieces.delete_params(piece.action, piece.where))
        with runner.watching(_OnlyThisOne(f"{flag}={only}") if flag else None):
            done = action.handler(params, RunContext(piece.project, piece.region, approved=frozenset({name})))
        if not done.ok:
            return Result(piece, "failed", _why_not(piece, done.message, language), seen=True)
        after = look(replace(piece, seen=True))
    except Exception as error:  # noqa: BLE001 - the other pieces still get their turn
        logger.warning("%s broke off: %s", name, type(error).__name__)
        return result("failed", "crash")
    # "other" means ours is gone and somebody already made a new one.
    return result("removed") if after in ("gone", "over", "other") else result("asked")


def clean_up(book: Ledger, ids: Iterable[str], language: str = "en") -> list[Result]:
    """Removes these pieces, newest first. What is gone comes off the list, the rest stays on it."""
    discover()
    wanted, items = set(ids), book.pieces
    held = _by_place(items)
    if wanted - {piece.id for piece in items}:
        raise NotOnTheList
    # What goes away with a piece we remove is reported too.
    doing = [p for p in reversed(items) if p.id in wanted or ((holder := _holder(p, held)) and holder.id in wanted)]
    if os.environ.get("DRY_RUN", "").strip().lower() in {"1", "true", "yes", "on"}:
        return [Result(piece, "left", _words("practice", language)) for piece in doing]

    done: dict[str, Result] = {}

    def settle(piece: Piece, result: Result) -> None:
        done[piece.id] = result
        if result.status == "gone":
            book.drop([piece.id])
        elif result.seen and piece.unsure and not piece.seen:
            book.add(replace(piece, seen=True))

    def alone(piece: Piece) -> Result:
        if not _provable(piece):
            return _by_hand(piece, language)
        emit("info", "worker", _t(language, f"Removing {piece.name}", f"Quitando {piece.name}"))
        mine = {p.where.get("deployed_model", "") for p in items if parent_place(p) == place(piece)}
        return _remove(piece, language, mine)

    later = []
    for piece in doing:
        holder = _holder(piece, held)
        if holder and holder.id in wanted:
            later.append(piece)  # Known once its holder is done.
        else:
            settle(piece, alone(piece))
    for piece in later:
        holder = done[_holder(piece, held).id]
        if holder.status == "gone" or not _provable(piece):
            settle(piece, Result(piece, holder.outcome, holder.message))
        else:
            settle(piece, alone(piece))  # The holder stays, and this part of it is ours.
    return [done[piece.id] for piece in doing]


def _by_hand(piece: Piece, language: str) -> Result:
    """Never deleted here. It comes off the list once Google says it is gone, or finished."""
    if words := _not_now(piece):
        return Result(piece, "by_hand", words, _warning(piece, language))
    try:
        seen = look(piece)
    except Exception as error:  # noqa: BLE001 - then it stays on the list
        logger.warning("could not check %s: %s", piece.action, type(error).__name__)
        seen = "unsure"
    if seen in ("gone", "over"):
        return Result(piece, "gone", _words(seen, language))
    words = "not_yet" if seen == "not_yet" else _why_by_hand(piece)
    return Result(piece, "by_hand", _words(words, language), _warning(piece, language), seen == "not_proven")


def say_gone(book: Ledger, piece_id: str, language: str = "en") -> list[Result]:
    """The user looked in Google Cloud and says a piece nobody was sure of is not there. Nothing is deleted.
    We look once more, and while Google still shows it, it stays."""
    items = book.pieces
    piece = next((p for p in items if p.id == piece_id), None)
    if piece is None:
        raise NotOnTheList
    if words := _not_now(piece):
        return [Result(piece, "left", words)]
    if not piece.unsure:
        return [Result(piece, "left", _words("no_word", language), _warning(piece, language))]
    try:
        now = look(piece)
    except Exception as error:  # noqa: BLE001 - then the user's own look is all there is
        logger.warning("could not check %s: %s", piece.action, type(error).__name__)
        now = "unsure"
    if now in ("ours", "not_proven", "no_mark"):
        book.add(replace(piece, seen=True))
        return [Result(piece, "left", _words("still_there", language), _warning(replace(piece, seen=True), language), True)]
    inside = [p for p in items if p is not piece and parent_place(p) == place(piece)]
    book.drop([p.id for p in (piece, *inside)])
    return [Result(p, "checked", _words("checked", language)) for p in (piece, *inside)]
