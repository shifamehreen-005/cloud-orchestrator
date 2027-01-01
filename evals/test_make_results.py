"""The Tests page may only show numbers that were counted from saved runs."""

from __future__ import annotations

import json
import re

import pytest

from evals import make_results


def case(where: str, inside: str = "") -> str:
    return f'<testcase classname="{where}" name="t">{inside}</testcase>'


@pytest.fixture()
def saved(tmp_path):
    cases = (
        [case("tests.services.test_gke")] * 33
        + [case("tests.services.test_iam")] * 34
        + [case("cloud_orchestrator.agents.orchestrator.tests.test_consent")] * 41
        + [case("cloud_orchestrator.agents.guard_agent.test_guard")] * 50
        + [case("cloud_orchestrator.agents.guard_agent.test_guard", "<failure/>")]
        + [case("tests.test_web_ui")] * 3
        + [case("tests.test_dag")] * 7
        + [case("tests.test_end_to_end_offline")]
    )
    (tmp_path / "junit.xml").write_text(
        f'<testsuites><testsuite timestamp="2031-05-09T10:00:00">{"".join(cases)}</testsuite></testsuites>'
    )
    (tmp_path / "browser.xml").write_text(
        f'<testsuites><testsuite timestamp="2031-05-09T10:00:00">{case("e2e.test_build_page") * 12}</testsuite></testsuites>'
    )
    (tmp_path / "node.txt").write_text("✔ x\nℹ tests 20\nℹ pass 20\nℹ fail 0\nℹ cancelled 0\nℹ skipped 0\nℹ todo 0\n", encoding="utf-8")
    lost = {"reply": "I could not find any registered actions for this.", "progress": []}
    fine = {"reply": "Hello", "progress": [{"kind": "phase"}]}
    busy = {"reply": "Progress: Planning ✓ → Checking – → Building –", "progress": []}
    (tmp_path / "round1.json").write_text(json.dumps({"a": [lost, fine], "b": [lost]}), encoding="utf-8")
    (tmp_path / "round2.json").write_text(json.dumps({"a": [fine], "b": [busy], "c": [fine], "d": [fine, fine]}), encoding="utf-8")
    return tmp_path


def run(folder) -> dict:
    out = folder / "results.json"
    make_results.main([
        "--junit", str(folder / "junit.xml"), "--node", str(folder / "node.txt"), "--browser", str(folder / "browser.xml"),
        "--live", str(folder), "--out", str(out),
    ])
    return json.loads(out.read_text(encoding="utf-8"))


def test_every_number_is_counted(saved):
    data = run(saved)
    parts = {p["name"]: p for p in data["parts"]}
    assert "on 9 May 2031: 201 of 202 passed, 1 failed." in data["summary"]
    assert parts["Cloud services"]["tag"] == "67 tests"
    assert "2 services" in parts["Cloud services"]["how"]
    assert parts["Website"]["tag"] == "23 tests"
    assert parts["Real browser"]["tag"] == "12 tests"
    assert parts["Upkeep"]["tag"] == "7 tests"
    assert parts["Guard"]["what"] == "50 of 51 passed, 1 failed."
    assert parts["Whole journey"]["tag"] == "1 test"
    assert parts["Real chats"]["tag"] == "6 chats"
    first, second = re.split(r"(?=Latest round)", parts["Real chats"]["what"])
    assert first.startswith("Earlier round: 2 chats, 3 messages. 2 messages got a confusing reply")
    assert second.startswith("Latest round: 4 chats, 5 messages. 1 plan couldn't be checked")
    # A number typed into the text would show up here.
    counted = {"9", "2031", "201", "202", "12", "7", "1", "67", "2", "23", "41", "50", "51", "6", "3", "4", "5", "0"}
    assert set(re.findall(r"\d+", json.dumps(data))) <= counted


def test_every_test_is_counted_in_a_named_part(saved):
    shown = [p["tag"] for p in run(saved)["parts"] if p["tag"].endswith(("test", "tests"))]
    assert sum(int(tag.split()[0]) for tag in shown) == 202
    (saved / "junit.xml").write_text((saved / "junit.xml").read_text().replace("tests.test_dag", "tests.test_brand_new"))
    with pytest.raises(SystemExit, match="test_brand_new"):
        run(saved)


def test_what_was_not_run_says_so(saved):
    parts = {p["name"]: p for p in run(saved)["parts"]}
    assert parts["Real builds"]["tag"] == "Not run yet" and parts["Your keys"]["what"] == "Not run yet."
    assert "a reviewer found that some first messages built without a yes. That is fixed." in parts["Your yes"]["what"]


def test_a_real_build_is_told_from_its_file_with_what_it_did_not_cover(saved):
    (saved / "real-build-1.json").write_text(json.dumps({
        "built": ["bucket", "topic"], "built_ok": 1, "build_seconds": 8.6, "deleted_by_chat": 1, "left_over": 0,
        "remove_everything": {"built": 1}, "not_covered": ["paid pieces", "more than one run"]}), encoding="utf-8")
    real = {p["name"]: p for p in run(saved)["parts"]}["Real builds"]
    assert real["tag"] == "2 pieces" and real["what"].startswith("1 of 2 pieces were built in 9 seconds: bucket, topic.")
    assert real["gap"] == "It was one run. Not tried: paid pieces."


def test_the_last_two_rounds_are_shown(saved):
    (saved / "round10.json").write_text(json.dumps({"z": [{"reply": "Hi", "secs": 2.5}]}), encoding="utf-8")
    what = {p["name"]: p for p in run(saved)["parts"]}["Real chats"]["what"]
    assert what.startswith("Earlier round: 4 chats") and "Latest round: 1 chat, 1 message. Half of the replies came within 2.5 seconds." in what
