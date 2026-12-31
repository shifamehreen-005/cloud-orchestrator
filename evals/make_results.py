"""Write web/assets/results.json, the Tests page, from saved test runs.

    python -m pytest -q -n 4 --junitxml=junit.xml
    node --test web/tests/ > node.txt
    python evals/make_results.py --junit junit.xml --node node.txt --live FOLDER

FOLDER holds round1.json and round2.json, the saved chats with real Gemini.
Every number on the page is counted here. Never type one in.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

OUT = Path(__file__).resolve().parents[1] / "web" / "assets" / "results.json"

# The first match wins.
_PARTS = (
    ("Cloud services", r"^tests\.services\."),
    ("Your yes", r"test_consent$|test_safety_gates$|test_plan_costs$"),
    ("Planner", r"planner_agent"),
    ("Guard", r"guard_agent"),
    ("Worker", r"worker_hub_agent"),
    ("Whole journey", r"end_to_end"),
    ("Website", r"test_web_ui$|test_website$"),
    ("Chat replies", r"orchestrator\.tests"),
)


def count_junit(path: Path) -> tuple[dict[str, dict[str, int]], int, str]:
    """Tests per part, how many cloud services have tests, and the day of the run."""
    root = ET.parse(path).getroot()
    parts: dict[str, dict[str, int]] = {}
    services = set()
    for case in root.iter("testcase"):
        where = case.get("classname", "")
        part = next((name for name, pattern in _PARTS if re.search(pattern, where)), "Everything else")
        bad = case.find("failure") is not None or case.find("error") is not None
        result = "failed" if bad else "skipped" if case.find("skipped") is not None else "passed"
        parts.setdefault(part, {"passed": 0, "failed": 0, "skipped": 0})[result] += 1
        if part == "Cloud services":
            services.add(where.split(".")[2])
    day = datetime.date.fromisoformat(root.find("testsuite").get("timestamp", "")[:10])
    return parts, len(services), f"{day.day} {day:%B %Y}"


def count_node(text: str) -> dict[str, int]:
    """The totals node prints at the end."""

    def total(word: str) -> int:
        return int(re.search(rf"^(?:ℹ|#) {word} (\d+)\s*$", text, re.M).group(1))

    return {"passed": total("pass"), "failed": total("fail") + total("cancelled"), "skipped": total("skipped") + total("todo")}


def count_live(path: Path) -> dict[str, int]:
    chats = json.loads(path.read_text(encoding="utf-8"))
    turns = [turn for chat in chats.values() for turn in chat]
    replies = [str(turn.get("reply") or "") for turn in turns]
    return {
        "chats": len(chats),
        "messages": len(turns),
        "errors": sum("error" in turn for turn in turns),
        "lost": sum("could not find any registered actions" in reply for reply in replies),
        "unchecked": sum("Checking –" in reply for reply in replies),
        "built": sum(e.get("kind") == "step_end" for turn in turns for e in turn.get("progress") or []),
    }


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _said(count: dict[str, int]) -> str:
    total = sum(count.values())
    if count["passed"] == total:
        return f"All {total} passed." if total > 1 else "It passed."
    bits = [f"{count['passed']} of {total} passed"]
    bits += [f"{count[word]} {word}" for word in ("failed", "skipped") if count[word]]
    return ", ".join(bits) + "."


def _live_words(first: dict[str, int], second: dict[str, int]) -> str:
    def round_words(name: str, r: dict[str, int]) -> str:
        words = f"{name} round: {_n(r['chats'], 'chat')}, {_n(r['messages'], 'message')}."
        if r["lost"]:
            words += f" {_n(r['lost'], 'message')} got a confusing reply about \"registered actions\"."
        if r["unchecked"]:
            words += f" {_n(r['unchecked'], 'plan')} couldn't be checked because Google was busy, and the reply hid that."
        if r["errors"]:
            words += f" {_n(r['errors'], 'message')} got no reply."
        return words + (" Nothing was built." if not r["built"] else f" {_n(r['built'], 'piece')} ran.")

    return f"{round_words('First', first)} {round_words('Second', second)}"


def build(parts: dict[str, dict[str, int]], services: int, day: str, node: dict[str, int], live: list[dict[str, int]]) -> dict[str, Any]:
    first, second = live
    nothing = {"passed": 0, "failed": 0, "skipped": 0}
    count = {name: parts.get(name, nothing) for name, _ in _PARTS}
    count["Website"] = {key: count["Website"][key] + node[key] for key in nothing}
    whole = {key: sum(part[key] for part in parts.values()) + node[key] for key in nothing}

    def tested(name: str, how: str, gap: str, extra: str = "") -> dict[str, str]:
        total = sum(count[name].values())
        return {"name": name, "tag": _n(total, "test"), "how": how, "what": f"{_said(count[name])} {extra}".strip(), "gap": gap}

    return {
        "summary": f"Automated tests on {day}: {_said(whole)[0].lower()}{_said(whole)[1:]} "
        "They use a fake Gemini and a fake Google Cloud, so they cost nothing to run.",
        "parts": [
            {
                "name": "Real chats",
                "tag": _n(first["chats"] + second["chats"], "chat"),
                "how": "We sent beginner messages to the real website with real Gemini, in two rounds. Building was switched off, and we never said yes.",
                "what": _live_words(first, second),
                "gap": "How it does after the latest fixes. We'll run another round.",
            },
            tested(
                "Your yes",
                "We tried to make it build without a clear yes: first messages, half answers, double clicks and hidden costs.",
                "That a real person always understands what they agree to.",
                "Before these tests, a reviewer found that some first messages built without a yes. That is fixed.",
            ),
            tested("Planner", "We gave it scripted AI answers, good and bad, and checked the plan that came out.", "How often real Gemini picks the right pieces."),
            tested("Guard", "We tried unsafe names, wrong projects, missing billing and spent budgets.", "That it catches every bad plan."),
            tested("Worker", "We ran plans against a fake Google Cloud, including steps that fail halfway.", "A full build in a real account with this version."),
            tested("Chat replies", "We checked that replies are short, plain and never claim something was built when it wasn't.", "Every way a person might ask."),
            tested("Cloud services", f"We checked the exact commands for {_n(services, 'service')}.", "That each service builds for real."),
            tested("Website", "We checked the server, the pages, the cost labels and that pieces show up one at a time.", "Every button in every browser."),
            tested("Whole journey", "We ran one request from the first message to the finished build, using fakes.", "The same journey in a real Google Cloud, with clean-up."),
            {
                "name": "Real builds",
                "tag": "Not run yet",
                "how": "We'll build small pieces in a real test project, check they exist, then delete them.",
                "what": "Not run yet.",
                "gap": "Everything here.",
            },
            {
                "name": "Your keys",
                "tag": "Not run yet",
                "how": "We'll use a real key, then search the page, logs and errors for it.",
                "what": "Not run yet.",
                "gap": "Everything here. It must pass before the site opens.",
            },
        ],
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Write the Tests page's results from saved test runs.")
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--node", type=Path, required=True)
    parser.add_argument("--live", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    parts, services, day = count_junit(args.junit)
    live = [count_live(args.live / f"round{n}.json") for n in (1, 2)]
    data = build(parts, services, day, count_node(args.node.read_text(encoding="utf-8")), live)
    args.out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(data["summary"])


if __name__ == "__main__":
    main()
