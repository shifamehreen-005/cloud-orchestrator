from __future__ import annotations

import os
import shutil
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Mapping, Optional, Sequence


@dataclass
class RunResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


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


def _subprocess_backend(args, stdin, timeout, env):
    argv = list(args)
    exe = shutil.which(argv[0])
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


@dataclass(frozen=True)
class Ran:
    """One command, and its answer. None when it was cut off, so nobody knows what it did."""

    args: list[str]
    result: Optional[RunResult]


_watched: ContextVar[Optional[list[Ran]]] = ContextVar("commands_of_this_step", default=None)


@contextmanager
def watching() -> Iterator[list[Ran]]:
    """The commands that run inside this block, oldest first."""
    ran: list[Ran] = []
    mark = _watched.set(ran)
    try:
        yield ran
    finally:
        _watched.reset(mark)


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
    ran = _watched.get()
    try:
        result = _backend(argv, stdin, timeout, env)
    except (FileNotFoundError, PermissionError, ValueError):
        raise  # It never started.
    except Exception:
        if ran is not None:
            ran.append(Ran(argv, None))
        raise
    if ran is not None:
        ran.append(Ran(argv, result))
    return result


def run_gcloud(args: Sequence[str], **kw) -> RunResult:
    return run(["gcloud", *args], **kw)


def run_bq(args: Sequence[str], **kw) -> RunResult:
    return run(["bq", *args], **kw)
