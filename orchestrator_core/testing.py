from __future__ import annotations

from contextlib import contextmanager

from orchestrator_core import runner
from orchestrator_core.runner import RunResult


class FakeRunner:
    """Records commands. Rules match on an argument prefix; the last matching rule wins.
    Unmatched commands succeed with empty output unless strict=True."""

    def __init__(self, strict: bool = False):
        self.calls: list[dict] = []
        self._rules: list[tuple[list[str], int, str, str]] = []
        self.strict = strict

    def on(self, *prefix: str, returncode: int = 0, stdout: str = "", stderr: str = "") -> "FakeRunner":
        self._rules.append((list(prefix), returncode, stdout, stderr))
        return self

    def __call__(self, args, stdin, timeout, env):
        self.calls.append({"args": list(args), "stdin": stdin, "env": dict(env) if env else None})
        for prefix, rc, out, err in reversed(self._rules):
            if list(args[: len(prefix)]) == prefix:
                return RunResult(list(args), rc, out, err)
        if self.strict:
            raise AssertionError(f"unexpected command: {args}")
        return RunResult(list(args), 0, "", "")

    @property
    def commands(self) -> list[list[str]]:
        return [c["args"] for c in self.calls]


@contextmanager
def fake_runner(strict: bool = False):
    fr = FakeRunner(strict=strict)
    runner.set_backend(fr)
    try:
        yield fr
    finally:
        runner.set_backend(None)
