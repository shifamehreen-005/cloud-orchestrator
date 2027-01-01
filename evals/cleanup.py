"""Delete eval resources whose names contain the run prefix."""

from __future__ import annotations

from evals.resources import bq_write, gcloud_read, gcloud_write, list_prefixed

# Delete order keeps dependents ahead of parents. Commands and flags were
# confirmed with --help. default network, default firewall names, and the
# Firestore (default) database are never deleted.


def _delete_one(kind: str, name: str, project: str, region: str) -> str:
    zone = f"{region}-a"
    if kind == "subscription":
        result = gcloud_write(["pubsub", "subscriptions", "delete", name], project)
    elif kind == "topic":
        result = gcloud_write(["pubsub", "topics", "delete", name], project)
    elif kind == "dashboard":
        listed = gcloud_read(["monitoring", "dashboards", "list"], project)
        target = name
        if listed.ok:
            import json

            try:
                payload = json.loads(listed.stdout or "[]")
            except json.JSONDecodeError:
                payload = []
            for item in payload if isinstance(payload, list) else []:
                display = str(item.get("displayName") or "")
                ident = str(item.get("name") or "")
                if display == name or name in display or ident.endswith("/" + name):
                    target = ident or name
                    break
        result = gcloud_write(["monitoring", "dashboards", "delete", target], project)
    elif kind == "secret":
        result = gcloud_write(["secrets", "delete", name], project)
    elif kind == "cloud_run":
        result = gcloud_write(["run", "services", "delete", name, f"--region={region}"], project)
    elif kind == "vpc_connector":
        result = gcloud_write(
            ["compute", "networks", "vpc-access", "connectors", "delete", name, f"--region={region}"],
            project,
        )
    elif kind == "vm":
        result = gcloud_write(["compute", "instances", "delete", name, f"--zone={zone}"], project)
    elif kind == "sql_instance":
        result = gcloud_write(["sql", "instances", "delete", name], project)
    elif kind == "firewall":
        if name in {"default-allow-ssh", "default-allow-icmp", "default-allow-internal", "default-allow-rdp"}:
            return f"skipped protected firewall {name}"
        result = gcloud_write(["compute", "firewall-rules", "delete", name], project)
    elif kind == "subnet":
        result = gcloud_write(["compute", "networks", "subnets", "delete", name, f"--region={region}"], project)
    elif kind == "network":
        if name == "default":
            return "skipped default network"
        result = gcloud_write(["compute", "networks", "delete", name], project)
    elif kind == "artifact_repo":
        result = gcloud_write(["artifacts", "repositories", "delete", name, f"--location={region}"], project)
    elif kind == "logging_sink":
        result = gcloud_write(["logging", "sinks", "delete", name], project)
    elif kind == "dataset":
        result = bq_write(["rm", "-r", "-f", "-d", name], project)
    elif kind == "firestore_db":
        if name == "(default)":
            return "skipped Firestore (default)"
        result = gcloud_write(["firestore", "databases", "delete", f"--database={name}"], project)
    elif kind == "bucket":
        gcloud_write(["storage", "rm", f"gs://{name}/**", "--recursive"], project)
        result = gcloud_write(["storage", "buckets", "delete", f"gs://{name}"], project)
    elif kind == "service_account":
        email = name if "@" in name else f"{name}@{project}.iam.gserviceaccount.com"
        result = gcloud_write(["iam", "service-accounts", "delete", email], project)
    elif kind == "gke_cluster":
        result = gcloud_write(["container", "clusters", "delete", name, f"--location={region}"], project)
    else:
        return f"no delete handler for {kind} {name}"
    if result.ok:
        return f"deleted {kind} {name}"
    return f"failed to delete {kind} {name}: {(result.stderr or result.stdout).strip()[:200]}"


DELETE_ORDER = [
    "subscription",
    "cloud_run",
    "vpc_connector",
    "vm",
    "sql_instance",
    "gke_cluster",
    "firewall",
    "subnet",
    "topic",
    "dashboard",
    "secret",
    "artifact_repo",
    "logging_sink",
    "dataset",
    "firestore_db",
    "bucket",
    "service_account",
    "network",
]


def cleanup_prefix(project: str, prefix: str, region: str) -> dict:
    inventory = list_prefixed(project, prefix)
    notes: list[str] = []
    by_kind: dict[str, list[str]] = {}
    for item in inventory:
        by_kind.setdefault(item["kind"], []).append(item["name"])
    for kind in DELETE_ORDER:
        for name in by_kind.get(kind, []):
            notes.append(_delete_one(kind, name, project, region))
    remaining = list_prefixed(project, prefix)
    return {
        "attempted": notes,
        "remaining": remaining,
    }
