#!/usr/bin/env python3
"""Checks every gcloud and bq command we use against the ones that are really installed.

    python scripts/check_commands.py            Runs the tests, and checks each command our code gave the fake cloud.
    python scripts/check_commands.py --help-too Also asks gcloud itself, with --help, for each command. Takes minutes.

A fake cloud says yes to anything, so it can't show that a command does not exist. During every test run
conftest.py uses `Installed` too: a test fails when our code runs a gcloud command that does not exist.
Nothing here talks to Google Cloud. Without gcloud on the computer there is nothing to check.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from orchestrator_core import runner  # noqa: E402

OUT = "CHECK_COMMANDS_OUT"  # A folder where each test program writes the commands it saw.
_BQ_FLAG = re.compile(r"(?:-(\w),)?--(\[no\])?(\w+):")


class Installed:
    """What one Cloud SDK can do, read from the command lists it ships with."""

    def __init__(self, root: Path) -> None:
        self.root = root
        text = (root / "data" / "cli" / "gcloud_completions.py").read_text(encoding="utf-8")
        self.gcloud: dict[str, Any] = json.loads(text[text.index("{"):])  # A Python file, but its list is plain JSON.
        self.bq: dict[str, Any] = json.loads((root / "data" / "cli" / "bq.json").read_text(encoding="utf-8"))

    @property
    def version(self) -> str:
        return (self.root / "VERSION").read_text(encoding="utf-8").strip()

    def path(self, args: Iterable[str]) -> tuple[list[str], str]:
        """The command's own words, and what is wrong with them."""
        args, node, path = list(args), self.gcloud, []
        for word in args[1:]:
            if word.startswith("-") or not node["commands"]:
                break
            if word not in node["commands"]:
                return path, f"there is no `gcloud {' '.join([*path, word])}`"
            path.append(word)
            node = node["commands"][word]
        return path, f"`gcloud {' '.join(path)}` is a group, not a command" if node["commands"] else ""

    def problem(self, args: list[str]) -> str:
        """Why this command can't work, or "". The flags of bq commands are only in `bq help`, see bq_flags."""
        if args[0] == "bq":
            command = next((word for word in args[1:] if not word.startswith("-")), "")
            if command not in self.bq["commands"]:
                return f"there is no `bq {command}`"
            wrong = [f for f in flags(args[: args.index(command)]) if f not in self.bq["flags"] and f not in {"--quiet", "--nouse_cache"}]
            return f"`bq` has no {', '.join(wrong)} before the command" if wrong else ""
        if args[0] != "gcloud":
            return ""
        path, wrong = self.path(args)
        if wrong:
            return wrong
        node, known = self.gcloud, set(self.gcloud["flags"])
        for word in path:
            node = node["commands"][word]
            known |= set(node["flags"])
        missing = [f for f in flags(args) if f not in known and f.replace("--no-", "--", 1) not in known]
        return f"`gcloud {' '.join(path)}` has no {', '.join(missing)}" if missing else ""


def flags(args: Iterable[str]) -> list[str]:
    return [word.partition("=")[0] for word in args if word.startswith("-")]


@lru_cache(maxsize=1)
def newest() -> Optional[Installed]:
    """The newest Cloud SDK on this computer, or None."""
    for exe in runner._installs("gcloud"):
        try:
            return Installed(Path(exe).resolve().parent.parent)
        except (OSError, ValueError):
            continue
    return None


def _plain(file: str) -> str:
    return os.path.normcase(os.path.abspath(file))  # Never reads the disk: this runs for every command.


_NOT_THE_CALLER = {_plain(str(file)) for file in (runner.__file__, __file__, ROOT / "conftest.py")}
_HERE = _plain(str(ROOT)) + os.sep


def _ours() -> bool:
    """True when our own code asked for the command now running, and not a test."""
    frame = sys._getframe(1)
    while frame and _plain(frame.f_code.co_filename) in _NOT_THE_CALLER:
        frame = frame.f_back
    file = _plain(frame.f_code.co_filename) if frame else ""
    parts = file.removeprefix(_HERE).split(os.sep)
    return file.startswith(_HERE) and not parts[-1].startswith("test_") and not {"tests", "e2e", "offline_tests"} & set(parts)


class Watch:
    """Hears every command that tests give to a fake cloud."""

    def __init__(self) -> None:
        self.wrong: list[str] = []
        self.commands: set[tuple[str, ...]] = set()

    def on(self) -> None:
        newest()  # Read now, so that it can't go wrong in the middle of the code under test.
        put = runner.set_backend

        def set_backend(backend: Optional[runner.Backend]) -> None:
            put(backend and self._hearing(backend))

        runner.set_backend = set_backend

    def _hearing(self, backend: runner.Backend) -> runner.Backend:
        def hear(args, stdin, timeout, env):
            if args[0] in ("gcloud", "bq") and _ours():
                self.commands.add(tuple(args))
                known = newest()
                if known and (wrong := known.problem(args)):
                    self.wrong.append(wrong)
            return backend(args, stdin, timeout, env)
        return hear

    def save(self) -> None:
        if folder := os.environ.get(OUT):
            Path(folder, f"{os.getpid()}.json").write_text(json.dumps(sorted(self.commands)), encoding="utf-8")


def short(args: Iterable[str], known: Installed) -> tuple[str, ...]:
    """The command without its values, so that each one is listed once."""
    args = list(args)
    if args[0] == "bq":
        at = next(i for i, word in enumerate(args) if i and not word.startswith("-"))
        return ("bq", args[at], *sorted(set(flags(args[at:]))))
    return ("gcloud", *known.path(args)[0], *sorted(set(flags(args))))


def _ask(root: Path, args: list[str]) -> str:
    """The help text of one command of this Cloud SDK. No login is used."""
    exe = next(e for e in runner._installs(args[0]) if Path(e).resolve().parent.parent == root)
    with tempfile.TemporaryDirectory() as empty:
        env = {**os.environ, "CLOUDSDK_CONFIG": empty, "CLOUDSDK_CORE_DISABLE_PROMPTS": "1", "PYTHONUTF8": "1"}
        done = runner._run_exe(exe, args, None, 300, env)
    return f"{done.stdout}\n{done.stderr}"  # `bq help x` ends with an error code, also when it worked.


def bq_flags(text: str) -> set[str]:
    found = set()
    for letter, no, name in _BQ_FLAG.findall(text):
        found |= {f"--{name}", *([f"-{letter}"] if letter else []), *([f"--no{name}"] if no else [])}
    return found


def check_with_help(root: Path, used: Iterable[tuple[str, ...]], gcloud_too: bool) -> list[str]:
    """Asks the tools themselves. bq has no list of its flags, so for bq this is the only way."""
    wanted: dict[tuple[str, ...], set[str]] = {}
    for command in used:
        words = tuple(w for w in command if not w.startswith("-"))
        if words[0] == "bq" or gcloud_too:
            wanted.setdefault(words, set()).update(w for w in command if w.startswith("-"))

    def ask(item: tuple[tuple[str, ...], set[str]]) -> str:
        words, need = item
        command, sign = (["bq", "help", words[1]], f"Flags for {words[1]}") if words[0] == "bq" else ([*words, "--help"], "SYNOPSIS")
        text = next((t for t in (_ask(root, command) for _ in range(3)) if sign in t), "")  # Many at once can get in each other's way.
        if not text:
            return f"`{' '.join(words)}` shows no help"
        have = bq_flags(text) if words[0] == "bq" else set(re.findall(r"--[a-z][\w-]*", text))
        have |= {f"--no-{name[2:]}" for name in have}
        missing = sorted(need - have - {"--project", "--quiet", "--format"})
        return f"the help of `{' '.join(words)}` has no {', '.join(missing)}" if missing else ""

    with ThreadPoolExecutor(6) as pool:
        return [said for said in pool.map(ask, sorted(wanted.items())) if said]


def written_flags() -> set[str]:
    """Every --flag in our own code, to find one that no test ever runs."""
    found = set()
    for folder in ("orchestrator_core", "cloud_orchestrator", "scripts"):
        for file in (ROOT / folder).rglob("*.py"):
            text = file.read_text(encoding="utf-8")
            if not file.name.startswith("test_") and "tests" not in file.parts and file != Path(__file__).resolve() and re.search(r"run_gcloud|run_bq|_gcloud\(", text):
                found |= set(re.findall(r"""["'](--[a-z][\w-]*)(?=[="'])""", text))
    return found


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--help-too", action="store_true", help="ask gcloud itself for each command")
    asked = options.parse_args()
    installs = []
    for exe in runner._installs("gcloud"):
        try:
            installs.append(Installed(Path(exe).resolve().parent.parent))
        except (OSError, ValueError) as error:
            print(f"{exe}: its command list can't be read ({type(error).__name__})")
    if not installs:
        print("There is no gcloud on this computer, so nothing was checked.")
        return 0
    with tempfile.TemporaryDirectory() as folder:
        tests = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4", "-p", "no:cacheprovider"], cwd=ROOT, env={**os.environ, OUT: folder}, check=False)
        seen = {tuple(command) for file in Path(folder).glob("*.json") for command in json.loads(file.read_text(encoding="utf-8"))}
    best = installs[0]
    used = sorted({short(command, best) for command in seen if not best.problem(list(command)).startswith("there is no")})
    print(f"\n{len(used)} different commands:")
    for command in used:
        print(f"  {' '.join(command)}")
    bad = tests.returncode
    for known in installs:
        wrong = sorted({said for command in seen if (said := known.problem(list(command)))})
        if known is best:
            wrong += check_with_help(known.root, used, asked.help_too)
            bad = bad or bool(wrong)
        print(f"\ngcloud {known.version}{' (the one that is used)' if known is best else ''}: {len(wrong)} problem(s)")
        for line in wrong:
            print(f"  {line}")
    if never := sorted(written_flags() - {word for command in used for word in command} - {w for c in seen for w in flags(c)}):
        print(f"\nIn our code, and never run by a test, so not checked: {', '.join(never)}")
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
