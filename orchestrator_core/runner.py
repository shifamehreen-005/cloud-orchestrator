from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable, Mapping, Optional, Sequence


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


def _subprocess_backend(args, stdin, timeout, env):
    argv = list(args)
    exe = shutil.which(argv[0])
    if exe:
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
    return _backend(argv, stdin, timeout, env)


def run_gcloud(args: Sequence[str], **kw) -> RunResult:
    return run(["gcloud", *args], **kw)


def run_bq(args: Sequence[str], **kw) -> RunResult:
    return run(["bq", *args], **kw)
