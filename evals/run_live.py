#!/usr/bin/env python3
"""Live eval harness. --dry validates scenarios and touches no cloud."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.cleanup import cleanup_prefix
from evals.driver import AdkChatDriver, ChatDriver, ScriptedDriver
from evals.resources import check_expected, checks_for_absent, list_prefixed
from evals.schema import Scenario, load_scenarios, render_scenario
from evals.scoring import ScenarioScore, TurnRecord, redact_report, score_scenario, skip_score
from orchestrator_core.validate import ValidationError, check

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run Cloud Orchestrator live evals.")
    parser.add_argument("--project", help="Google Cloud project id")
    parser.add_argument("--prefix", help="Resource name prefix, for example eval-20261224")
    parser.add_argument("--runs", type=int, default=3, help="Repeat each selected scenario this many times")
    parser.add_argument("--dry", action="store_true", help="Load and validate scenarios only")
    parser.add_argument("--include-paid", action="store_true", help="Also run PAID scenarios")
    parser.add_argument("--scenarios", default=str(Path(__file__).resolve().parent / "scenarios.yaml"))
    parser.add_argument("--results-dir", default=str(RESULTS_DIR))
    parser.add_argument("--region", default="", help="Override the region in scenarios.yaml")
    return parser


def select_scenarios(scenarios: list[Scenario], include_paid: bool) -> tuple[list[Scenario], list[ScenarioScore]]:
    selected: list[Scenario] = []
    skipped: list[ScenarioScore] = []
    for scenario in scenarios:
        if scenario.expensive:
            skipped.append(skip_score(scenario, "expensive tier skipped; PLAN.md cost policy says not tonight"))
            continue
        if scenario.paid and not include_paid:
            skipped.append(skip_score(scenario, "PAID scenario skipped; pass --include-paid to run it"))
            continue
        selected.append(scenario)
    return selected, skipped


def dry_run(scenarios_path: str) -> dict[str, Any]:
    loaded = load_scenarios(scenarios_path)
    return {
        "mode": "dry",
        "scenario_count": len(loaded.scenarios),
        "groups": {
            "dorm": sum(1 for s in loaded.scenarios if s.group == "dorm"),
            "report": sum(1 for s in loaded.scenarios if s.group == "report"),
            "multi_turn": sum(1 for s in loaded.scenarios if s.group == "multi_turn"),
        },
        "ids": [s.id for s in loaded.scenarios],
        "touched_cloud": False,
        "wrote_results": False,
    }


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _write_results(results_dir: Path, stamp: str, payload: dict[str, Any], markdown: str) -> tuple[Path, Path]:
    results_dir.mkdir(parents=True, exist_ok=True)
    json_path = results_dir / f"{stamp}.json"
    md_path = results_dir / f"{stamp}.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")
    return md_path, json_path


def _markdown(payload: dict[str, Any]) -> str:
    lines = [
        f"# Live eval {payload['timestamp']}",
        "",
        f"- project: `{payload['project']}`",
        f"- prefix: `{payload['prefix']}`",
        f"- runs: {payload['runs']}",
        f"- include_paid: {payload['include_paid']}",
        "",
        "## Scores",
        "",
    ]
    for item in payload["scores"]:
        status = "SKIP" if item.get("skipped") else ("PASS" if item.get("passed") else "FAIL")
        lines.append(f"- `{item['scenario_id']}` run {item.get('run', 1)}: **{status}**")
        for reason in item.get("reasons") or []:
            lines.append(f"  - {reason}")
        if item.get("skip_reason"):
            lines.append(f"  - {item['skip_reason']}")
    lines += ["", "## Actions that passed live", ""]
    actions = payload.get("actions_passed_live") or []
    if actions:
        for action in actions:
            lines.append(f"- `{action}`")
    else:
        lines.append("- none")
    lines += ["", "## Leftover resources", ""]
    leftovers = payload.get("leftovers") or []
    if leftovers:
        lines.append("WARNING: resources still running or present after cleanup:")
        for item in leftovers:
            lines.append(f"- {item['kind']} `{item['name']}`")
    else:
        lines.append("- none found with this prefix")
    lines.append("")
    return "\n".join(lines)


def run_live(
    *,
    project: str,
    prefix: str,
    runs: int,
    include_paid: bool,
    scenarios_path: str,
    results_dir: str,
    region: str = "",
    driver: ChatDriver | None = None,
    write: bool = True,
) -> dict[str, Any]:
    check("project", project)
    check("resource", prefix)
    if runs < 1:
        raise ValueError("--runs must be >= 1")

    loaded = load_scenarios(scenarios_path)
    use_region = region or loaded.region
    check("location", use_region)
    values = {
        "project": project,
        "prefix": prefix,
        "region": use_region,
        "password": loaded.password,
    }
    selected, skipped = select_scenarios(loaded.scenarios, include_paid)
    chat = driver or AdkChatDriver()
    scores: list[dict[str, Any]] = []
    actions_passed: set[str] = set()
    leftovers: list[dict[str, str]] = []
    cleanup_report: dict[str, Any] = {}

    try:
        for scenario in selected:
            rendered = render_scenario(scenario, values)
            for run_no in range(1, runs + 1):
                chat.start_scenario(f"{rendered.id}-r{run_no}")
                turns: list[TurnRecord] = []
                for user in rendered.turns:
                    reply = chat.send(user)
                    turns.append(TurnRecord(user=user, reply=reply))
                inventory = list_prefixed(project, prefix)
                checks = check_expected(rendered.expect.resources, project, use_region, prefix)
                checks.extend(checks_for_absent(rendered.expect.absent_kinds, prefix, inventory))
                leftover_names = [item["name"] for item in inventory]
                scored = score_scenario(rendered, turns, checks, leftover_names)
                row = scored.to_dict()
                row["run"] = run_no
                row["replies"] = [t.reply for t in turns]
                scores.append(row)
                if scored.passed and not scored.skipped:
                    actions_passed.update(scored.actions_passed)
        for item in skipped:
            row = item.to_dict()
            row["run"] = 0
            scores.append(row)
    finally:
        cleanup_report = cleanup_prefix(project, prefix, use_region)
        leftovers = cleanup_report.get("remaining") or list_prefixed(project, prefix)

    stamp = _timestamp()
    payload = {
        "timestamp": stamp,
        "project": project,
        "prefix": prefix,
        "region": use_region,
        "runs": runs,
        "include_paid": include_paid,
        "scores": scores,
        "actions_passed_live": sorted(actions_passed),
        "cleanup": cleanup_report,
        "leftovers": leftovers,
        "warning": (
            "Resources still present after cleanup: "
            + ", ".join(f"{i['kind']}:{i['name']}" for i in leftovers)
            if leftovers
            else ""
        ),
    }
    payload = redact_report(payload, (loaded.password, "DummyPass-123"))
    markdown = _markdown(payload)
    if loaded.password:
        markdown = markdown.replace(loaded.password, "***")
    paths = {}
    if write:
        md_path, json_path = _write_results(Path(results_dir), stamp, payload, markdown)
        paths = {"markdown": str(md_path), "json": str(json_path)}
    payload["result_paths"] = paths
    return payload


def main(argv: list[str] | None = None, driver_factory: Callable[[], ChatDriver] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.dry:
        summary = dry_run(args.scenarios)
        print(json.dumps(summary, indent=2))
        return 0
    if not args.project or not args.prefix:
        print("live mode requires --project and --prefix", file=sys.stderr)
        return 2
    driver = driver_factory() if driver_factory else None
    try:
        payload = run_live(
            project=args.project,
            prefix=args.prefix,
            runs=args.runs,
            include_paid=args.include_paid,
            scenarios_path=args.scenarios,
            results_dir=args.results_dir,
            region=args.region,
            driver=driver,
        )
    except (ValidationError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps({"result_paths": payload.get("result_paths"), "warning": payload.get("warning")}, indent=2))
    failed = [s for s in payload["scores"] if not s.get("passed") and not s.get("skipped")]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
