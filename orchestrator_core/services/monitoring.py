"""Cloud Monitoring dashboards and alerting policies.

Dashboards chart the plan's real resources. Cloud Run widgets are added only
when a Cloud Run service name is supplied. Alerting uses
``gcloud monitoring policies``. It left alpha in gcloud 549.0.0 (2025-12-09), see
https://cloud.google.com/sdk/docs/release-notes. The alpha form needs an extra component, so
an older gcloud gets ``not_supported``, and the project check says it before the yes.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from typing import Any, Optional

from pydantic import BaseModel, Field

from orchestrator_core import google_errors, runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import compare, different
from orchestrator_core.validate import ValidationError

# Verified against https://cloud.google.com/monitoring/api/metrics_gcp_p_z
# and https://cloud.google.com/monitoring/api/metrics_gcp_d_h (2026-12-18).
METRIC_BUCKET_OBJECTS = "storage.googleapis.com/storage/object_count"
# Precise published-message count. topic/message_sizes is a DISTRIBUTION, so
# ALIGN_COUNT is invalid; Google documents this PromQL count instead.
# https://cloud.google.com/pubsub/docs/monitoring
METRIC_PUBSUB_MESSAGE_COUNT = "pubsub.googleapis.com/topic/message_sizes_count"
# GA INT64 publish-request metric, used for threshold alerts.
METRIC_PUBSUB_PUBLISH_REQUESTS = "pubsub.googleapis.com/topic/send_request_count"
METRIC_FIRESTORE_WRITES = "firestore.googleapis.com/document/write_ops_count"
METRIC_CLOUD_RUN_REQUESTS = "run.googleapis.com/request_count"

_DISPLAY_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}")
_DASHBOARD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_CLOUD_RUN = re.compile(r"[a-z](?:[-a-z0-9]{0,47}[a-z0-9])?")
_DURATION_OK = re.compile(r"[0-9]+")


ALERTS_SINCE = (549, 0, 0)
ALERT_ACTIONS = frozenset({"monitoring.create_alert", "monitoring.delete_alert"})


def alerts_problem(version: str = "") -> str:
    """What to say when this gcloud has no command for alerts."""
    now = f" (yours is {version})" if version else ""
    return (f"Alerts need gcloud {ALERTS_SINCE[0]} or newer{now}. Run `gcloud components update` in your terminal, "
            "or leave the alert out.")


def _no_alerts(result: runner.RunResult) -> bool:
    return not result.ok and "Invalid choice: 'policies'" in f"{result.stderr}\n{result.stdout}"


class CreateDashboard(BaseModel):
    display_name: str
    bucket: str = ""
    topic: str = ""
    firestore_database: str = ""
    cloud_run_service: str = ""
    cloud_run_region: str = ""


class CreateAlert(BaseModel):
    display_name: str
    bucket: str = ""
    topic: str = ""
    firestore_database: str = ""
    cloud_run_service: str = ""
    cloud_run_region: str = ""
    threshold_value: float = 0.0
    duration_seconds: int = Field(default=300)
    comparison: str = "COMPARISON_GT"


class DeleteDashboard(BaseModel):
    display_name: str = ""
    dashboard_id: str = ""


class DeleteAlert(BaseModel):
    policy: str = Field(description="The alert's id, or projects/PROJECT/alertPolicies/ID. Two alerts can share a display name.")


def _check_display_name(value: str) -> str:
    if not isinstance(value, str) or not _DISPLAY_NAME.fullmatch(value):
        raise ValidationError(f"invalid display name: {value!r}")
    return value


def _check_cloud_run(value: str) -> str:
    if not isinstance(value, str) or not _CLOUD_RUN.fullmatch(value):
        raise ValidationError(f"invalid cloud run service name: {value!r}")
    return value


def _check_dashboard_id(value: str, project: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValidationError(f"invalid dashboard id: {value!r}")
    prefix = f"projects/{project}/dashboards/"
    raw = value[len(prefix) :] if value.startswith(prefix) else value
    if value.startswith("projects/") and not value.startswith(prefix):
        raise ValidationError(f"dashboard id is not in project {project}: {value!r}")
    if not _DASHBOARD_ID.fullmatch(raw):
        raise ValidationError(f"invalid dashboard id: {value!r}")
    return raw


def _validate_resources(
    bucket: str,
    topic: str,
    firestore_database: str,
    cloud_run_service: str,
    cloud_run_region: str,
    ctx: RunContext,
) -> None:
    validate.check("project", ctx.project)
    if bucket:
        validate.check("bucket", bucket)
    if topic:
        validate.check("pubsub_id", topic)
    if firestore_database:
        validate.check("firestore_db", firestore_database)
    if cloud_run_service:
        _check_cloud_run(cloud_run_service)
        validate.check("location", cloud_run_region or ctx.region)
    elif cloud_run_region:
        validate.check("location", cloud_run_region)


def _has_chart_target(
    bucket: str, topic: str, firestore_database: str, cloud_run_service: str
) -> bool:
    return bool(bucket or topic or firestore_database or cloud_run_service)


def _xy_widget(
    title: str,
    metric_filter: str,
    aligner: str,
    reducer: str,
    alignment_period: str,
) -> dict[str, Any]:
    aggregation: dict[str, Any] = {
        "alignmentPeriod": alignment_period,
        "perSeriesAligner": aligner,
    }
    if reducer:
        aggregation["crossSeriesReducer"] = reducer
    return {
        "title": title,
        "xyChart": {
            "dataSets": [
                {
                    "plotType": "LINE",
                    "timeSeriesQuery": {
                        "timeSeriesFilter": {
                            "filter": metric_filter,
                            "aggregation": aggregation,
                        }
                    },
                }
            ],
            "yAxis": {"scale": "LINEAR"},
        },
    }


def _promql_widget(title: str, query: str) -> dict[str, Any]:
    return {
        "title": title,
        "xyChart": {
            "dataSets": [
                {
                    "plotType": "LINE",
                    "timeSeriesQuery": {"prometheusQuery": query},
                }
            ],
            "yAxis": {"scale": "LINEAR"},
        },
    }


def _pubsub_message_query(project: str, topic: str) -> str:
    # Official published-message count from Cloud Pub/Sub monitoring docs.
    return (
        "sum by (topic_id) (\n"
        "  increase({\n"
        f'    "__name__"="{METRIC_PUBSUB_MESSAGE_COUNT}",\n'
        '    "monitored_resource"="pubsub_topic",\n'
        f'    "project_id"="{project}",\n'
        f'    "topic_id"="{topic}"\n'
        "  }[${__interval}])\n"
        ")"
    )


def build_dashboard(p: CreateDashboard, ctx: RunContext) -> dict[str, Any]:
    """Return the dashboard JSON. Cloud Run widgets appear only if requested."""
    widgets: list[dict[str, Any]] = []
    if p.bucket:
        widgets.append(
            _xy_widget(
                f"Bucket objects ({p.bucket})",
                (
                    f'metric.type="{METRIC_BUCKET_OBJECTS}" AND '
                    f'resource.type="gcs_bucket" AND '
                    f'resource.labels.bucket_name="{p.bucket}"'
                ),
                "ALIGN_MEAN",
                "REDUCE_SUM",
                "300s",
            )
        )
    if p.topic:
        widgets.append(
            _promql_widget(
                f"Pub/Sub messages ({p.topic})",
                _pubsub_message_query(ctx.project, p.topic),
            )
        )
    if p.firestore_database:
        widgets.append(
            _xy_widget(
                f"Firestore writes ({p.firestore_database})",
                (
                    f'metric.type="{METRIC_FIRESTORE_WRITES}" AND '
                    f'resource.type="firestore.googleapis.com/Database" AND '
                    f'resource.labels.database_id="{p.firestore_database}"'
                ),
                "ALIGN_DELTA",
                "REDUCE_SUM",
                "60s",
            )
        )
    if p.cloud_run_service:
        region = p.cloud_run_region or ctx.region
        widgets.append(
            _xy_widget(
                f"Cloud Run requests ({p.cloud_run_service})",
                (
                    f'metric.type="{METRIC_CLOUD_RUN_REQUESTS}" AND '
                    f'resource.type="cloud_run_revision" AND '
                    f'resource.labels.service_name="{p.cloud_run_service}" AND '
                    f'resource.labels.location="{region}"'
                ),
                "ALIGN_DELTA",
                "REDUCE_SUM",
                "60s",
            )
        )
    return {
        "displayName": p.display_name,
        "gridLayout": {"columns": "1", "widgets": widgets},
    }


def _alert_filter(p: CreateAlert, ctx: RunContext) -> tuple[str, str, str]:
    """Return (filter, aligner, alignment_period) for the first supplied resource."""
    if p.bucket:
        return (
            (
                f'metric.type="{METRIC_BUCKET_OBJECTS}" AND '
                f'resource.type="gcs_bucket" AND '
                f'resource.labels.bucket_name="{p.bucket}"'
            ),
            "ALIGN_MEAN",
            "300s",
        )
    if p.topic:
        return (
            (
                f'metric.type="{METRIC_PUBSUB_PUBLISH_REQUESTS}" AND '
                f'resource.type="pubsub_topic" AND '
                f'resource.labels.topic_id="{p.topic}"'
            ),
            "ALIGN_DELTA",
            "60s",
        )
    if p.firestore_database:
        return (
            (
                f'metric.type="{METRIC_FIRESTORE_WRITES}" AND '
                f'resource.type="firestore.googleapis.com/Database" AND '
                f'resource.labels.database_id="{p.firestore_database}"'
            ),
            "ALIGN_DELTA",
            "60s",
        )
    region = p.cloud_run_region or ctx.region
    return (
        (
            f'metric.type="{METRIC_CLOUD_RUN_REQUESTS}" AND '
            f'resource.type="cloud_run_revision" AND '
            f'resource.labels.service_name="{p.cloud_run_service}" AND '
            f'resource.labels.location="{region}"'
        ),
        "ALIGN_DELTA",
        "60s",
    )


def build_alert_policy(p: CreateAlert, ctx: RunContext) -> dict[str, Any]:
    filt, aligner, period = _alert_filter(p, ctx)
    comparison = p.comparison if p.comparison in ("COMPARISON_GT", "COMPARISON_LT") else ""
    if not comparison:
        raise ValidationError(f"invalid comparison: {p.comparison!r}")
    if p.duration_seconds < 0 or p.duration_seconds % 60 != 0:
        raise ValidationError(
            f"duration_seconds must be a multiple of 60: {p.duration_seconds!r}"
        )
    if not _DURATION_OK.fullmatch(str(int(p.duration_seconds))):
        raise ValidationError(f"invalid duration_seconds: {p.duration_seconds!r}")
    return {
        "displayName": p.display_name,
        "combiner": "OR",
        "conditions": [
            {
                "displayName": f"{p.display_name} threshold",
                "conditionThreshold": {
                    "filter": filt,
                    "aggregations": [
                        {
                            "alignmentPeriod": period,
                            "perSeriesAligner": aligner,
                            "crossSeriesReducer": "REDUCE_SUM",
                        }
                    ],
                    "comparison": comparison,
                    "thresholdValue": p.threshold_value,
                    "duration": f"{int(p.duration_seconds)}s",
                    "trigger": {"count": 1},
                },
            }
        ],
    }


def _parse_json_list(stdout: str) -> list[dict[str, Any]]:
    text = (stdout or "").strip()
    if not text:
        return []
    data = json.loads(text)
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        return [data]
    raise ValueError("expected a JSON list")


def _resource_name(stdout: str) -> str:
    text = (stdout or "").strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text.splitlines()[-1][:200]
    if isinstance(data, dict):
        return str(data.get("name") or "")
    return ""


def _write_temp_json(payload: dict[str, Any]) -> str:
    fd, path = tempfile.mkstemp(prefix="monitoring-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
    except Exception:
        os.unlink(path)
        raise
    return path


def _find_by_display_name(
    items: list[dict[str, Any]], display_name: str
) -> list[dict[str, Any]]:
    return [item for item in items if item.get("displayName") == display_name]


def _failed(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, message.strip()[:500])


_TAKEN = "It already exists. I could not check if it matches the plan."
_LAYOUTS = ("gridLayout", "mosaicLayout", "rowLayout", "columnLayout")


def _best(results: list[ActionResult]) -> ActionResult:
    """Two can share a display name. One that matches the plan is enough."""
    return next((r for r in results if r.ok), results[0])


def _queries(node: Any) -> set[str]:
    """Every metric query in a dashboard, whatever its layout."""
    if isinstance(node, list):
        return set().union(*map(_queries, node))
    if not isinstance(node, dict):
        return set()
    found = {" ".join(node[key].split()) for key in ("filter", "prometheusQuery") if isinstance(node.get(key), str)}
    return found.union(*map(_queries, node.values()))


def _existing_dashboard(p: CreateDashboard, ctx: RunContext, item: dict[str, Any]) -> ActionResult:
    action_name, name = "monitoring.create_dashboard", str(item.get("name") or p.display_name)
    details = {"display_name": p.display_name}
    if not any(key in item for key in _LAYOUTS):
        return ActionResult(action_name, Status.EXISTS_OWNED, name, _TAKEN, details)
    there = _queries(item)
    widgets = build_dashboard(p, ctx)["gridLayout"]["widgets"]
    missing = [w["title"] for w in widgets if not _queries(w) <= there]
    if missing:
        return different(action_name, name, f"it does not show: {', '.join(missing)}", details=details)
    return ActionResult(action_name, Status.EXISTS_OWNED, name, "A dashboard with these charts already exists.", details)


def _existing_alert(display_name: str, policy: dict[str, Any], item: dict[str, Any]) -> ActionResult:
    action_name, name = "monitoring.create_alert", str(item.get("name") or display_name)
    details = {"display_name": display_name}
    if item.get("enabled") is False:
        return different(action_name, name, "this alert is turned off", "Turn it on in Monitoring, or use another name.", details)
    if not item.get("conditions"):
        return ActionResult(action_name, Status.EXISTS_OWNED, name, _TAKEN, details)
    wanted = policy["conditions"][0]["conditionThreshold"]
    now = item["conditions"][0].get("conditionThreshold") or {}
    checks = [
        # Google leaves a zero out.
        ("its number", float(now.get("thresholdValue") or 0), float(wanted["thresholdValue"])),
        ("its comparison", now.get("comparison"), wanted["comparison"]),
        ("its wait", now.get("duration") or "0s", wanted["duration"]),
        ("what it watches", " ".join(str(now.get("filter") or "nothing").split()), wanted["filter"]),
        ("its count of conditions", len(item["conditions"]), 1),
    ]
    return compare(action_name, name, checks, "This alert already exists.", details=details)


@action(
    "monitoring.create_dashboard",
    params=CreateDashboard,
    summary=(
        "Create a Monitoring dashboard for the plan's Storage, Pub/Sub, and "
        "Firestore resources; Cloud Run charts only when a service is named"
    ),
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("monitoring.googleapis.com",),
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/create",
        "https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/list",
        "https://cloud.google.com/monitoring/dashboards/api-examples",
        "https://cloud.google.com/monitoring/api/metrics_gcp",
    ),
)
def create_dashboard(p: CreateDashboard, ctx: RunContext) -> ActionResult:
    _check_display_name(p.display_name)
    _validate_resources(
        p.bucket,
        p.topic,
        p.firestore_database,
        p.cloud_run_service,
        p.cloud_run_region,
        ctx,
    )
    if not _has_chart_target(
        p.bucket, p.topic, p.firestore_database, p.cloud_run_service
    ):
        return _failed(
            "monitoring.create_dashboard",
            p.display_name,
            "dashboard needs at least one real resource: bucket, topic, "
            "firestore_database, or cloud_run_service",
        )

    listed = runner.run_gcloud(
        [
            "monitoring",
            "dashboards",
            "list",
            f"--project={ctx.project}",
            "--quiet",
            "--format=json",
        ]
    )
    if not listed.ok:
        return _failed("monitoring.create_dashboard", p.display_name, listed.stderr)
    try:
        existing = _find_by_display_name(_parse_json_list(listed.stdout), p.display_name)
    except (ValueError, json.JSONDecodeError) as exc:
        return _failed(
            "monitoring.create_dashboard",
            p.display_name,
            f"could not parse dashboard list: {exc}",
        )
    if existing:
        return _best([_existing_dashboard(p, ctx, item) for item in existing])

    path = _write_temp_json(build_dashboard(p, ctx))
    try:
        created = runner.run_gcloud(
            [
                "monitoring",
                "dashboards",
                "create",
                f"--config-from-file={path}",
                f"--project={ctx.project}",
                "--quiet",
                "--format=json",
            ]
        )
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if created.ok:
        name = _resource_name(created.stdout) or p.display_name
        return ActionResult(
            "monitoring.create_dashboard",
            Status.CREATED,
            name,
            details={"display_name": p.display_name},
        )
    if "ALREADY_EXISTS" in created.stderr:
        return ActionResult(
            "monitoring.create_dashboard", Status.EXISTS_OWNED, p.display_name, _TAKEN
        )
    return _failed("monitoring.create_dashboard", p.display_name, created.stderr)


@action(
    "monitoring.create_alert",
    params=CreateAlert,
    summary=(
        "Create a threshold alert on a plan resource metric; skip if a policy "
        "with the same display name already exists"
    ),
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("monitoring.googleapis.com",),
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/monitoring/policies/create",
        "https://cloud.google.com/sdk/gcloud/reference/monitoring/policies/list",
        "https://cloud.google.com/monitoring/alerts/using-alerting-api",
        "https://cloud.google.com/monitoring/api/metrics_gcp",
    ),
)
def create_alert(p: CreateAlert, ctx: RunContext) -> ActionResult:
    _check_display_name(p.display_name)
    _validate_resources(
        p.bucket,
        p.topic,
        p.firestore_database,
        p.cloud_run_service,
        p.cloud_run_region,
        ctx,
    )
    if not _has_chart_target(
        p.bucket, p.topic, p.firestore_database, p.cloud_run_service
    ):
        return _failed(
            "monitoring.create_alert",
            p.display_name,
            "alert needs at least one real resource: bucket, topic, "
            "firestore_database, or cloud_run_service",
        )
    try:
        policy = build_alert_policy(p, ctx)
    except ValidationError as exc:
        return _failed("monitoring.create_alert", p.display_name, str(exc))

    listed = runner.run_gcloud(
        [
            "monitoring",
            "policies",
            "list",
            f"--project={ctx.project}",
            "--quiet",
            "--format=json",
        ]
    )
    if _no_alerts(listed):
        return ActionResult("monitoring.create_alert", Status.NOT_SUPPORTED, p.display_name, alerts_problem())
    if not listed.ok:
        return _failed("monitoring.create_alert", p.display_name, listed.stderr)
    try:
        existing = _find_by_display_name(_parse_json_list(listed.stdout), p.display_name)
    except (ValueError, json.JSONDecodeError) as exc:
        return _failed(
            "monitoring.create_alert",
            p.display_name,
            f"could not parse policy list: {exc}",
        )
    if existing:
        return _best([_existing_alert(p.display_name, policy, item) for item in existing])

    path = _write_temp_json(policy)
    try:
        created = runner.run_gcloud(
            [
                "monitoring",
                "policies",
                "create",
                f"--policy-from-file={path}",
                f"--project={ctx.project}",
                "--quiet",
                "--format=json",
            ]
        )
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if created.ok:
        name = _resource_name(created.stdout) or p.display_name
        return ActionResult(
            "monitoring.create_alert",
            Status.CREATED,
            name,
            details={"display_name": p.display_name},
        )
    if "ALREADY_EXISTS" in created.stderr:
        return ActionResult(
            "monitoring.create_alert", Status.EXISTS_OWNED, p.display_name, _TAKEN
        )
    return _failed("monitoring.create_alert", p.display_name, created.stderr)


def _delete_target_id(p: DeleteDashboard, ctx: RunContext) -> tuple[Optional[str], str]:
    """Return (dashboard id or None if missing, error message)."""
    if p.dashboard_id:
        return _check_dashboard_id(p.dashboard_id, ctx.project), ""
    if not p.display_name:
        raise ValidationError("delete_dashboard needs display_name or dashboard_id")
    _check_display_name(p.display_name)
    listed = runner.run_gcloud(
        [
            "monitoring",
            "dashboards",
            "list",
            f"--project={ctx.project}",
            "--quiet",
            "--format=json",
        ]
    )
    if not listed.ok:
        return None, listed.stderr.strip()[:500] or "dashboard list failed"
    try:
        matches = _find_by_display_name(_parse_json_list(listed.stdout), p.display_name)
    except (ValueError, json.JSONDecodeError) as exc:
        return None, f"could not parse dashboard list: {exc}"
    if not matches:
        return "", ""
    if len(matches) > 1:
        return None, "multiple dashboards share this display name; pass dashboard_id"
    name = str(matches[0].get("name") or "")
    if not name:
        return None, "listed dashboard is missing a resource name"
    return _check_dashboard_id(name, ctx.project), ""


@action(
    "monitoring.delete_dashboard",
    params=DeleteDashboard,
    summary="Delete a Monitoring dashboard by display name or dashboard id",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("monitoring.googleapis.com",),
    destructive=True,
    creates=False,
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/delete",
        "https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/list",
    ),
)
def delete_dashboard(p: DeleteDashboard, ctx: RunContext) -> ActionResult:
    validate.check("project", ctx.project)
    resource = p.dashboard_id or p.display_name
    dashboard_id, err = _delete_target_id(p, ctx)
    if err:
        return _failed("monitoring.delete_dashboard", resource, err)
    if dashboard_id == "":
        return ActionResult(
            "monitoring.delete_dashboard",
            Status.OK,
            p.display_name,
            "dashboard already absent",
        )

    deleted = runner.run_gcloud(
        [
            "monitoring",
            "dashboards",
            "delete",
            dashboard_id,
            f"--project={ctx.project}",
            "--quiet",
        ]
    )
    if deleted.ok:
        return ActionResult(
            "monitoring.delete_dashboard", Status.DELETED, dashboard_id
        )
    stderr = deleted.stderr
    if google_errors.not_found(deleted):
        return ActionResult(
            "monitoring.delete_dashboard",
            Status.OK,
            dashboard_id,
            "dashboard already absent",
        )
    return _failed("monitoring.delete_dashboard", dashboard_id, stderr)


@action(
    "monitoring.delete_alert",
    params=DeleteAlert,
    summary="Delete one alerting policy by its id",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("monitoring.googleapis.com",),
    destructive=True,
    creates=False,
    docs=("https://cloud.google.com/sdk/gcloud/reference/monitoring/policies/delete",),
)
def delete_alert(p: DeleteAlert, ctx: RunContext) -> ActionResult:
    action_name = "monitoring.delete_alert"
    project = validate.check("project", ctx.project)
    if not re.fullmatch(rf"(?:projects/{re.escape(project)}/alertPolicies/)?[0-9]+", p.policy):
        return _failed(action_name, p.policy, f"not the id of an alert in project {project}: {p.policy!r}")
    deleted = runner.run_gcloud(["monitoring", "policies", "delete", p.policy, f"--project={project}", "--quiet"])
    if deleted.ok:
        return ActionResult(action_name, Status.DELETED, p.policy)
    if google_errors.not_found(deleted):
        return ActionResult(action_name, Status.DELETED, p.policy, "alert already absent")
    if _no_alerts(deleted):
        return ActionResult(action_name, Status.NOT_SUPPORTED, p.policy, alerts_problem())
    return _failed(action_name, p.policy, deleted.stderr)
