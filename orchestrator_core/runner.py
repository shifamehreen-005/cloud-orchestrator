from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterator, Mapping, Optional, Sequence

from orchestrator_core import google_code


@dataclass
class RunResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


logger = logging.getLogger("orchestrator_core.runner")

Backend = Callable[[list[str], Optional[str], float, Optional[Mapping[str, str]]], RunResult]


# Cloud SDK launchers, relative to the SDK root.
_SDK_SCRIPTS = {"gcloud": ("lib", "gcloud.py"), "bq": ("bin", "bootstrapping", "bq.py")}
_CMD_UNSAFE = frozenset('&|<>^%!"')


def _is_batch(exe: str) -> bool:
    return exe.lower().endswith((".cmd", ".bat"))


def _batch_free_command(exe: str, argv: list[str], env):
    """Run a Cloud SDK .cmd launcher's Python script directly.

    Windows runs .cmd files through cmd.exe even with shell=False, and cmd.exe
    treats characters such as & in an argument as syntax. Calling the bundled
    Python skips cmd.exe. Without it, refuse arguments cmd.exe could interpret.
    """
    base = dict(os.environ if env is None else env)
    root = Path(exe).resolve().parent.parent
    script = root.joinpath(*_SDK_SCRIPTS.get(argv[0], ("missing",)))
    python = Path(base.get("CLOUDSDK_PYTHON") or root / "platform" / "bundledpython" / "python.exe")
    if script.is_file() and python.is_file():
        base.pop("PYTHONHOME", None)
        base["CLOUDSDK_ROOT_DIR"] = str(root)
        base["PATH"] = str(root / "bin" / "sdk") + os.pathsep + base.get("PATH", "")
        flags = [] if base.get("CLOUDSDK_PYTHON_SITEPACKAGES") else ["-S"]
        return [str(python), *flags, str(script), *argv[1:]], base
    if any(ch in _CMD_UNSAFE for arg in argv[1:] for ch in arg):
        raise ValueError("argument contains a character that is unsafe for a Windows .cmd launcher")
    return [exe, *argv[1:]], env


# --- which gcloud and bq ---

INSTALL = "https://cloud.google.com/sdk/docs/install"
_START_S = 90  # The first start after an install or an update is slow.


@dataclass(frozen=True)
class Tool:
    """The copy of gcloud or bq that is used. `path` is "" when none of the `found` copies starts."""

    name: str
    path: str
    version: str  # "" when it does not say.
    found: int

    def older_than(self, *version: int) -> bool:
        return bool(self.version) and _numbers(self.version) < version


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def _version(exe: str) -> str:
    """Every Cloud SDK has its version in a file next to its bin folder."""
    try:
        text = (Path(exe).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""
    return text if re.fullmatch(r"\d+(?:\.\d+)*", text) else ""


def _installs(name: str) -> tuple[str, ...]:
    """Every copy on the PATH, the newest first."""
    found: dict[str, str] = {}
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip('"')
        exe = shutil.which(name, path=folder) if folder else None
        # Windows also looks in the current folder, which is not on the PATH.
        if exe and os.path.normcase(os.path.dirname(os.path.abspath(exe))) == os.path.normcase(os.path.abspath(folder)):
            found.setdefault(os.path.normcase(os.path.realpath(exe)), exe)
    return tuple(sorted(found.values(), key=lambda exe: _numbers(_version(exe)), reverse=True))


def _starts(name: str, exe: str) -> bool:
    """Tried twice, because the answer is kept, and a computer short of memory can refuse a start for a moment."""
    for last in (False, True):
        try:
            if _run_exe(exe, [name, "version"], None, _START_S, None).ok:
                return True
            why = "it ended with an error"
        except subprocess.TimeoutExpired:
            why, last = "it took too long", True  # It had its time.
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            why = type(error).__name__
        logger.info("%s did not start: %s", name, why)
        if last:
            break
        time.sleep(1)
    return False


@lru_cache(maxsize=16)
def _pick(name: str, installs: tuple[str, ...]) -> Tool:
    exe = next((exe for exe in installs if _starts(name, exe)), "")
    logger.info("%s: %d installed, using %s", name, len(installs), exe or "none")
    return Tool(name, exe, _version(exe) if exe else "", len(installs))


def tool(name: str) -> Optional[Tool]:
    """The newest gcloud or bq on this computer that starts. None while a fake one is used."""
    return _pick(name, _installs(name)) if is_real() else None


def tool_problem(name: str) -> str:
    """Why there is no gcloud or bq to use, in plain words, or ""."""
    got = tool(name)
    if got is None or got.path:
        return ""
    if not got.found:
        said = f"Google Cloud's {name} tool is not on this computer. Install it"
    elif got.found == 1:
        said = f"Google Cloud's {name} tool doesn't start on this computer. Install it again"
    else:
        said = f"None of the {got.found} copies of {name} on this computer starts. Install it again"
    return f"{said}, then try again: {INSTALL}"


def tool_choice(name: str) -> str:
    """Which copy is used, when there is more than one. Else ""."""
    got = tool(name)
    if got is None or not got.path or got.found < 2:
        return ""
    return f"This computer has {got.found} copies of {name}. I use version {got.version or '?'}: {got.path}"


def _subprocess_backend(args, stdin, timeout, env):
    exe = shutil.which(args[0])
    if args[0] in _SDK_SCRIPTS:
        installs = _installs(args[0])
        exe = installs[0] if len(installs) == 1 else _pick(args[0], installs).path
        if not exe:
            raise FileNotFoundError(tool_problem(args[0]) or f"{args[0]} was not found")
    return _run_exe(exe, args, stdin, timeout, env)


def _run_exe(exe: Optional[str], args, stdin, timeout, env) -> RunResult:
    argv = list(args)
    if exe and _is_batch(exe):
        argv, env = _batch_free_command(exe, argv, env)
    elif exe:
        argv[0] = exe
    proc = subprocess.run(
        argv,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=dict(env) if env is not None else None,
        shell=False,
        check=False,
    )
    return RunResult(list(args), proc.returncode, proc.stdout, proc.stderr)


_backend: Backend = _subprocess_backend


def set_backend(backend: Optional[Backend]) -> None:
    """Tests swap in a fake. None restores the real subprocess backend."""
    global _backend
    _backend = backend or _subprocess_backend


def is_real() -> bool:
    """False while tests use a fake gcloud."""
    return _backend is _subprocess_backend


class Watcher:
    """Hears about each command of a block, before Google does and after. This one changes nothing."""

    def before(self, args: list[str]) -> list[str]:
        """The command that will really run. It may get flags that mark or protect a piece."""
        return args

    def after(self, args: list[str], result: Optional[RunResult], started: bool = True) -> None:
        """`result` is None when it was cut off, so nobody knows what it did, or when it never started."""

    def starting(self) -> None:
        """Google's Python client is about to make something, so there is no command to see."""

    def put_mark(self, put: Callable[[str], object]) -> None:
        """The handler can put a mark on the piece it just made, by calling `put` with it."""


_watched: ContextVar[Optional[Watcher]] = ContextVar("who_hears_the_commands", default=None)


@contextmanager
def watching(watcher: Optional[Watcher]) -> Iterator[None]:
    """`watcher` hears the commands that run inside this block. Nobody does inside watching(None)."""
    mark = _watched.set(watcher)
    try:
        yield
    finally:
        _watched.reset(mark)


def starting() -> None:
    """Call this right before Google's Python client makes something."""
    if watcher := _watched.get():
        with watching(None):
            watcher.starting()


def put_mark(put: Callable[[str], object]) -> None:
    """For a piece whose create command takes no mark: `put` gets one, and puts it on the piece."""
    if watcher := _watched.get():
        with watching(None):
            watcher.put_mark(put)


def run(
    args: Sequence[str],
    stdin: Optional[str] = None,
    timeout: float = 600,
    env: Optional[Mapping[str, str]] = None,
) -> RunResult:
    argv = [str(a) for a in args]
    if not argv:
        raise ValueError("empty command")
    for a in argv:
        if "\x00" in a or "\n" in a:
            raise ValueError("control character in argument")
    if no := google_code.refusal(argv):  # Before the watcher, because nothing starts.
        return RunResult(argv, 1, "", no)
    watcher = _watched.get()
    if watcher is None:
        return google_code.call(_backend, argv, stdin, timeout, env)
    with watching(None):  # What the watcher runs itself is not part of the step.
        argv = watcher.before(argv)
        try:
            result = google_code.call(_backend, argv, stdin, timeout, env)
        except (FileNotFoundError, PermissionError, ValueError):
            watcher.after(argv, None, started=False)
            raise
        except Exception:
            watcher.after(argv, None)
            raise
        watcher.after(argv, result)
    return result


def run_gcloud(args: Sequence[str], **kw) -> RunResult:
    return run(["gcloud", *args], **kw)


def run_bq(args: Sequence[str], **kw) -> RunResult:
    return run(["bq", *args], **kw)
