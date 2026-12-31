"""The saved list when several programs use it at once, or when it can't be read or written."""

import json
import os
import subprocess
import sys
from dataclasses import asdict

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


# --- unusual names, and entries that can't be read ---

ODD_NAMES = ["Screenshot 2026-01-01 at 3.45.12\u202fPM.png", "a\u00a0b.png", "a\tb.png", "a\u200bb.png", "-dash.png", "\u202egnp.png", "caf\u00e9 \U0001f600.png"]


def upload(file):
    return ledger.Piece(f"up-{file}", "storage.upload_blob", f"gs://demo-photos/{file}", "demo-project", "us-central1",
                        {"bucket": "demo-photos", "file": file}, "free", 1.0, 2.0, proof={"mark": "ab12"})


@pytest.mark.parametrize("file", ODD_NAMES)
def test_an_unusual_file_name_never_makes_the_list_unreadable(tmp_path, file):
    path = tmp_path / "pieces.json"
    ledger.Ledger(path).add(piece("demo-a"))
    ledger.Ledger(path).add(upload(file))
    ledger.Ledger(path).add(piece("demo-b"))
    assert [p.id for p in ledger.saved(path).pieces] == ["demo-a", f"up-{file}", "demo-b"]
    assert ledger.saved(path).pieces[1] == upload(file) and ledger.set_aside(path) == []


BAD = {
    "an option": {"where": {"bucket": "--impersonate-service-account=x"}}, "a new line": {"where": {"bucket": "a\nb"}},
    "a project that is an option": {"project": "-x"}, "no name": {"name": None}, "not a place": {"where": ["x"]}, "a number": {"started": "soon"},
}


@pytest.mark.parametrize("change", [*BAD.values(), "junk", None], ids=[*BAD, "a word", "nothing"])
@pytest.mark.parametrize("first", ["read", "write"])
def test_one_bad_entry_never_hides_the_others_and_is_kept(tmp_path, change, first):
    path = tmp_path / "pieces.json"
    good = [asdict(piece("demo-a")), asdict(piece("demo-b"))]
    bad = {**asdict(piece("demo-bad")), **change} if isinstance(change, dict) else change
    path.write_text(json.dumps([good[0], bad, good[1]]), encoding="utf-8")
    if first == "write":
        ledger.Ledger(path).add(piece("demo-c"))
    assert [p.id for p in ledger.saved(path).pieces] == ["demo-a", "demo-b", *(["demo-c"] if first == "write" else [])]
    [aside] = ledger.set_aside(path)
    assert json.loads(aside.read_text(encoding="utf-8")) == [bad]
    ledger.saved(path)
    assert ledger.set_aside(path) == [aside]  # Not once more on every look.


def test_a_bad_entry_that_cannot_be_moved_still_does_not_hide_the_others(tmp_path, monkeypatch):
    path = tmp_path / "pieces.json"
    path.write_text(json.dumps([asdict(piece("demo-a")), "junk"]), encoding="utf-8")

    def full(*_a):
        raise OSError("the disk is full")

    monkeypatch.setattr(ledger, "_write", full)
    assert [p.id for p in ledger.saved(path).pieces] == ["demo-a"]
    assert "junk" in path.read_text(encoding="utf-8")


def test_a_name_cannot_play_tricks_on_the_terminal(capsys, monkeypatch):
    monkeypatch.setattr(terminal, "own_language", lambda: "en")
    ledger.saved().add(upload("a\x1b[2Jb\u202fc\u202ed.png"))
    cleanup.run_cleanup(["--list-only"], prompt=lambda _m: "")
    out = capsys.readouterr().out
    assert "a?[2Jb c?d.png" in out and "\x1b[2J" not in out and "\u202e" not in out
