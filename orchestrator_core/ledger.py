"""The list of what this session made, or may have made. Clean-up removes nothing that is not on it.

A piece goes on the list as "trying" before Google is asked for it, so that a crash can't hide it.
Then it is settled: made, "partly" (made, but its step failed) or "unsure" (nobody knows how the command
ended). It leaves the list only when Google clearly refused it, or when it is gone. On your own computer
the list is also saved in a file git ignores, so a later day can still be cleaned up. It holds names
and marks, never a password.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import tempfile
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import IO, Any, Callable, Iterable, Iterator, Mapping, Optional

from orchestrator_core import built, costs, google_errors, pieces, runner
from orchestrator_core.registry import RunContext, get
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.web_guard import is_public

logger = logging.getLogger("orchestrator_core.ledger")

REPO_ROOT = Path(__file__).resolve().parents[1]
FOLDER = ".ledger"


class Unreadable(Exception):
    """The saved file is not one of ours, or it is damaged."""


@dataclass(frozen=True)
class Piece:
    id: str  # Random, for this one try.
    action: str
    name: str
    project: str
    region: str
    where: dict[str, str]
    cost: str
    started: float  # When our create command began and ended.
    made: float
    left: str = ""  # trying, partly or unsure. "" when it was made and its step worked.
    proof: dict[str, str] = field(default_factory=dict)  # "mark" is on the piece, "id" is Google's own.
    seen: bool = False  # Google showed it after our create, so from then on "not there" means gone.

    @property
    def unsure(self) -> bool:
        """Nobody knows if it was made. The program can stop in the middle of "trying"."""
        return self.left in ("trying", "unsure")

    @property
    def may_appear(self) -> bool:
        """Its create was cut off, and Google may still be making it. Not seeing it says nothing yet."""
        slow = pieces.KINDS.get(self.action, pieces.Kind()).later or self.cost not in ("free", "low")
        return self.unsure and not self.seen and slow


def _place(project: str, action: str, spot: Mapping[str, str], name: str) -> str:
    return json.dumps([project, action, sorted(spot.items()) or name])


def place(piece: Piece) -> str:
    """Where it is. A piece made again under the same name has the same place and another id."""
    return _place(piece.project, piece.action, piece.where, piece.name)


def parent_place(piece: Piece) -> str:
    """The place of the piece that holds this one, whoever made it. "" when nothing does."""
    holder = pieces.KINDS.get(piece.action, pieces.Kind()).parent
    keys = pieces.KINDS[holder].keys if holder else ()
    if holder == "vertex.deploy_endpoint":
        keys = ("endpoint", "region")
    if not keys or any(key not in piece.where for key in keys):
        return ""
    return _place(piece.project, holder, {key: piece.where[key] for key in keys}, "")


def list_hash(items: Iterable[Piece]) -> str:
    """A yes to remove names this exact list. A piece made again under the same name changes it."""
    blob = json.dumps(sorted([piece.id, piece.made] for piece in items))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


_TEXTS = ("id", "action", "name", "project", "region", "cost")


def _read_piece(raw: Any) -> Piece:
    """`left` and `proof` may be missing in a file from an older version. Then nothing proves the piece."""
    try:
        piece = Piece(**{key: raw[key] for key in (*_TEXTS, "where", "started", "made")},
                      left=raw.get("left", ""), proof=raw.get("proof", {}), seen=raw.get("seen") is True)
        # These end up in commands, so a value that could be an option is refused. A file's name comes after gs://.
        words = [piece.project, piece.region, *(value for key, value in piece.where.items() if key != "file"), *piece.proof.values()]
        texts = [*(getattr(piece, key) for key in _TEXTS), piece.left, *words, piece.where.get("file", "")]
    except (AttributeError, KeyError, TypeError) as error:
        raise Unreadable(type(error).__name__) from error
    if not all(isinstance(t, str) for t in texts) or not all(isinstance(n, (int, float)) for n in (piece.started, piece.made)):
        raise Unreadable("a value is not a name")
    if any(t.startswith("-") or set(t) & set("\0\r\n") for t in words):
        raise Unreadable("a value is not a name")
    return piece


def _read(path: Path) -> tuple[list[Piece], list[Any]]:
    """The pieces, and the entries that can't be read. One bad entry never hides the others."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], []
    except (OSError, ValueError) as error:
        raise Unreadable(type(error).__name__) from error
    if not isinstance(raw, list):
        raise Unreadable("not a list")
    good, bad = [], []
    for item in raw:
        try:
            good.append(_read_piece(item))
        except Unreadable:
            bad.append(item)
    return good, bad


_file_lock = threading.Lock()
_LOCK_S = 10  # A change takes milliseconds, so this is long.

if os.name == "nt":
    import msvcrt

    def _try_lock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(handle: IO[bytes]) -> None:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(handle: IO[bytes]) -> None:
        fcntl.flock(handle, fcntl.LOCK_UN)


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Only one program at a time reads or changes the file. The system lets go when a program dies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock, open(path.with_suffix(".lock"), "ab") as handle:
        until = time.monotonic() + _LOCK_S
        while True:
            try:
                _try_lock(handle)
                break
            except OSError as error:
                if time.monotonic() > until:
                    raise TimeoutError("another program is using the list") from error
                time.sleep(0.01)
        try:
            yield
        finally:
            _unlock(handle)


class Ledger:
    """One session's pieces, oldest first. `path` is the shared file, or None to keep nothing on disk."""

    def __init__(self, path: Optional[Path] = None, items: Iterable[Piece] = ()) -> None:
        self.path = path
        self._items = list(items)
        self._lock = threading.Lock()
        self._unsaved: list[Callable[[list[Piece]], list[Piece]]] = []  # Tried again with the next change.

    @property
    def pieces(self) -> list[Piece]:
        with self._lock:
            return list(self._items)

    def add(self, piece: Piece) -> None:
        """Puts it on the list, or changes the one with this id where it stands."""
        def change(items: list[Piece]) -> list[Piece]:
            known = any(p.id == piece.id for p in items)
            return [piece if p.id == piece.id else p for p in items] if known else [*items, piece]
        self._change(change)

    def drop(self, ids: Iterable[str]) -> None:
        gone = set(ids)
        if gone:
            self._change(lambda items: [p for p in items if p.id not in gone])

    def _change(self, change: Callable[[list[Piece]], list[Piece]]) -> None:
        with self._lock:
            self._items = change(self._items)
            if self.path is None:
                return
            self._unsaved.append(change)
        try:
            with _locked(self.path):  # Other sessions and programs keep their pieces in the same file.
                items, doing = _read_or_set_aside(self.path), list(self._unsaved)
                for one in doing:
                    items = one(items)
                _write(self.path, items)
                del self._unsaved[: len(doing)]
        except OSError as error:
            logger.warning("the list of what was built could not be saved: %s", type(error).__name__)

    def step(self, action: str, params: Any, ctx: RunContext, name: str = "") -> "Step":
        """Hears the commands of one step and keeps the list right. `name` is what the plan calls it."""
        return Step(self, action, params, ctx, name)


_LOOKS = {"describe", "list", "ls", "show", "get-iam-policy", "version"}  # Commands that change nothing.


class Step(runner.Watcher):
    """What one step makes, from just before the command to the step's own result."""

    def __init__(self, book: Ledger, action: str, params: Any, ctx: RunContext, name: str) -> None:
        self.book, self.action, self.params, self.ctx, self.name = book, action, params, ctx, name
        self.found = get(action)
        self.started = time.time()
        self.parts: dict[str, Piece] = {}  # What this step made or may have made, by kind.
        self.seen: list[tuple[list[str], runner.RunResult]] = []
        self.absent: set[str] = set()  # Kinds Google did not have right before our create.
        self.said_no = False  # Google clearly refused a change.
        self.may_have_changed = False  # A command changed something, or nobody knows.

    # --- before and after each command ---

    def before(self, args: list[str]) -> list[str]:
        try:
            kind = pieces.makes(self.action, args)
            if not kind or (kind in pieces.CHANGES_TOO and not self._was_absent(kind)):
                return args
            known = pieces.KINDS[kind]
            if not known.flags and args[0] == "gcloud" and self._is_new(kind):
                self.absent.add(kind)
            mark = pieces.new_mark(kind) if known.flags else ""
            args = pieces.marked(kind, args, mark)
            # A mark that is the name itself is not needed twice.
            self._begin(kind, args, {"mark": mark} if mark and known.mark else {})
        except Exception as error:  # noqa: BLE001 - the user said yes to the build, so it goes on
            logger.error("could not note what %s is about to make: %s", self.action, type(error).__name__)
        return args

    def after(self, args: list[str], result: Optional[runner.RunResult], started: bool = True) -> None:
        try:
            if started and not self._only_looks(args):
                no = result is not None and google_errors.refused(result)
                self.said_no, self.may_have_changed = self.said_no or no, self.may_have_changed or not no
            if result is not None:
                self.seen.append((args, result))
            kind = pieces.makes(self.action, args)
            if kind in self.parts:
                self._settle(kind, result, started)
        except Exception as error:  # noqa: BLE001 - it stays on the list as it was
            logger.error("could not settle what %s made: %s", self.action, type(error).__name__)

    def starting(self) -> None:
        if self.action not in self.parts:
            self._begin(self.action, [], {})

    def put_mark(self, put: Callable[[str], object]) -> None:
        if self.action not in self.parts:
            return
        mark = pieces.new_mark(self.action)
        self._keep(self.action, proof={"mark": mark})
        try:
            put(mark)
        except Exception as error:  # noqa: BLE001 - the piece is there all the same
            logger.warning("could not mark what %s made: %s", self.action, type(error).__name__)
            self._check_mark(self.action)

    def _only_looks(self, args: list[str]) -> bool:
        named = {str(value) for value in self.params.model_dump().values()}  # A topic can be called "list".
        return any(word in _LOOKS and word not in named for word in args[1:])

    def _was_absent(self, kind: str) -> bool:
        look = pieces.look_command(kind, pieces.where(kind, self.params, self.ctx), self.ctx.project)
        return any(args == look and google_errors.not_found(result) for args, result in self.seen)

    def _is_new(self, kind: str) -> bool:
        """For a kind whose create takes no mark. Where Google can't show it, the handler has looked in its own way."""
        look = pieces.look_command(kind, pieces.where(kind, self.params, self.ctx), self.ctx.project)
        return look is None or self._was_absent(kind) or google_errors.not_found(runner.run(look))

    def _begin(self, kind: str, args: list[str], proof: dict[str, str]) -> None:
        spot = pieces.where(kind, self.params, self.ctx, args=args)
        called = pieces.KINDS.get(kind, pieces.Kind()).called
        name = str(getattr(self.params, called, "") if called else self.name)
        now = time.time()
        piece = Piece(
            id=secrets.token_hex(8), action=kind, name=name, project=self.ctx.project,
            region=spot.get("region") or spot.get("location") or self.ctx.region, where=spot, cost=costs.tier(kind),
            started=now, made=now, left="trying", proof=proof,
        )
        self.parts[kind] = piece
        self.book.add(piece)

    def _keep(self, kind: str, **changed: Any) -> None:
        self.parts[kind] = replace(self.parts[kind], **changed)
        self.book.add(self.parts[kind])

    def _forget(self, kind: str) -> None:
        self.book.drop([self.parts.pop(kind).id])

    def _settle(self, kind: str, result: Optional[runner.RunResult], started: bool) -> None:
        from orchestrator_core import clean_up  # It needs this module first.

        piece = self.parts[kind]
        if not started:
            return self._forget(kind)
        if result is not None and result.ok:
            return self._made(kind, pieces.parsed(result.stdout))
        no = google_errors.kind(result) if result is not None and google_errors.refused(result) else ""
        if no and no != google_errors.ALREADY_EXISTS:
            return self._forget(kind)
        # gcloud tries again by itself, so "already exists" can be about the piece it just made.
        now = clean_up.look(piece) if no or pieces.can_prove(kind, piece.where, piece.proof) else ""
        if now == "ours":
            return self._made(kind, None)
        if no:
            maybe = pieces.KINDS[kind].flags or kind in self.absent
            if not maybe or now in ("other", "no_mark", "gone", "over"):
                return self._forget(kind)  # Somebody else has it.
            return self._keep(kind, left="unsure", made=time.time(), seen=now == "not_proven")
        older = [p for p in self.book.pieces if p.id != piece.id and place(p) == place(piece)]
        if any(clean_up.look(p) == "ours" for p in older):
            return self._forget(kind)  # What is there is not from this try.
        self._keep(kind, left="unsure", made=time.time())

    def _made(self, kind: str, answer: Any) -> None:
        """Google made it. Nothing older can still be at the same place."""
        from orchestrator_core import clean_up

        known, piece = pieces.KINDS[kind], self.parts[kind]
        spot = {**piece.where, **(known.answer(answer) if known.answer and isinstance(answer, dict) else {})}
        self._keep(kind, where=spot, left="partly", made=time.time())
        piece = self.parts[kind]
        if all(piece.where.values()) and piece.where:
            self.book.drop([p.id for p in self.book.pieces if p.id != piece.id and place(p) == place(piece)])
        if known.uid and not (uid := pieces.says_uid(kind, answer)):
            now = clean_up.shown(piece)
            # Somebody can have put another one in its place by now. Then this id is theirs.
            uid = pieces.says_uid(kind, now) if pieces.says_mark(kind, now) == piece.proof.get("mark", "") else ""
        if known.uid and uid:
            self._keep(kind, proof={**piece.proof, "id": uid})
        if known.tag:
            mark = pieces.new_mark(kind)
            self._keep(kind, proof={"mark": mark})
            if not runner.run([*known.tag({**piece.where, "mark": mark}), f"--project={piece.project}", "--quiet"]).ok:
                self._check_mark(kind)

    def _check_mark(self, kind: str) -> None:
        """A mark that is not on the piece proves nothing, so the user is told to look."""
        from orchestrator_core import clean_up

        if pieces.says_mark(kind, clean_up.shown(self.parts[kind]) or {}) != self.parts[kind].proof.get("mark"):
            self._keep(kind, proof={})

    # --- the end of the step ---

    def finish(self, result: ActionResult) -> None:
        """Called once the step really ran. A failed step that left something behind gets details["left"],
        so that the chat and the page can say so."""
        seen = {"action": self.action, "status": result.status.value, "message": result.message}
        if (went := built.outcome(seen)) in {"removed", "gone"}:
            taken = [p for p in self.book.pieces if _was_taken(p, self.action, self.params, self.ctx, result)
                     and not (went == "gone" and p.may_appear)]
            places = {place(p) for p in taken}
            self.book.drop({p.id for p in self.book.pieces if p in taken or parent_place(p) in places})
            return
        if self.found is None or not self.found.creates:
            return self._sure(result)
        said = str(result.details.get("left") or "")  # Some handlers know it themselves.
        if not self.parts and (said or result.status == Status.CREATED):
            self._begin(self.action, [], {})  # Made in a way we did not hear. It can't be proved.
            self._keep(self.action, left="partly" if result.ok else said)
        for kind in list(self.parts):
            piece = self.parts[kind]
            if kind in pieces.BY_CLIENT and piece.left == "trying":
                if not (result.status == Status.CREATED or said):
                    self._forget(kind)  # Google said no, or it was there already.
                    continue
                piece = replace(piece, left=said or "partly", made=time.time())
            named = pieces.KINDS.get(kind, pieces.Kind()).named
            spot = {**piece.where, **(named(self.params, result) if named else {})}
            name = result.resource if kind == self.action and result.resource else piece.name
            left = "unsure" if piece.unsure else ("" if result.ok else "partly")
            piece = replace(piece, name=name, where=spot, left=left)
            if piece != self.parts[kind]:
                self.parts[kind] = piece
                self.book.add(piece)
        if self.parts and not result.ok:
            result.details["left"] = "unsure" if all(p.unsure for p in self.parts.values()) else "partly"
        self._sure(result)

    def _sure(self, result: ActionResult) -> None:
        """Says so when Google refused every change this step asked for."""
        if not result.ok and self.said_no and not (self.may_have_changed or self.parts or result.details.get("left")):
            result.details["nothing_made"] = True


def _was_taken(piece: Piece, action: str, params: Any, ctx: RunContext, result: ActionResult) -> bool:
    """True when this delete was for this piece. A piece with the same name somewhere else stays."""
    if piece.project != ctx.project or pieces.KINDS.get(piece.action, pieces.Kind()).delete != action:
        return False
    given = {key: value or (ctx.region if key in ("region", "location") else "") for key, value in params.model_dump().items()}
    mine = pieces.delete_params(piece.action, piece.where)
    different = [key for key, value in mine.items() if given.get(key) != value]
    # Pages, endpoints and jobs can also be deleted by the name people see.
    by_name = result.resource and (piece.name == result.resource or piece.name.endswith(f"/{result.resource}"))
    return bool(mine) and (not different or bool(by_name and not set(different) - {"dashboard_id", "endpoint", "job_id", "model", "policy"}))


def _aside(path: Path) -> Path:
    return path.with_name(f"{path.stem}.broken-{time.time_ns()}{path.suffix}")


def _keep_bad(path: Path, bad: list[Any]) -> None:
    """Entries that can't be read go to a file of their own, so nothing is lost and the user is told."""
    if bad:
        aside = _aside(path)
        _write(aside, bad)
        logger.warning("part of the saved list could not be read. It is kept as %s", aside.name)


def _read_or_set_aside(path: Path) -> list[Piece]:
    try:
        good, bad = _read(path)
    except Unreadable:
        aside = _aside(path)
        os.replace(path, aside)
        logger.warning("the saved list could not be read. It is kept as %s", aside.name)
        return []
    _keep_bad(path, bad)
    return good


def set_aside(path: Optional[Path] = None) -> list[Path]:
    """Lists that were damaged and are kept next to the good one. They may name pieces that still run."""
    path = path or default_path()
    return sorted(path.parent.glob(f"{path.stem}.broken-*{path.suffix}")) if path else []


def _write(path: Path, items: list[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.stem, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump([asdict(item) if isinstance(item, Piece) else item for item in items], out, indent=1)
            out.flush()
            os.fsync(out.fileno())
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
    """Everything on the saved list, from every session. Raises Unreadable when it is no list at all."""
    path = path or default_path()
    if path is None or not path.exists():
        return Ledger(path)
    try:
        with _locked(path):
            good, bad = _read(path)
            if bad:
                try:
                    _keep_bad(path, bad)
                    _write(path, good)
                except OSError as error:
                    logger.warning("the bad entries could not be moved: %s", type(error).__name__)
            return Ledger(path, good)
    except OSError as error:
        raise Unreadable(type(error).__name__) from error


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
