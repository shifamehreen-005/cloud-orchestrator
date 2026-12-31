"""The list of what this session really made. Clean-up removes nothing that is not on it.

A piece goes on it when our own create command worked, also when a later part of that step
failed ("partly"), or when nobody knows how the command ended ("unsure"). On your own computer the list
is also saved in a file git ignores, so a crash or a later day can still be cleaned up.
It holds names, never a password.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

from orchestrator_core import built, costs, pieces
from orchestrator_core.registry import RunContext, get
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.runner import Ran
from orchestrator_core.web_guard import is_public

logger = logging.getLogger("orchestrator_core.ledger")

REPO_ROOT = Path(__file__).resolve().parents[1]
FOLDER = ".ledger"


class Unreadable(Exception):
    """The saved file is not one of ours, or it is damaged."""


@dataclass(frozen=True)
class Piece:
    id: str
    action: str
    name: str
    project: str
    region: str
    where: dict[str, str]
    cost: str
    started: float  # When our create command began and ended.
    made: float
    left: str = ""  # partly: made, but its step failed. unsure: nobody knows if it was made.
    fresh: bool = False  # We looked just before, and it was not there.


def _id(project: str, action: str, spot: Mapping[str, str], name: str) -> str:
    blob = json.dumps([project, action, sorted(spot.items()) or name])
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def parent_id(piece: Piece) -> str:
    """The id of the piece that holds this one, whoever made it. "" when nothing does."""
    holder = pieces.KINDS.get(piece.action, pieces.Kind()).parent
    keys = pieces.KINDS[holder].keys if holder else ()
    if not keys or any(key not in piece.where for key in keys):
        return ""
    return _id(piece.project, holder, {key: piece.where[key] for key in keys}, "")


def list_hash(items: Iterable[Piece]) -> str:
    """A yes to remove names this exact list. A piece made again under the same name changes it."""
    blob = json.dumps(sorted([piece.id, piece.made] for piece in items))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _read_piece(raw: Any) -> Piece:
    try:
        piece = Piece(**{f.name: raw[f.name] for f in fields(Piece)})
        if not isinstance(piece.fresh, bool):
            raise TypeError
        texts = [piece.id, piece.action, piece.name, piece.project, piece.region, piece.left, *piece.where.values()]
        numbers = [piece.started, piece.made]
    except (AttributeError, KeyError, TypeError) as error:
        raise Unreadable(str(type(error).__name__)) from error
    # These end up in commands, so a value that could be an option is refused.
    if not all(isinstance(t, str) and not t.startswith("-") and t.isprintable() for t in texts) or not all(
        isinstance(n, (int, float)) for n in numbers
    ):
        raise Unreadable("a value is not a name")
    return piece


def _read(path: Path) -> list[Piece]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as error:
        raise Unreadable(type(error).__name__) from error
    if not isinstance(raw, list):
        raise Unreadable("not a list")
    return [_read_piece(item) for item in raw]


_file_lock = threading.Lock()


class Ledger:
    """One session's pieces, oldest first. `path` is the shared file, or None to keep nothing on disk."""

    def __init__(self, path: Optional[Path] = None, items: Iterable[Piece] = ()) -> None:
        self.path = path
        self._items = list(items)
        self._lock = threading.Lock()

    @property
    def pieces(self) -> list[Piece]:
        with self._lock:
            return list(self._items)

    def add(self, piece: Piece) -> None:
        self._change(lambda items: [*(p for p in items if p.id != piece.id), piece])

    def drop(self, ids: Iterable[str]) -> None:
        gone = set(ids)
        if gone:
            self._change(lambda items: [p for p in items if p.id not in gone])

    def _change(self, change: Callable[[list[Piece]], list[Piece]]) -> None:
        with self._lock:
            self._items = change(self._items)
        if self.path is None:
            return
        try:
            with _file_lock:  # Other sessions keep their pieces in the same file.
                _write(self.path, change(_read_or_set_aside(self.path)))
        except OSError as error:
            logger.warning("the list of what was built could not be saved: %s", type(error).__name__)

    def after_step(
        self, action: str, params: Any, ctx: RunContext, result: ActionResult, started: float, ran: Iterable[Ran] = ()
    ) -> None:
        """Called by the worker right after a step really ran, with the commands it ran. A failed step that
        left something behind gets details["left"], so that the chat and the page can say so."""
        seen = {"action": action, "status": result.status.value, "message": result.message}
        if built.outcome(seen) in {"removed", "gone"}:
            taken = {p.id for p in self.pieces if _was_taken(p, action, params, ctx, result)}
            self.drop(taken | {p.id for p in self.pieces if parent_id(p) in taken})
            return
        found = get(action)
        if found is None or not found.creates or (result.ok and result.status != Status.CREATED):
            return
        ran = list(ran)
        if not result.ok and action == "vertex.deploy_endpoint" and (name := pieces.made_name(action, ran)):
            result.details.update(made_endpoint=True, endpoint_id=name.rsplit("/", 1)[-1])
        spot = pieces.where(action, params, ctx, result)
        piece = Piece(
            id=_id(ctx.project, action, spot, result.resource), action=action, name=result.resource, project=ctx.project,
            region=spot.get("region") or spot.get("location") or ctx.region, where=spot, cost=costs.tier(action),
            started=started, made=time.time(),
        )
        if not result.ok:
            from orchestrator_core import clean_up  # It needs this module first.

            left, fresh = pieces.after_failure(action, spot, ctx.project, ran, lambda: clean_up.look(piece) == "ours")
            left = left or str(result.details.get("left") or "")  # Some handlers know it themselves.
            if not left:
                return
            result.details["left"] = left
            piece = replace(piece, left=left, fresh=fresh)
        self.add(piece)


def _was_taken(piece: Piece, action: str, params: Any, ctx: RunContext, result: ActionResult) -> bool:
    """True when this delete was for this piece. A piece with the same name somewhere else stays."""
    if piece.project != ctx.project or pieces.KINDS.get(piece.action, pieces.Kind()).delete != action:
        return False
    given = {key: value or (ctx.region if key in ("region", "location") else "") for key, value in params.model_dump().items()}
    mine = pieces.delete_params(piece.action, piece.where)
    different = [key for key, value in mine.items() if given.get(key) != value]
    # Pages, endpoints and jobs can also be deleted by the name people see.
    by_name = result.resource and (piece.name == result.resource or piece.name.endswith(f"/{result.resource}"))
    return bool(mine) and (not different or bool(by_name and not set(different) - {"dashboard_id", "endpoint", "job_id"}))


def _read_or_set_aside(path: Path) -> list[Piece]:
    try:
        return _read(path)
    except Unreadable:
        aside = path.with_name(f"{path.stem}.broken-{int(time.time())}{path.suffix}")
        os.replace(path, aside)
        logger.warning("the saved list could not be read. It is kept as %s", aside.name)
        return []


def _write(path: Path, items: list[Piece]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.stem, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump([asdict(piece) for piece in items], out, indent=1)
        os.replace(temporary, path)  # Whole or not at all, also when the computer stops here.
    except OSError:
        Path(temporary).unlink(missing_ok=True)
        raise


def default_path() -> Optional[Path]:
    """Online, visitors share the computer, so nothing about them is saved."""
    if is_public():
        return None
    return Path(os.environ.get("LEDGER_FILE") or REPO_ROOT / FOLDER / "pieces.json")


def saved(path: Optional[Path] = None) -> Ledger:
    """Everything on the saved list, from every session. Raises Unreadable."""
    path = path or default_path()
    return Ledger(path, _read(path) if path else [])


_current: ContextVar[Optional[Ledger]] = ContextVar("session_ledger", default=None)
_own: Optional[Ledger] = None


@contextmanager
def using(book: Ledger) -> Iterator[Ledger]:
    """What is made inside this block goes on `book`."""
    mark = _current.set(book)
    try:
        yield book
    finally:
        _current.reset(mark)


def current() -> Ledger:
    """This session's list. A chat that has none, such as adk web, shares one for the whole program."""
    global _own
    book = _current.get()
    if book is None:
        book = _own = _own or Ledger(default_path())
    return book
