"""The saved list when several programs use it at once, or when it can't be read or written."""

import os
import subprocess
import sys

import pytest

from orchestrator_core import ledger, terminal
from scripts import cleanup
from test_terminal import screen  # noqa: F401 - a fixture

WRITER = """
import sys
from pathlib import Path
from orchestrator_core import ledger
book = ledger.Ledger(Path(sys.argv[1]))
for i in range(int(sys.argv[3])):
    name = f"{sys.argv[2]}-{i}"
    book.add(ledger.Piece(name, "storage.create_bucket", name, "demo-project", "us-central1", {"bucket": name}, "free", 1.0, 2.0))
    if i % 2:
        book.drop([name])
    ledger.saved(Path(sys.argv[1]))
"""


def piece(name):
    return ledger.Piece(name, "storage.create_bucket", name, "demo-project", "us-central1", {"bucket": name}, "free", 1.0, 2.0)


def test_four_programs_at_once_lose_nothing(tmp_path):
    path = tmp_path / "new" / "pieces.json"
    env = {**os.environ, "PYTHONPATH": str(ledger.REPO_ROOT), "PYTHONUTF8": "1"}
    running = [subprocess.Popen([sys.executable, "-c", WRITER, str(path), f"p{n}", "40"], env=env, stderr=subprocess.PIPE, text=True) for n in range(4)]
    said = [p.communicate(timeout=120)[1] for p in running]
    assert [p.returncode for p in running] == [0] * 4 and said == [""] * 4
    assert {p.id for p in ledger.saved(path).pieces} == {f"p{n}-{i}" for n in range(4) for i in range(0, 40, 2)}
    assert not [f for f in path.parent.iterdir() if f.suffix == ".tmp" or "broken" in f.name]


def test_a_program_that_dies_does_not_keep_the_list_locked(tmp_path):
    path = tmp_path / "pieces.json"
    code = f"import os\nfrom pathlib import Path\nfrom orchestrator_core import ledger\nwith ledger._locked(Path(r'{path}')):\n    os._exit(1)\n"
    subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": str(ledger.REPO_ROOT)}, timeout=60)
    ledger.Ledger(path).add(piece("demo-a"))
    assert len(ledger.saved(path).pieces) == 1


def test_what_could_not_be_saved_is_saved_with_the_next_change(tmp_path, monkeypatch):
    path, book = tmp_path / "pieces.json", None
    book = ledger.Ledger(path)
    real = ledger._write

    def full(*_a):
        raise OSError("the disk is full")

    monkeypatch.setattr(ledger, "_write", full)
    book.add(piece("demo-a"))
    book.add(piece("demo-b"))
    book.drop(["demo-b"])
    monkeypatch.setattr(ledger, "_write", real)
    book.add(piece("demo-c"))
    assert [p.id for p in ledger.saved(path).pieces] == ["demo-a", "demo-c"]


@pytest.fixture
def damaged():
    path = ledger.default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")
    ledger.Ledger(path).add(piece("demo-new"))
    yield path
    for left in path.parent.glob("pieces*"):
        left.unlink()


def test_a_list_that_was_set_aside_is_still_mentioned(damaged, capsys, monkeypatch, screen):  # noqa: F811
    monkeypatch.setattr(terminal, "own_language", lambda: "en")
    [aside] = ledger.set_aside(damaged)
    assert cleanup.run_cleanup(["--list-only"], prompt=lambda _m: "") == 1
    out = capsys.readouterr().out
    assert aside.name in out and "couldn't read" in out
    terminal.on_exit()
    assert aside.name in screen.getvalue()
    ledger.saved().drop([p.id for p in ledger.saved().pieces])
    assert cleanup.run_cleanup([], prompt=lambda _m: "yes") == 1
    assert aside.name in capsys.readouterr().out
