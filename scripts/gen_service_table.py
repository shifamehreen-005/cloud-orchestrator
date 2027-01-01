#!/usr/bin/env python3
"""Print the services table from the action registry.

The table is the same source of truth the planner and worker use. --write
needs a --readme file that holds the service-table markers. Run from the repo root:

    python scripts/gen_service_table.py
    python scripts/gen_service_table.py --write
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from orchestrator_core.registry import Action, discover

START = "<!-- service-table:start -->"
END = "<!-- service-table:end -->"

EMPTY_NOTE = (
    "_No service plugins are registered in this checkout yet. "
    "After service PRs merge, run `python scripts/gen_service_table.py --write` "
    "to fill this table from the registry._"
)


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _docs_cell(action: Action) -> str:
    if not action.docs:
        return ""
    return " ".join(f"[docs]({url})" for url in action.docs)


def render_table(actions: dict[str, Action] | None = None) -> str:
    if actions is None:
        actions = discover()
    if not actions:
        return EMPTY_NOTE
    lines = [
        "| Action | Summary | Cost | Maturity | Needs approval | Docs |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name in sorted(actions):
        action = actions[name]
        lines.append(
            "| `{name}` | {summary} | {cost} | {maturity} | {approval} | {docs} |".format(
                name=action.name,
                summary=action.summary.replace("|", "\\|"),
                cost=action.cost.value,
                maturity=action.maturity.value,
                approval=_yes_no(action.needs_approval),
                docs=_docs_cell(action),
            )
        )
    return "\n".join(lines)


def replace_table(readme: str, table: str) -> str:
    if START not in readme or END not in readme:
        raise ValueError("README.md is missing service-table markers")
    before, rest = readme.split(START, 1)
    _, after = rest.split(END, 1)
    return f"{before}{START}\n{table}\n{END}{after}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write",
        action="store_true",
        help="Replace the service table in README.md",
    )
    parser.add_argument(
        "--readme",
        default=str(REPO_ROOT / "README.md"),
        help="README path used with --write",
    )
    args = parser.parse_args(argv)
    table = render_table()
    if args.write:
        path = Path(args.readme)
        path.write_text(replace_table(path.read_text(), table), encoding="utf-8")
    else:
        sys.stdout.write(table + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
