#!/usr/bin/env python3
"""Remove what this tool made in your Google Cloud. It asks before it deletes.

Usage:
    python scripts/cleanup.py                  Only the pieces on the saved list of what this tool made.
    python scripts/cleanup.py --list-only      Show that list and stop.
    python scripts/cleanup.py --prefix demo    Everything whose name starts with a prefix, whoever made it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from cloud_orchestrator.load_env import load_repo_env
from orchestrator_core import clean_up, events, google_errors, ledger, runner, terminal, validate
from orchestrator_core.console import console_url
from orchestrator_core.services import monitoring
from orchestrator_core.validate import ValidationError

PREFIX_RE = re.compile(r"^[a-z][a-z0-9-]{1,28}[a-z0-9]$")
PROTECTED_NAMES = {
    "default",
    "(default)",
    "_default",
    "_required",
}

Prompt = Callable[[str], str]


@dataclass
class Resource:
    kind: str
    name: str
    delete_args: list[str]
    extra: dict[str, str] = field(default_factory=dict)
    listed_by: str = ""  # The listing it came from.


def _prompt(message: str) -> str:
    return input(message)


def check_prefix(prefix: str) -> str:
    if not PREFIX_RE.fullmatch(prefix or ""):
        raise ValidationError(
            "prefix must start with a letter, use lowercase letters, digits or hyphens, "
            "and be 3 to 30 characters"
        )
    if prefix in PROTECTED_NAMES or prefix.startswith("goog"):
        raise ValidationError(f"refusing unsafe prefix: {prefix!r}")
    return prefix


def matches_prefix(name: str, prefix: str) -> bool:
    if not name:
        return False
    lowered = name.lower()
    if lowered in PROTECTED_NAMES:
        return False
    return lowered == prefix or lowered.startswith(prefix + "-") or lowered.startswith(prefix + "_")


def last_segment(value: str) -> str:
    return value.rstrip("/").split("/")[-1]


def parse_json(stdout: str):
    text = (stdout or "").strip()
    if not text:
        return []
    data = json.loads(text)
    if data is None:
        return []
    if isinstance(data, list):
        return data
    return [data]


def region_for(location: str) -> str:
    if not location or location == "global":
        return "us-central1"
    return location


class CouldNotList(Exception):
    """`kind` is one of google_errors, or OFF when the service was never turned on in this project."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


OFF = "off"
OLD_GCLOUD = "old_gcloud"  # This gcloud has no such command. Nothing is wrong in the project.
_IS_OFF = re.compile(r"SERVICE_DISABLED|has not been used in project \S+ before or it is disabled|API \[[\w.]+\] not enabled on project")


def _rows(result: runner.RunResult) -> list[dict]:
    """What a listing shows. A listing that failed is never an empty one."""
    if not result.ok:
        off = _IS_OFF.search(f"{result.stderr}\n{result.stdout}")
        old = "Invalid choice: 'policies'" in result.stderr
        raise CouldNotList(OLD_GCLOUD if old else OFF if off else google_errors.kind(result))
    try:
        rows = parse_json(result.stdout)
    except json.JSONDecodeError as error:
        raise CouldNotList(google_errors.UNKNOWN) from error
    return [row for row in rows if isinstance(row, dict)]


def list_gcloud(args: list[str]) -> list[dict]:
    return _rows(runner.run_gcloud(args))


def list_bq(project: str) -> list[dict]:
    return _rows(runner.run_bq([f"--project_id={project}", "--format=json", "--quiet", "ls"]))


def _zone_name(row: dict) -> str:
    zone = str(row.get("zone") or "")
    return last_segment(zone) if zone else ""


def _region_name(row: dict) -> str:
    region = str(row.get("region") or "")
    if region:
        return last_segment(region)
    location = str(row.get("location") or "")
    return last_segment(location) if location else ""


def collect(project: str, prefix: str, location: str, failed: dict[str, str] | None = None) -> list[Resource]:
    """`failed` gets the listings that did not work, and why."""
    failed = {} if failed is None else failed
    found: list[Resource] = []
    now = [""]

    def listing(name: str, ask: Callable[[], list[dict]]) -> list[dict]:
        for item in found:
            item.listed_by = item.listed_by or now[0]
        now[0] = name
        try:
            return ask()
        except CouldNotList as error:
            failed[name] = error.kind
            return []

    def listed(args: list[str]) -> list[dict]:
        return listing(" ".join(args[: args.index("list")]), lambda: list_gcloud(args))

    region = region_for(location)
    proj = f"--project={project}"
    quiet = "--quiet"
    fmt = "--format=json"

    def add(kind: str, name: str, delete_args: list[str], **extra: str) -> None:
        if matches_prefix(name, prefix):
            found.append(Resource(kind, name, delete_args, extra))

    for row in listed(["dataflow", "jobs", "list", "--status=active", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        job_id = str(row.get("id") or row.get("jobId") or "")
        job_region = str(row.get("location") or region)
        if job_id and matches_prefix(name, prefix):
            found.append(
                Resource(
                    "dataflow_job",
                    name,
                    [
                        "dataflow",
                        "jobs",
                        "cancel",
                        job_id,
                        f"--region={job_region}",
                        proj,
                        quiet,
                    ],
                )
            )

    for row in listed(
        ["dataproc", "batches", "list", f"--region={region}", proj, fmt, quiet]
    ):
        full = str(row.get("name") or "")
        name = last_segment(full)
        add(
            "dataproc_batch",
            name,
            ["dataproc", "batches", "delete", name, f"--region={region}", proj, quiet],
        )

    for row in listed(
        ["dataproc", "clusters", "list", f"--region={region}", proj, fmt, quiet]
    ):
        name = str(row.get("clusterName") or last_segment(str(row.get("name") or "")))
        add(
            "dataproc_cluster",
            name,
            ["dataproc", "clusters", "delete", name, f"--region={region}", proj, quiet],
        )

    for row in listed(["container", "clusters", "list", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        loc = str(row.get("location") or row.get("zone") or region)
        add(
            "gke_cluster",
            name,
            ["container", "clusters", "delete", name, f"--location={loc}", proj, quiet],
        )

    for row in listed(
        ["ai", "endpoints", "list", f"--region={region}", proj, fmt, quiet]
    ):
        display = str(row.get("displayName") or "")
        full = str(row.get("name") or "")
        endpoint_id = last_segment(full)
        label = display or endpoint_id
        if matches_prefix(label, prefix) or matches_prefix(endpoint_id, prefix):
            found.append(
                Resource(
                    "vertex_endpoint",
                    label,
                    [
                        "ai",
                        "endpoints",
                        "delete",
                        endpoint_id,
                        f"--region={region}",
                        proj,
                        quiet,
                    ],
                )
            )

    for row in listed(["run", "services", "list", proj, fmt, quiet]):
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        name = str(meta.get("name") or row.get("name") or "")
        name = last_segment(name)
        loc = ""
        labels = meta.get("labels") if isinstance(meta.get("labels"), dict) else {}
        loc = str(labels.get("cloud.googleapis.com/location") or region)
        add(
            "cloud_run",
            name,
            ["run", "services", "delete", name, f"--region={loc}", proj, quiet],
        )

    for row in listed(["sql", "instances", "list", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        add("cloud_sql", name, ["sql", "instances", "delete", name, proj, quiet])

    for row in listed(["compute", "instances", "list", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        zone = _zone_name(row)
        args = ["compute", "instances", "delete", name, proj, quiet]
        if zone:
            args.insert(4, f"--zone={zone}")
        add("compute_vm", name, args)

    for row in listed(["compute", "disks", "list", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        zone = _zone_name(row)
        region_name = _region_name(row)
        args = ["compute", "disks", "delete", name, proj, quiet]
        if zone:
            args.insert(4, f"--zone={zone}")
        elif region_name:
            args.insert(4, f"--region={region_name}")
        add("compute_disk", name, args)

    for row in listed(["compute", "snapshots", "list", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        add("compute_snapshot", name, ["compute", "snapshots", "delete", name, proj, quiet])

    for row in listed(
        [
            "compute",
            "networks",
            "vpc-access",
            "connectors",
            "list",
            f"--region={region}",
            proj,
            fmt,
            quiet,
        ]
    ):
        name = last_segment(str(row.get("name") or ""))
        add(
            "vpc_connector",
            name,
            [
                "compute",
                "networks",
                "vpc-access",
                "connectors",
                "delete",
                name,
                f"--region={region}",
                proj,
                quiet,
            ],
        )

    for row in listed(["compute", "firewall-rules", "list", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        add(
            "firewall",
            name,
            ["compute", "firewall-rules", "delete", name, proj, quiet],
        )

    for row in listed(["compute", "networks", "subnets", "list", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        loc = _region_name(row) or region
        add(
            "subnet",
            name,
            ["compute", "networks", "subnets", "delete", name, f"--region={loc}", proj, quiet],
        )

    for row in listed(["compute", "networks", "list", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        add("network", name, ["compute", "networks", "delete", name, proj, quiet])

    for row in listed(["pubsub", "subscriptions", "list", proj, fmt, quiet]):
        name = last_segment(str(row.get("name") or ""))
        add(
            "pubsub_subscription",
            name,
            ["pubsub", "subscriptions", "delete", name, proj, quiet],
        )

    for row in listed(["pubsub", "topics", "list", proj, fmt, quiet]):
        name = last_segment(str(row.get("name") or ""))
        add("pubsub_topic", name, ["pubsub", "topics", "delete", name, proj, quiet])

    for row in listed(["secrets", "list", proj, fmt, quiet]):
        name = last_segment(str(row.get("name") or ""))
        add("secret", name, ["secrets", "delete", name, proj, quiet])

    for row in listed(["iam", "service-accounts", "list", proj, fmt, quiet]):
        email = str(row.get("email") or "")
        account_id = email.split("@", 1)[0]
        add(
            "service_account",
            account_id,
            ["iam", "service-accounts", "delete", email or account_id, proj, quiet],
        )

    for row in listed(["firestore", "databases", "list", proj, fmt, quiet]):
        name = last_segment(str(row.get("name") or ""))
        add(
            "firestore",
            name,
            ["firestore", "databases", "delete", f"--database={name}", proj, quiet],
        )

    for row in listing("bigquery datasets", lambda: list_bq(project)):
        dataset_ref = row.get("datasetReference") if isinstance(row.get("datasetReference"), dict) else {}
        name = str(dataset_ref.get("datasetId") or last_segment(str(row.get("id") or "")))
        if matches_prefix(name, prefix):
            found.append(
                Resource(
                    "bigquery_dataset",
                    name,
                    [
                        f"--project_id={project}",
                        "--quiet",
                        "rm",
                        "-r",
                        "-f",
                        "-d",
                        name,
                    ],
                )
            )

    for row in listed(["logging", "sinks", "list", proj, fmt, quiet]):
        name = str(row.get("name") or "")
        add("logging_sink", name, ["logging", "sinks", "delete", name, proj, quiet])

    for row in listed(["monitoring", "policies", "list", proj, fmt, quiet]):
        display = str(row.get("displayName") or "")
        full = str(row.get("name") or "")
        policy_id = last_segment(full)
        label = display or policy_id
        if matches_prefix(label, prefix) or matches_prefix(policy_id, prefix):
            found.append(
                Resource(
                    "alert_policy",
                    label,
                    ["monitoring", "policies", "delete", policy_id or full, proj, quiet],
                )
            )

    for row in listed(["monitoring", "dashboards", "list", proj, fmt, quiet]):
        display = str(row.get("displayName") or "")
        full = str(row.get("name") or "")
        dash_id = last_segment(full)
        label = display or dash_id
        if matches_prefix(label, prefix) or matches_prefix(dash_id, prefix):
            found.append(
                Resource(
                    "dashboard",
                    label,
                    ["monitoring", "dashboards", "delete", dash_id or full, proj, quiet],
                )
            )

    for row in listed(
        ["artifacts", "repositories", "list", proj, fmt, quiet]
    ):
        full = str(row.get("name") or "")
        name = last_segment(full)
        loc = "us-central1"
        parts = full.split("/")
        if "locations" in parts:
            loc = parts[parts.index("locations") + 1]
        add(
            "artifact_repo",
            name,
            [
                "artifacts",
                "repositories",
                "delete",
                name,
                f"--location={loc}",
                proj,
                quiet,
            ],
        )

    for row in listed(
        ["deploy", "delivery-pipelines", "list", f"--region={region}", proj, fmt, quiet]
    ):
        name = last_segment(str(row.get("name") or ""))
        add(
            "deploy_pipeline",
            name,
            [
                "deploy",
                "delivery-pipelines",
                "delete",
                name,
                f"--region={region}",
                "--force",
                proj,
                quiet,
            ],
        )

    for row in listed(["storage", "buckets", "list", proj, fmt, quiet]):
        raw = str(row.get("name") or row.get("id") or "")
        name = raw.replace("gs://", "").rstrip("/")
        name = last_segment(name)
        if matches_prefix(name, prefix):
            found.append(
                Resource(
                    "bucket",
                    name,
                    ["storage", "rm", "--recursive", f"gs://{name}/", proj, quiet],
                )
            )

    listing("", list)  # The last ones get the name of their listing too.
    return found


def format_inventory(resources: Iterable[Resource], failed: Mapping[str, str] = {}) -> str:
    rows = list(resources)
    if not rows:
        return "Nothing matched in what I could list." if failed else "No resources matched that prefix."
    lines = [f"{len(rows)} resource(s):"]
    for item in rows:
        lines.append(f"  {item.kind}: {item.name}")
    return "\n".join(lines)


def format_failed(failed: Mapping[str, str]) -> list[str]:
    """What could not be listed, so nobody takes silence for "nothing there"."""
    lines = []
    if google_errors.SIGNED_OUT in failed.values():
        lines.append("You're signed out of Google Cloud, so I couldn't look. Run `gcloud auth login`, then try again.")
    words = {google_errors.DENIED: "you don't have access", google_errors.UNKNOWN: "no clear answer", OFF: "the service is turned off in this project",
             OLD_GCLOUD: f"needs gcloud {monitoring.ALERTS_SINCE[0]} or newer, run `gcloud components update`"}
    rest = [(name, kind) for name, kind in failed.items() if kind != google_errors.SIGNED_OUT]
    if rest:
        lines.append("I couldn't list these, so check them in Google Cloud:")
        lines += [f"  {name}: {words.get(kind, words[google_errors.UNKNOWN])}" for name, kind in rest]
    return lines


def delete_all(resources: list[Resource]) -> list[tuple[Resource, bool, str]]:
    results: list[tuple[Resource, bool, str]] = []
    for item in resources:
        if item.kind == "bigquery_dataset":
            outcome = runner.run_bq(item.delete_args)
        else:
            outcome = runner.run_gcloud(item.delete_args)
        message = (outcome.stderr or outcome.stdout).strip()
        results.append((item, outcome.ok, message[:300]))
    return results


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--prefix", default="", help="Everything whose name starts with this, also what this tool did not make")
    parser.add_argument(
        "--project",
        default=os.getenv("GOOGLE_CLOUD_PROJECT", ""),
        help="Google Cloud project id",
    )
    parser.add_argument(
        "--location",
        default=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1"),
        help="Region for regional services when GOOGLE_CLOUD_LOCATION is global",
    )
    parser.add_argument("--list-only", action="store_true", help="List matches and exit")
    return parser.parse_args(argv)


def _ask(prompt: Prompt, message: str) -> str:
    try:
        return prompt(message).strip()
    except EOFError:  # Nobody is there to answer.
        return ""


def _tools_ready(names: Iterable[str], language: str = "en") -> bool:
    """Says which gcloud and bq are used, or why there is none. Without gcloud nothing can be looked at."""
    for name in names:
        problem = runner.tool_problem(name, language)
        if said := problem or runner.tool_choice(name, language):
            print(said)
        if problem and name == "gcloud":
            return False
    return True


def clean_saved_list(list_only: bool, prompt: Prompt) -> int:
    """Removes the pieces this tool made, from every session on this computer."""
    language = terminal.own_language()

    def t(english: str, spanish: str) -> str:
        return spanish if language == "es" else english

    try:
        book = ledger.saved()
    except ledger.Unreadable:
        print(t("I couldn't read the saved list, so nothing was removed:", "No pude leer la lista guardada, así que no se quitó nada:"), ledger.default_path())
        return 1
    older = terminal.damaged(language)  # Their pieces may still run, so this is never "all clear".
    for line in older:
        print(line)
    unread = 1 if older else 0
    rows = clean_up.standing(book, language)
    if not rows:
        print(t("There is nothing to remove. The saved list is empty.", "No hay nada que quitar. La lista guardada está vacía."))
        return unread
    projects = {piece.id: piece.project for piece in book.pieces}
    print(t("Made by this tool and still on the list:", "Hecho por esta herramienta y todavía en la lista:"))
    for row in rows:
        print(f"  - {row['label']} {terminal.plain(row['name'])} ({projects[row['id']]})" + (f". {row['note']}" if row["note"] else "")
              + (f" {terminal.red(row['warning'], sys.stdout)}" if row["warning"] else "")
              + ("" if row["can_remove"] else f" {row['console_url']}"))
    if list_only:
        return unread
    if not _tools_ready(["gcloud", *(["bq"] if any(p.action.startswith("bigquery.") for p in book.pieces) else [])], language):
        return 1
    mine = sum(row["can_remove"] for row in rows)
    if mine:
        question = t(f'Remove {mine} of these and everything in them? You can\'t undo this. Type "yes": ',
                     f'¿Quitar {mine} de estas y todo lo que tienen? No se puede deshacer. Escribe "sí": ')
    else:
        question = t('I can\'t remove any of these for you. Type "yes" and I\'ll check which ones are gone: ',
                     'No puedo quitar ninguna de estas por ti. Escribe "sí" y reviso cuáles ya no están: ')
    if _ask(prompt, question).lower() not in {"yes", "sí", "si"}:
        print(t("Nothing was removed.", "No se quitó nada."))
        return unread
    stop = events.subscribe(lambda event: print(f"  {terminal.plain(event.message)}...", flush=True) if event.agent == "worker" else None)
    try:
        results = clean_up.clean_up(book, [row["id"] for row in rows], language)
    finally:
        stop()
    left = []
    for r in results:
        link = "" if r.status == "gone" else f" {console_url(r.piece.action, r.piece.name, r.piece.project, r.piece.region)}"
        red = f" {terminal.red(r.warning, sys.stdout)}" if r.warning else ""
        print(f"- {terminal.plain(r.piece.name)}: {r.message}{red}{link}")
        if r.status != "gone" and not (r.piece.unsure and not r.seen and _user_checked(book, r.piece, language, prompt)):
            left.append(r)
    return 1 if left else unread


def _user_checked(book: ledger.Ledger, piece: ledger.Piece, language: str, prompt: Prompt) -> bool:
    """For a piece nobody is sure of: the user can look in Google Cloud and say it is gone. True when it is off the list."""
    es, name = language == "es", terminal.plain(piece.name)
    question = (f'  Si miraste en Google Cloud y {name} no está, escribe "no está". Si no, pulsa Enter: ' if es
                else f'  If you looked in Google Cloud and {name} is not there, type "gone". If not, press Enter: ')
    if _ask(prompt, question).lower() not in {"gone", "no está", "no esta"}:
        return False
    results = clean_up.say_gone(book, piece.id, language)
    print(f"- {name}: {results[0].message}")
    return results[0].status == "gone"


def run_cleanup(argv: list[str] | None = None, prompt: Prompt = _prompt) -> int:
    args = parse_args(argv)
    if not args.prefix:
        return clean_saved_list(args.list_only, prompt)
    try:
        prefix = check_prefix(args.prefix)
        project = validate.check("project", args.project)
    except ValidationError as exc:
        print(str(exc))
        return 1

    if not _tools_ready(["gcloud", "bq"]):
        return 1
    failed: dict[str, str] = {}
    resources = collect(project, prefix, args.location, failed)
    for line in format_failed(failed):
        print(line)
    if google_errors.SIGNED_OUT in failed.values():
        return 1
    print(format_inventory(resources, failed))
    unseen = 1 if set(failed.values()) - {OFF, OLD_GCLOUD} else 0
    if args.list_only or not resources:
        return unseen

    print(
        "WARNING: this list goes by name only. It may include things this tool did not make. "
        "Without --prefix, only what this tool made is removed."
    )
    answer = _ask(prompt, f"To delete all {len(resources)} in {project}, type the prefix again: ")
    if answer != prefix:
        print("No resources deleted.")
        return unseen

    done = delete_all(resources)
    # Google can say yes and still be busy, so only another look says what is gone.
    blind: dict[str, str] = {}
    there = [(item.kind, item.delete_args) for item in collect(project, prefix, args.location, blind)]
    left = 0
    for item, ok, message in done:
        if not ok:
            said = f"failed {item.kind} {item.name}: {message}"
        elif item.listed_by in blind:
            said = f"asked Google to remove {item.kind} {item.name}, and couldn't check if it is gone"
        elif (item.kind, item.delete_args) in there:
            said = f"asked Google to remove {item.kind} {item.name}. It isn't finished yet, so check again in a few minutes"
        else:
            print(f"deleted {item.kind} {item.name}")
            continue
        left += 1
        print(said)
    return 1 if left else unseen


def main() -> int:
    load_repo_env()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # An old Windows terminal can't show every sign.
    return run_cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
