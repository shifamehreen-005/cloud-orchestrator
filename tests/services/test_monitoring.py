"""Offline tests for the Cloud Monitoring service plugin."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestrator_core import runner
from orchestrator_core.registry import RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.services import monitoring
from orchestrator_core.testing import fake_runner
from orchestrator_core.validate import ValidationError

PROJECT = "my-demo-project"
CTX = RunContext(project=PROJECT, region="us-central1")
DASHBOARD = {
    "display_name": "dorm-overview",
    "bucket": "demo-uploads",
    "topic": "LostFound",
    "firestore_database": "(default)",
}
ALERT = {
    "display_name": "dorm-writes",
    "firestore_database": "(default)",
    "threshold_value": 100,
    "duration_seconds": 300,
}


def _spy_files(fr):
    captured: dict[str, dict] = {}
    original = fr.__call__

    def spy(args, stdin, timeout, env):
        for arg in args:
            if arg.startswith("--config-from-file="):
                path = arg.split("=", 1)[1]
                captured["dashboard"] = json.loads(Path(path).read_text(encoding="utf-8"))
            if arg.startswith("--policy-from-file="):
                path = arg.split("=", 1)[1]
                captured["policy"] = json.loads(Path(path).read_text(encoding="utf-8"))
        return original(args, stdin, timeout, env)

    runner.set_backend(spy)
    return captured


def _queries(dashboard: dict) -> list[str]:
    out = []
    for widget in dashboard["gridLayout"]["widgets"]:
        query = widget["xyChart"]["dataSets"][0]["timeSeriesQuery"]
        if "prometheusQuery" in query:
            out.append(query["prometheusQuery"])
        else:
            out.append(query["timeSeriesFilter"]["filter"])
    return out


def test_actions_are_registered_offline_tested():
    for name in (
        "monitoring.create_dashboard",
        "monitoring.create_alert",
        "monitoring.delete_dashboard",
    ):
        spec = get(name)
        assert spec is not None
        assert spec.maturity.value == "offline_tested"
        assert spec.cost.value == "free"
        assert "monitoring.googleapis.com" in spec.apis
    assert get("monitoring.delete_dashboard").destructive is True


def test_create_dashboard_success_charts_real_resources_and_skips_cloud_run():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "monitoring",
            "dashboards",
            "list",
            stdout="[]",
        )
        fr.on(
            "gcloud",
            "monitoring",
            "dashboards",
            "create",
            stdout=json.dumps(
                {"name": "projects/my-demo-project/dashboards/abc", "displayName": "dorm-overview"}
            ),
        )
        captured = _spy_files(fr)
        result = monitoring.create_dashboard(monitoring.CreateDashboard(**DASHBOARD), CTX)

    assert result.status == Status.CREATED
    assert result.resource == "projects/my-demo-project/dashboards/abc"
    filters = _queries(captured["dashboard"])
    joined = " ".join(filters)
    assert monitoring.METRIC_BUCKET_OBJECTS in joined
    assert monitoring.METRIC_PUBSUB_MESSAGE_COUNT in joined
    assert monitoring.METRIC_FIRESTORE_WRITES in joined
    assert 'resource.labels.bucket_name="demo-uploads"' in joined
    assert 'resource.labels.database_id="(default)"' in joined
    assert "run.googleapis.com" not in joined
    assert captured["dashboard"]["displayName"] == "dorm-overview"
    create_cmd = [c for c in fr.commands if c[1:4] == ["monitoring", "dashboards", "create"]][0]
    assert create_cmd[0] == "gcloud"
    assert create_cmd[1:4] == ["monitoring", "dashboards", "create"]
    assert create_cmd[4].startswith("--config-from-file=")
    assert create_cmd[5:] == [f"--project={PROJECT}", "--quiet", "--format=json"]
    list_cmd = fr.commands[0]
    assert list_cmd == [
        "gcloud",
        "monitoring",
        "dashboards",
        "list",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]
    assert all("services" not in cmd for cmd in fr.commands)


def test_create_dashboard_adds_cloud_run_chart_only_when_service_given():
    params = dict(DASHBOARD, cloud_run_service="hello-api")
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "monitoring", "dashboards", "list", stdout="[]")
        fr.on(
            "gcloud",
            "monitoring",
            "dashboards",
            "create",
            stdout=json.dumps({"name": "projects/my-demo-project/dashboards/xyz"}),
        )
        captured = _spy_files(fr)
        result = monitoring.create_dashboard(monitoring.CreateDashboard(**params), CTX)
    assert result.status == Status.CREATED
    joined = " ".join(_queries(captured["dashboard"]))
    assert monitoring.METRIC_CLOUD_RUN_REQUESTS in joined
    assert 'resource.labels.service_name="hello-api"' in joined


def test_create_dashboard_already_exists_skips_create():
    existing = [
        {
            "name": "projects/my-demo-project/dashboards/abc",
            "displayName": "dorm-overview",
        }
    ]
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "monitoring",
            "dashboards",
            "list",
            stdout=json.dumps(existing),
        )
        result = monitoring.create_dashboard(monitoring.CreateDashboard(**DASHBOARD), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert result.resource == "projects/my-demo-project/dashboards/abc"
    assert all(cmd[3] != "create" for cmd in fr.commands)


def test_create_dashboard_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "monitoring", "dashboards", "list", stdout="[]")
        fr.on(
            "gcloud",
            "monitoring",
            "dashboards",
            "create",
            returncode=1,
            stderr="PERMISSION_DENIED: monitoring.dashboards.create",
        )
        result = monitoring.create_dashboard(monitoring.CreateDashboard(**DASHBOARD), CTX)
    assert result.status == Status.FAILED
    assert "PERMISSION_DENIED" in result.message


def test_create_dashboard_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        with pytest.raises(ValidationError):
            monitoring.create_dashboard(
                monitoring.CreateDashboard(
                    display_name="dorm-overview",
                    bucket="--evil",
                ),
                CTX,
            )
        with pytest.raises(ValidationError):
            monitoring.create_dashboard(
                monitoring.CreateDashboard(
                    display_name="--flag",
                    bucket="demo-uploads",
                ),
                CTX,
            )
    assert fr.commands == []


def test_create_dashboard_requires_a_real_resource():
    with fake_runner(strict=True) as fr:
        result = monitoring.create_dashboard(
            monitoring.CreateDashboard(display_name="empty-dash"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "real resource" in result.message
    assert fr.commands == []


def test_create_alert_success_and_exact_commands():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "monitoring", "policies", "list", stdout="[]")
        fr.on(
            "gcloud",
            "monitoring",
            "policies",
            "create",
            stdout=json.dumps(
                {"name": "projects/my-demo-project/alertPolicies/99"}
            ),
        )
        captured = _spy_files(fr)
        result = monitoring.create_alert(monitoring.CreateAlert(**ALERT), CTX)
    assert result.status == Status.CREATED
    assert result.resource == "projects/my-demo-project/alertPolicies/99"
    policy = captured["policy"]
    assert policy["displayName"] == "dorm-writes"
    cond = policy["conditions"][0]["conditionThreshold"]
    assert monitoring.METRIC_FIRESTORE_WRITES in cond["filter"]
    assert cond["comparison"] == "COMPARISON_GT"
    assert cond["duration"] == "300s"
    assert "notificationChannels" not in policy
    assert fr.commands[0] == [
        "gcloud",
        "monitoring",
        "policies",
        "list",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]
    create_cmd = fr.commands[1]
    assert create_cmd[0:4] == ["gcloud", "monitoring", "policies", "create"]
    assert create_cmd[4].startswith("--policy-from-file=")
    assert create_cmd[5:] == [f"--project={PROJECT}", "--quiet", "--format=json"]
    assert all("alpha" not in cmd and "beta" not in cmd for cmd in fr.commands)


def test_create_alert_topic_uses_publish_request_metric():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "monitoring", "policies", "list", stdout="[]")
        fr.on(
            "gcloud",
            "monitoring",
            "policies",
            "create",
            stdout=json.dumps({"name": "projects/my-demo-project/alertPolicies/7"}),
        )
        captured = _spy_files(fr)
        result = monitoring.create_alert(
            monitoring.CreateAlert(display_name="topic-alert", topic="LostFound"),
            CTX,
        )
    assert result.status == Status.CREATED
    filt = captured["policy"]["conditions"][0]["conditionThreshold"]["filter"]
    assert monitoring.METRIC_PUBSUB_PUBLISH_REQUESTS in filt
    assert 'resource.labels.topic_id="LostFound"' in filt
    assert "ALIGN_COUNT" not in json.dumps(captured["policy"])


def test_create_alert_already_exists():
    existing = [
        {
            "name": "projects/my-demo-project/alertPolicies/99",
            "displayName": "dorm-writes",
        }
    ]
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "monitoring", "policies", "list", stdout=json.dumps(existing))
        result = monitoring.create_alert(monitoring.CreateAlert(**ALERT), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert all(cmd[3] != "create" for cmd in fr.commands)


def test_create_alert_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "monitoring", "policies", "list", stdout="[]")
        fr.on(
            "gcloud",
            "monitoring",
            "policies",
            "create",
            returncode=1,
            stderr="INVALID_ARGUMENT: bad filter",
        )
        result = monitoring.create_alert(monitoring.CreateAlert(**ALERT), CTX)
    assert result.status == Status.FAILED
    assert "INVALID_ARGUMENT" in result.message


def test_create_alert_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        with pytest.raises(ValidationError):
            monitoring.create_alert(
                monitoring.CreateAlert(display_name="ok-alert", topic="googtopic"),
                CTX,
            )
        with pytest.raises(ValidationError):
            monitoring.create_alert(
                monitoring.CreateAlert(display_name="bad;name", bucket="demo-uploads"),
                CTX,
            )
    assert fr.commands == []


def test_delete_dashboard_success_by_display_name():
    existing = [
        {
            "name": "projects/my-demo-project/dashboards/abc-123",
            "displayName": "dorm-overview",
        }
    ]
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "monitoring",
            "dashboards",
            "list",
            stdout=json.dumps(existing),
        )
        fr.on("gcloud", "monitoring", "dashboards", "delete")
        result = monitoring.delete_dashboard(
            monitoring.DeleteDashboard(display_name="dorm-overview"),
            CTX,
        )
    assert result.status == Status.DELETED
    assert result.resource == "abc-123"
    assert fr.commands[0] == [
        "gcloud",
        "monitoring",
        "dashboards",
        "list",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]
    assert fr.commands[1] == [
        "gcloud",
        "monitoring",
        "dashboards",
        "delete",
        "abc-123",
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_delete_dashboard_already_absent_is_ok():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "monitoring", "dashboards", "list", stdout="[]")
        result = monitoring.delete_dashboard(
            monitoring.DeleteDashboard(display_name="dorm-overview"),
            CTX,
        )
    assert result.status == Status.OK
    assert all(cmd[3] != "delete" for cmd in fr.commands)


def test_delete_dashboard_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "monitoring",
            "dashboards",
            "delete",
            returncode=1,
            stderr="PERMISSION_DENIED",
        )
        result = monitoring.delete_dashboard(
            monitoring.DeleteDashboard(dashboard_id="abc-123"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == [
        [
            "gcloud",
            "monitoring",
            "dashboards",
            "delete",
            "abc-123",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_delete_dashboard_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        with pytest.raises(ValidationError):
            monitoring.delete_dashboard(
                monitoring.DeleteDashboard(display_name="--force"),
                CTX,
            )
        with pytest.raises(ValidationError):
            monitoring.delete_dashboard(
                monitoring.DeleteDashboard(dashboard_id="projects/other-proj/dashboards/x"),
                CTX,
            )
    assert fr.commands == []


def test_handlers_never_print(capsys):
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "monitoring", "dashboards", "list", stdout="[]")
        fr.on(
            "gcloud",
            "monitoring",
            "dashboards",
            "create",
            stdout=json.dumps({"name": "projects/my-demo-project/dashboards/abc"}),
        )
        monitoring.create_dashboard(monitoring.CreateDashboard(**DASHBOARD), CTX)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
