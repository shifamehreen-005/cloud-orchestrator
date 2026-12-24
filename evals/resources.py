"""Check and list Google Cloud resources through orchestrator_core.runner."""

from __future__ import annotations

import json
from typing import Any

from evals.schema import ResourceExpect
from evals.scoring import ResourceCheck
from orchestrator_core import runner, validate
from orchestrator_core.validate import ValidationError

# gcloud wide flags confirmed with --help on Google Cloud SDK 596.0.2.
# bq uses --project_id, --format=json, and --quiet (bq --help).


def gcloud_read(args: list[str], project: str) -> runner.RunResult:
    return runner.run_gcloud([*args, f"--project={project}", "--format=json", "--quiet"])


def gcloud_write(args: list[str], project: str) -> runner.RunResult:
    return runner.run_gcloud([*args, f"--project={project}", "--quiet"])


def bq_read(args: list[str], project: str) -> runner.RunResult:
    return runner.run_bq([f"--project_id={project}", "--format=json", "--quiet", *args])


def bq_write(args: list[str], project: str) -> runner.RunResult:
    return runner.run_bq([f"--project_id={project}", "--quiet", *args])


def _ok_json(result: runner.RunResult) -> Any:
    if not result.ok:
        return None
    text = (result.stdout or "").strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}


def _sa_email(name: str, project: str) -> str:
    if "@" in name:
        return name
    return f"{name}@{project}.iam.gserviceaccount.com"


def describe_command(resource: ResourceExpect, project: str, region: str) -> tuple[str, list[str]]:
    """Return ('gcloud'|'bq', args without the executable)."""
    kind = resource.kind
    name = resource.name
    loc = resource.region or region
    zone = resource.zone or f"{region}-a"
    if kind == "bucket":
        validate.check("bucket", name)
        return "gcloud", ["storage", "buckets", "describe", f"gs://{name}"]
    if kind == "topic":
        validate.check("pubsub_id", name)
        return "gcloud", ["pubsub", "topics", "describe", name]
    if kind == "subscription":
        validate.check("pubsub_id", name)
        return "gcloud", ["pubsub", "subscriptions", "describe", name]
    if kind == "firestore_db":
        validate.check("firestore_db", name)
        return "gcloud", ["firestore", "databases", "describe", f"--database={name}"]
    if kind == "service_account":
        validate.check("service_account", name.split("@", 1)[0])
        return "gcloud", ["iam", "service-accounts", "describe", _sa_email(name, project)]
    if kind == "secret":
        validate.check("secret", name)
        return "gcloud", ["secrets", "describe", name]
    if kind == "dashboard":
        return "gcloud", ["monitoring", "dashboards", "list"]
    if kind == "vm":
        validate.check("resource", name)
        return "gcloud", ["compute", "instances", "describe", name, f"--zone={zone}"]
    if kind == "sql_instance":
        validate.check("resource", name)
        return "gcloud", ["sql", "instances", "describe", name]
    if kind == "cloud_run":
        validate.check("resource", name)
        return "gcloud", ["run", "services", "describe", name, f"--region={loc}"]
    if kind == "artifact_repo":
        validate.check("resource", name)
        return "gcloud", ["artifacts", "repositories", "describe", name, f"--location={loc}"]
    if kind == "logging_sink":
        return "gcloud", ["logging", "sinks", "describe", name]
    if kind == "network":
        validate.check("resource", name)
        return "gcloud", ["compute", "networks", "describe", name]
    if kind == "subnet":
        validate.check("resource", name)
        return "gcloud", ["compute", "networks", "subnets", "describe", name, f"--region={loc}"]
    if kind == "firewall":
        validate.check("resource", name)
        return "gcloud", ["compute", "firewall-rules", "describe", name]
    if kind == "vpc_connector":
        validate.check("resource", name)
        return "gcloud", ["compute", "networks", "vpc-access", "connectors", "describe", name, f"--region={loc}"]
    if kind == "dataset":
        validate.check("bq_id", name)
        return "bq", ["show", name]
    if kind == "table":
        return "bq", ["show", name]
    if kind == "iam_grant":
        return "gcloud", ["projects", "get-iam-policy", project]
    if kind == "gke_cluster":
        validate.check("resource", name)
        return "gcloud", ["container", "clusters", "describe", name, f"--location={loc}"]
    raise ValueError(f"unsupported resource kind: {kind}")


def check_resource(resource: ResourceExpect, project: str, region: str, prefix: str = "") -> ResourceCheck:
    if not resource.name and resource.name_contains:
        inventory = list_prefixed(project, resource.name_contains or prefix)
        matches = [item["name"] for item in inventory if item["kind"] == resource.kind]
        if matches:
            return ResourceCheck(resource.kind, matches[0], True, "prefix inventory")
        return ResourceCheck(resource.kind, resource.name_contains, False, "prefix inventory")
    name = resource.name or resource.name_contains
    try:
        tool, args = describe_command(resource, project, region)
    except (ValidationError, ValueError) as exc:
        return ResourceCheck(resource.kind, name, False, str(exc))

    if tool == "bq":
        result = bq_read(args, project)
    else:
        result = gcloud_read(args, project)

    if resource.kind == "dashboard":
        payload = _ok_json(result) if result.ok else None
        found = _dashboard_match(payload, resource)
        return ResourceCheck(resource.kind, found or name, bool(found), result.stderr.strip()[:300])
    if resource.kind == "iam_grant":
        payload = _ok_json(result) if result.ok else None
        found = _iam_grant_present(payload, resource.name, project)
        return ResourceCheck(resource.kind, resource.name, found, result.stderr.strip()[:300])

    exists = result.ok
    return ResourceCheck(resource.kind, name, exists, (result.stderr or result.stdout).strip()[:300])


def _dashboard_match(payload: Any, resource: ResourceExpect) -> str:
    items = payload if isinstance(payload, list) else []
    needle = resource.name or resource.name_contains
    for item in items:
        if not isinstance(item, dict):
            continue
        display = str(item.get("displayName") or "")
        ident = str(item.get("name") or "")
        if resource.name and (display == resource.name or ident.endswith("/" + resource.name) or needle in display):
            return display or ident
        if resource.name_contains and resource.name_contains in display:
            return display or ident
    return ""


def _iam_grant_present(payload: Any, sa_name: str, project: str) -> bool:
    if not isinstance(payload, dict):
        return False
    email = _sa_email(sa_name, project)
    member = f"serviceAccount:{email}"
    for binding in payload.get("bindings") or []:
        members = binding.get("members") or []
        if member in members:
            return True
    return False


LISTERS: list[tuple[str, str, list[str]]] = [
    ("bucket", "gcloud", ["storage", "buckets", "list"]),
    ("topic", "gcloud", ["pubsub", "topics", "list"]),
    ("subscription", "gcloud", ["pubsub", "subscriptions", "list"]),
    ("firestore_db", "gcloud", ["firestore", "databases", "list"]),
    ("service_account", "gcloud", ["iam", "service-accounts", "list"]),
    ("secret", "gcloud", ["secrets", "list"]),
    ("dashboard", "gcloud", ["monitoring", "dashboards", "list"]),
    ("vm", "gcloud", ["compute", "instances", "list"]),
    ("sql_instance", "gcloud", ["sql", "instances", "list"]),
    ("cloud_run", "gcloud", ["run", "services", "list"]),
    ("artifact_repo", "gcloud", ["artifacts", "repositories", "list"]),
    ("logging_sink", "gcloud", ["logging", "sinks", "list"]),
    ("network", "gcloud", ["compute", "networks", "list"]),
    ("subnet", "gcloud", ["compute", "networks", "subnets", "list"]),
    ("firewall", "gcloud", ["compute", "firewall-rules", "list"]),
    ("dataset", "bq", ["ls"]),
    ("gke_cluster", "gcloud", ["container", "clusters", "list"]),
]


def _names_from_payload(kind: str, payload: Any) -> list[str]:
    names: list[str] = []
    items: list[Any]
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("datasets") or payload.get("items") or []
        if not items and payload:
            items = [payload]
    else:
        return names
    for item in items:
        if isinstance(item, str):
            names.append(item)
            continue
        if not isinstance(item, dict):
            continue
        if kind == "dataset":
            ref = item.get("datasetReference") or {}
            names.append(str(ref.get("datasetId") or item.get("id") or item.get("datasetId") or ""))
            continue
        if kind == "dashboard":
            names.append(str(item.get("displayName") or item.get("name") or ""))
            continue
        if kind == "service_account":
            email = str(item.get("email") or "")
            names.append(email.split("@", 1)[0] if email else str(item.get("name") or ""))
            continue
        raw = str(item.get("name") or item.get("id") or "")
        names.append(raw.rsplit("/", 1)[-1])
    return [n for n in names if n]


def list_prefixed(project: str, prefix: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for kind, tool, args in LISTERS:
        result = bq_read(args, project) if tool == "bq" else gcloud_read(args, project)
        if not result.ok:
            continue
        payload = _ok_json(result)
        for name in _names_from_payload(kind, payload):
            if prefix in name and name != "default":
                found.append({"kind": kind, "name": name})
    # VPC connectors need a region; list us-central1 by default for leftovers.
    conn = gcloud_read(
        ["compute", "networks", "vpc-access", "connectors", "list", "--region=us-central1"],
        project,
    )
    if conn.ok:
        for name in _names_from_payload("vpc_connector", _ok_json(conn)):
            if prefix in name:
                found.append({"kind": "vpc_connector", "name": name})
    return found


def check_expected(
    resources: list[ResourceExpect], project: str, region: str, prefix: str = ""
) -> list[ResourceCheck]:
    return [check_resource(resource, project, region, prefix) for resource in resources]


def checks_for_absent(kinds: list[str], prefix: str, inventory: list[dict[str, str]]) -> list[ResourceCheck]:
    checks: list[ResourceCheck] = []
    for kind in kinds:
        matches = [item["name"] for item in inventory if item["kind"] == kind and prefix in item["name"]]
        if matches:
            for name in matches:
                checks.append(ResourceCheck(kind, name, True, "prefix inventory"))
        else:
            checks.append(ResourceCheck(kind, prefix, False, "prefix inventory"))
    return checks
