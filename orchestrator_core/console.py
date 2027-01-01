"""The link to each piece in the Google Cloud console. Every link on the page, in the chat and in the terminal comes from here."""

from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import quote

CONSOLE = "https://console.cloud.google.com"

# Official console entry points, checked against Google Cloud docs:
# Storage: https://cloud.google.com/storage/docs/request-endpoints
# Pub/Sub topics: https://cloud.google.com/pubsub/docs/publish-receive-messages-console
# Pub/Sub create: https://cloud.google.com/pubsub/docs/create-topic
# Firestore: https://cloud.google.com/firestore/docs/manage-databases
# Secret Manager: https://cloud.google.com/secret-manager/docs/view-secret-details
# IAM service accounts: https://cloud.google.com/iam/docs/service-accounts-create
# Monitoring dashboards: https://cloud.google.com/monitoring/charts/dashboards
# BigQuery: https://cloud.google.com/bigquery/docs/tables
# Compute: https://cloud.google.com/compute/docs/instances/create-start-instance
# Cloud SQL: https://cloud.google.com/sql/docs/mysql/create-instance
# Cloud Run: https://cloud.google.com/run/docs/managing/services
# Artifact Registry: https://cloud.google.com/artifact-registry/docs/repositories/create-repos
# Logging sinks: https://cloud.google.com/logging/docs/export/configure_export_v2
# VPC: https://cloud.google.com/vpc/docs/create-modify-vpc-networks
# GKE: https://cloud.google.com/kubernetes-engine/docs/how-to/creating-an-autopilot-cluster

# One page for everything of this kind.
_LISTS = {
    "compute.snapshot_disk": "compute/snapshots", "monitoring.create_alert": "monitoring/alerting/policies",
    "iam": "iam-admin/serviceaccounts", "monitoring": "monitoring/dashboards", "logging": "logs/router", "vertex": "vertex-ai",
    "dataflow": "dataflow/jobs", "dataproc": "dataproc/batches", "cloud_deploy": "deploy/delivery-pipelines",
}


def _seg(value: str) -> str:
    return quote(value, safe="-_.~")


def console_url(action: str, resource: str = "", project: str = "", params: Mapping[str, Any] | None = None, region: str = "") -> str:
    """`params` are the step's settings, or the names on our list. Without them the name alone must do."""
    given = {key: str(value or "") for key, value in (params or {}).items()}
    project = (project or "").strip()
    name = str(resource or "")
    service = (action or "").partition(".")[0]
    path = _page(action or "", service, name, given, given.get("location") or given.get("region") or region or "", project)
    if "?" in path:
        return f"{CONSOLE}/{path}"  # BigQuery names the project in its own way.
    return f"{CONSOLE}/{path}" + (f"?project={quote(project, safe='')}" if project else "")


def _page(action: str, service: str, name: str, given: Mapping[str, str], place: str, project: str) -> str:
    if service == "iam" and "grant" in action:
        return "iam-admin/iam"  # Who has access.
    if listed := _LISTS.get(action) or _LISTS.get(service):
        return listed
    if service == "storage":
        bucket = given.get("bucket") or name.removeprefix("gs://").partition("/")[0]
        return f"storage/browser/{_seg(bucket)}" if bucket else "storage/browser"
    if service == "pubsub":
        kind = "subscription" if "subscription" in action else "topic"
        called = given.get(kind) or name
        return f"cloudpubsub/{kind}/detail/{_seg(called)}" if called else f"cloudpubsub/{kind}/list"
    if service == "firestore":
        database = given.get("database") or (name if action == "firestore.create_db" else "") or "(default)"
        return f"firestore/databases/{'-default-' if database == '(default)' else _seg(database)}/data"
    if service == "secret_manager":
        secret = given.get("secret_id") or name.partition("/")[0]
        return f"security/secret-manager/secret/{_seg(secret)}/versions" if secret else "security/secret-manager"
    if service == "bigquery":
        dataset, table = given.get("dataset", ""), given.get("table", "")
        if not dataset or not project:
            return "bigquery"
        return f"bigquery?p={quote(project, safe='')}&d={_seg(dataset)}" + (f"&t={_seg(table)}&page=table" if table else "&page=dataset")
    if service == "compute":
        instance, zone = given.get("instance") or name, given.get("zone", "")
        return f"compute/instancesDetail/zones/{_seg(zone)}/instances/{_seg(instance)}" if instance and zone else "compute/instances"
    if service == "cloud_sql":
        instance = given.get("instance") or (name if action.endswith("_instance") else "")
        return f"sql/instances/{_seg(instance)}/overview" if instance else "sql/instances"
    if service == "cloud_run":
        called = given.get("service") or name
        return f"run/detail/{_seg(place or 'us-central1')}/{_seg(called)}/metrics" if called else "run/services"
    if service == "artifacts":
        repository = given.get("repository") or (name if action.endswith("_repo") else "")
        return f"artifacts/docker/{quote(project, safe='')}/{_seg(place)}/{_seg(repository)}" if repository and place and project else "artifacts"
    if service == "gke":
        cluster = given.get("cluster") or (name if action.endswith("_cluster") else "")
        return f"kubernetes/clusters/details/{_seg(place)}/{_seg(cluster)}/details" if cluster and place else "kubernetes/list"
    if service == "vpc":
        network = given.get("network") or name if action.endswith("_network") else ""
        return f"networking/networks/details/{_seg(network)}" if network else "networking/networks/list"
    return "home/dashboard"
