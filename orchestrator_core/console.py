"""Links to each piece in the Google Cloud console."""

from __future__ import annotations

from urllib.parse import quote

CONSOLE = "https://console.cloud.google.com"

# Official console entry points. Storage bucket URLs are documented at
# https://cloud.google.com/storage/docs/cloud-console
_CONSOLE_BY_SERVICE = {
    "storage": lambda resource, project, region: (
        f"{CONSOLE}/storage/browser/{quote(resource, safe='')}?project={quote(project)}"
        if resource
        else f"{CONSOLE}/storage/browser?project={quote(project)}"
    ),
    "pubsub": lambda resource, project, region: (
        f"{CONSOLE}/cloudpubsub/topic/detail/{quote(resource, safe='')}?project={quote(project)}"
        if resource
        else f"{CONSOLE}/cloudpubsub/topic/list?project={quote(project)}"
    ),
    "firestore": lambda resource, project, region: (
        f"{CONSOLE}/firestore/databases/{quote(resource or '(default)', safe='()')}/data"
        f"?project={quote(project)}"
    ),
    "iam": lambda resource, project, region: (
        f"{CONSOLE}/iam-admin/serviceaccounts?project={quote(project)}"
    ),
    "secret_manager": lambda resource, project, region: (
        f"{CONSOLE}/security/secret-manager/secret/{quote(resource, safe='')}/versions"
        f"?project={quote(project)}"
        if resource
        else f"{CONSOLE}/security/secret-manager?project={quote(project)}"
    ),
    "monitoring": lambda resource, project, region: (
        f"{CONSOLE}/monitoring/dashboards?project={quote(project)}"
    ),
    "bigquery": lambda resource, project, region: (
        f"{CONSOLE}/bigquery?project={quote(project)}"
    ),
    "compute": lambda resource, project, region: (
        f"{CONSOLE}/compute/instances?project={quote(project)}"
    ),
    "cloud_sql": lambda resource, project, region: (
        f"{CONSOLE}/sql/instances/{quote(resource, safe='')}/overview?project={quote(project)}"
        if resource
        else f"{CONSOLE}/sql/instances?project={quote(project)}"
    ),
    "cloud_run": lambda resource, project, region: (
        f"{CONSOLE}/run/detail/{quote(region or 'us-central1', safe='')}/{quote(resource, safe='')}"
        f"?project={quote(project)}"
        if resource
        else f"{CONSOLE}/run?project={quote(project)}"
    ),
    "artifacts": lambda resource, project, region: (
        f"{CONSOLE}/artifacts?project={quote(project)}"
    ),
    "logging": lambda resource, project, region: (
        f"{CONSOLE}/logs/router?project={quote(project)}"
    ),
    "vpc": lambda resource, project, region: (
        f"{CONSOLE}/networking/networks/list?project={quote(project)}"
    ),
    "gke": lambda resource, project, region: (
        f"{CONSOLE}/kubernetes/list?project={quote(project)}"
    ),
    "dataflow": lambda resource, project, region: (
        f"{CONSOLE}/dataflow/jobs?project={quote(project)}"
    ),
    "dataproc": lambda resource, project, region: (
        f"{CONSOLE}/dataproc/batches?project={quote(project)}"
    ),
    "vertex": lambda resource, project, region: (
        f"{CONSOLE}/vertex-ai?project={quote(project)}"
    ),
}
# Kinds that live on another page than the rest of their service.
_CONSOLE_BY_ACTION = {
    "compute.snapshot_disk": "compute/snapshots",
    "monitoring.create_alert": "monitoring/alerting/policies",
}


def console_url(action: str, resource: str, project: str, region: str = "") -> str:
    if not project:
        return f"{CONSOLE}/"
    if action in _CONSOLE_BY_ACTION:
        return f"{CONSOLE}/{_CONSOLE_BY_ACTION[action]}?project={quote(project)}"
    service = (action or "").split(".", 1)[0]
    builder = _CONSOLE_BY_SERVICE.get(service)
    if builder is None:
        return f"{CONSOLE}/home/dashboard?project={quote(project)}"
    try:
        return builder(resource or "", project, region or "")
    except Exception:
        return f"{CONSOLE}/home/dashboard?project={quote(project)}"
