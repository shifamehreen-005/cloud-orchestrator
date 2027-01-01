"""Write web/assets/results.json, the Tests page, from saved test runs.

    python -m pytest -q -n 4 --junitxml=junit.xml
    node --test web/tests/ > node.txt
    python -m pytest -q e2e --junitxml=browser.xml
    python evals/make_results.py --junit junit.xml --node node.txt --browser browser.xml --live FOLDER

FOLDER holds the saved chats with real Gemini (round1.json, round2.json, ...: the last two are shown)
and real-build-1.json, what was built in a real project.
Every number on the page is counted here. Never type one in. A test file that no part
names stops the script, so add it to _PARTS.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import statistics
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

OUT = Path(__file__).resolve().parents[1] / "web" / "assets" / "results.json"

# The first match wins.
_PARTS = (
    ("Cloud services", r"^tests\.services\."),
    ("Real browser", r"^e2e\."),
    ("Your yes", r"test_consent$|test_safety_gates$|test_plan_costs$|test_page_yes$|test_built_access$"),
    ("Secrets", r"test_secrecy$|test_secrets_stay_out$|test_secret_nets$|password"),
    ("Your keys", r"^tests\.test_(?:gemini_key|google_code|visitors|one_connection)$"),
    ("Clean-up", r"^tests\.test_(?:clean|ledger|partly_made)"),
    ("Planner", r"planner_agent"),
    ("Guard", r"guard_agent|^tests\.test_(?:fast_checks|google_http|naming)$"),
    ("Worker", r"worker_hub_agent|^tests\.test_(?:check_commands|every_create|google_errors|handlers_read_errors)$"),
    ("Whole journey", r"end_to_end"),
    ("Website", r"test_web_ui$|test_website$|test_web_guard$|test_plan_graph$|test_plain_errors$"),
    ("Chat replies", r"orchestrator\.tests"),
    ("Upkeep", r"^evals\.|^scripts\.|test_(?:devlog|dag|repo_hygiene|adk_defaults|isolation|beginner|safe_image|short_lines|start|terminal|which_gcloud)$"),
)


def count_junit(path: Path) -> tuple[dict[str, dict[str, int]], int, str]:
    """Tests per part, how many cloud services have tests, and the day of the run."""
    root = ET.parse(path).getroot()
    parts: dict[str, dict[str, int]] = {}
    services = set()
    for case in root.iter("testcase"):
        where = case.get("classname", "")
        part = next((name for name, pattern in _PARTS if re.search(pattern, where)), "")
        if not part:
            raise SystemExit(f"{where} belongs to no part of the Tests page. Add it to _PARTS.")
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
        "middle": round(statistics.median(turn.get("secs") or 0 for turn in turns), 1),
        "built": sum(e.get("kind") == "step_end" for turn in turns for e in turn.get("progress") or []),
    }


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _said(count: dict[str, int]) -> str:
    total = sum(count.values())
    if not total:
        return "Not run yet."
    if count["passed"] == total:
        return f"All {total} passed." if total > 1 else "It passed."
    bits = [f"{count['passed']} of {total} passed"]
    bits += [f"{count[word]} {word}" for word in ("failed", "skipped") if count[word]]
    return ", ".join(bits) + "."


def _live_words(first: dict[str, int], second: dict[str, int]) -> str:
    def round_words(name: str, r: dict[str, int]) -> str:
        words = f"{name} round: {_n(r['chats'], 'chat')}, {_n(r['messages'], 'message')}."
        if r["middle"]:
            words += f" Half of the replies came within {r['middle']} seconds."
        if r["lost"]:
            words += f" {_n(r['lost'], 'message')} got a confusing reply about \"registered actions\"."
        if r["unchecked"]:
            words += f" {_n(r['unchecked'], 'plan')} couldn't be checked because Google was busy, and the reply hid that."
        if r["errors"]:
            words += f" {_n(r['errors'], 'message')} got no reply."
        return words + (" Nothing was built." if not r["built"] else f" {_n(r['built'], 'piece')} ran.")

    return f"{round_words('Earlier', first)} {round_words('Latest', second)}"


def _built(path: Path) -> dict[str, str]:
    """What really was built, from its saved file."""
    run = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    how = "We build small pieces in a real test project, check with Google that they exist, then remove them."
    if not run:
        return {"name": "Real builds", "tag": "Not run yet", "how": how, "what": "Not run yet.", "gap": "Everything here."}
    again = run["remove_everything"]
    return {
        "name": "Real builds",
        "tag": _n(run["built_ok"] + again["built"], "piece"),
        "how": how,
        "what": f"{run['built_ok']} of {len(run['built'])} pieces were built in {round(run['build_seconds'])} seconds: {', '.join(run['built'])}. "
        f"{run['deleted_by_chat']} were deleted by asking in the chat. "
        f"{again['built']} more was built, then removed with Remove everything. Left over: {run['left_over']}.",
        "gap": f"It was one run. Not tried: {', '.join(x for x in run['not_covered'] if x != 'more than one run')}.",
    }


def build(parts: dict[str, dict[str, int]], services: int, day: str, node: dict[str, int], live: list[dict[str, int]], real: dict[str, str]) -> dict[str, Any]:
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
                "how": "We sent beginner messages to the real website with real Gemini, more than once. Building was switched off, and we never said yes.",
                "what": _live_words(first, second),
                "gap": "How often Gemini gets it right for everybody's words.",
            },
            tested(
                "Your yes",
                "We tried to make it build without a clear yes: first messages, half answers, double clicks and hidden costs.",
                "That a real person always understands what they agree to.",
                "Before these tests, a reviewer found that some first messages built without a yes. That is fixed.",
            ),
            tested("Planner", "We gave it scripted AI answers, good and bad, and checked the plan that came out.", "How often real Gemini picks the right pieces."),
            tested("Guard", "We tried unsafe names, wrong projects, missing billing and spent budgets.", "That it catches every bad plan."),
            tested("Worker", "We ran plans against a fake Google Cloud, including steps that fail halfway.", "Paid and big pieces in a real account."),
            tested("Chat replies", "We checked that replies are short, plain and never claim something was built when it wasn't.", "Every way a person might ask."),
            tested("Cloud services", f"We checked the exact commands for {_n(services, 'service')}.", "That each service builds for real."),
            tested("Website", "We checked the server, the pages, the cost labels and that pieces show up one at a time.", "Every button in every browser."),
            tested("Real browser", "We clicked through the site in Chrome: a sample, a build, a double click, a restarted server and erased keys.", "Other browsers, phones and screen readers."),
            tested("Secrets", "We typed made-up passwords and keys in many ways, then looked for them in the plan, the chat, the logs and what the AI is sent.", "A password that looks like an ordinary word, with nothing to say it is one."),
            tested("Whole journey", "We ran one request from the first message to the finished build, using fakes.", "Every journey in a real Google Cloud."),
            tested("Upkeep", "We checked the diagram, the logs, the scripts, the documents and that tests don't disturb each other.", "Nothing here says that a build works."),
            tested("Your keys", "We used made-up keys with several visitors at once, then looked for them in logs, errors and other chats.", "A visitor's real key and code on the live site."),
            tested("Clean-up", "We removed pieces, including ones somebody else had made again under the same name.", "Every kind of piece in a real account."),
            real,
        ],
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Write the Tests page's results from saved test runs.")
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--node", type=Path, required=True)
    parser.add_argument("--browser", type=Path, required=True)
    parser.add_argument("--live", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    parts, services, day = count_junit(args.junit)
    parts.update(count_junit(args.browser)[0])
    rounds = sorted(args.live.glob("round[0-9]*.json"), key=lambda path: int(re.search(r"\d+", path.stem)[0]))
    live = [count_live(path) for path in rounds[-2:]]
    data = build(parts, services, day, count_node(args.node.read_text(encoding="utf-8")), live, _built(args.live / "real-build-1.json"))
    args.out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(data["summary"])


if __name__ == "__main__":
    main()
