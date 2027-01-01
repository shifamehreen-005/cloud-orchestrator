"""Read-only questions to Google, side by side, and each one once per plan.

What Google says about a project, its services and its billing may be used again for a few minutes. It is kept
on one visitor, for one login and one project, so it can't reach anybody else. Nothing else is ever kept:
not a limit, not whether a piece is there, and nothing for a build.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from typing import Callable, Iterator, Optional, Sequence

from orchestrator_core import busy, google_code, google_http, runner
from orchestrator_core.runner import RunResult

AT_ONCE = 4  # Starts of gcloud at the same moment, for one plan.
KEEP_S = 5 * 60
_now = time.monotonic


class Known:
    """Google's good answers for one visitor: for one login and one project at a time."""

    def __init__(self) -> None:
        self._whose: tuple[str, str] = ("", "")
        self._answers: dict[tuple[str, ...], tuple[float, RunResult]] = {}

    def open(self, login: str, project: str) -> None:
        """Another login or project starts over."""
        if self._whose != (login, project) or not login:
            self.forget()
        self._whose = (login, project)

    def get(self, command: tuple[str, ...]) -> Optional[RunResult]:
        at, answer = self._answers.get(command, (0.0, None))
        return answer if answer and _now() - at < KEEP_S else None

    def put(self, answers: dict[tuple[str, ...], tuple[float, RunResult]]) -> None:
        if self._whose[0]:
            self._answers.update(answers)

    def forget(self) -> None:
        self._answers.clear()

    def is_empty(self) -> bool:
        return not self._answers


_known: ContextVar[Optional[Known]] = ContextVar("what_google_said", default=None)


@contextmanager
def using(known: Known) -> Iterator[None]:
    """The checks inside this block are for the visitor who has `known`. Outside of one nothing is kept."""
    mark = _known.set(known)
    try:
        yield
    finally:
        _known.reset(mark)


def _run(command: tuple[str, ...], timeout: float, own_token: Callable[[], str]) -> tuple[float, RunResult]:
    """Over HTTPS, or with gcloud when that gives no clear answer. Google's temporary limits get two more tries."""
    said = google_http.ask(command, own_token) or busy.retry(lambda: runner.run_gcloud(command, timeout=timeout), lambda r: "" if r.ok else r.stderr or r.stdout)
    return _now(), said


def _is_good(answer: RunResult) -> bool:
    try:
        json.loads(answer.stdout)
    except ValueError:
        return False
    return answer.ok


class Questions:
    """The questions of one plan. `now` is the one that is being waited for."""

    def __init__(self, pool: ThreadPoolExecutor) -> None:
        self._pool = pool
        self._asked: dict[tuple[str, ...], Future] = {}
        self._may_keep: set[tuple[str, ...]] = set()
        self._known: Optional[Known] = None
        self._token: Optional[Future] = None
        self.now: tuple[str, ...] = ()

    def remember(self, login: str, project: str) -> None:
        """From here on, answers from this visitor's last few minutes may be used."""
        if known := _known.get():
            known.open(login, project)
            self._known = known

    def _own_token(self, project: str) -> Callable[[], str]:
        """This computer's token, asked for once per plan, also when there is none. The questions wait for it."""
        if google_code.visitors_own():
            return lambda: ""
        if self._token is None:
            self._token = self._pool.submit(copy_context().run, google_http.own_token, project)
        return self._token.result

    def login(self, project: str) -> str:
        """Tells this computer's login from another one. "" when gcloud has to say if there is one."""
        return google_code.mark_of(self._own_token(project)())

    def start(self, command: Sequence[str], keep: bool = False, timeout: float = 600) -> None:
        """Ask, without waiting for the answer. `keep` says that the next plan may use it too."""
        key = tuple(command)
        if key in self._asked:
            return
        if keep and self._known and (answer := self._known.get(key)):
            self._asked[key] = Future()
            self._asked[key].set_result((0.0, answer))
            return
        if keep:
            self._may_keep.add(key)
        project = next((word.partition("=")[2] for word in key if word.startswith("--project=")), "")
        own = self._own_token(project) if google_http.knows(key) else lambda: ""
        # A context of its own: the thread has the visitor's code for this question, and nothing after it.
        self._asked[key] = self._pool.submit(copy_context().run, _run, key, timeout, own)

    def ask(self, command: Sequence[str], keep: bool = False) -> RunResult:
        """The answer. A check that broke off raises here, as if it had run in this thread."""
        self.start(command, keep)
        self.now = tuple(command)
        return self._asked[self.now].result()[1]

    def keep(self) -> None:
        """The plan was not blocked, so its good answers may be used again."""
        if self._known:
            done = {key: self._asked[key].result() for key in self._may_keep if self._asked[key].done() and not self._asked[key].exception()}
            self._known.put({key: (at, answer) for key, (at, answer) in done.items() if _is_good(answer)})


@contextmanager
def asking() -> Iterator[Questions]:
    """No thread is left when this ends, so none can outlive the request it has a code for."""
    pool = ThreadPoolExecutor(AT_ONCE, thread_name_prefix="check")
    try:
        yield Questions(pool)
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def anything_kept() -> bool:
    known = _known.get()
    return known is not None and not known.is_empty()


def forget() -> None:
    """Before a build, and after a "no", so that the next check asks Google, also for a token."""
    google_http.forget()
    if known := _known.get():
        known.forget()
