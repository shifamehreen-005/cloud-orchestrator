"""Offline tests for the Cloud Logging sink plugin. No real gcloud or Gemini."""

from __future__ import annotations

import json

import pytest

from orchestrator_core.registry import Cost, Maturity, RunContext, discover, get
from orchestrator_core.results import Status
from orchestrator_core.testing import fake_runner

import orchestrator_core.services.logging as logging_plugin
from orchestrator_core.services.logging import CreateSink, DeleteSink, ListSinks


PROJECT = "demo-logging-1"
CTX = RunContext(project=PROJECT)
SINK = "app-errors"
BUCKET = "demo-log-export"
STORAGE_DEST = f"storage.googleapis.com/{BUCKET}"
WRITER = "serviceAccount:service-123@gcp-sa-logging.iam.gserviceaccount.com"

CREATE_CMD = [
    "gcloud",
    "logging",
    "sinks",
    "create",
    SINK,
    STORAGE_DEST,
    f"--project={PROJECT}",
    "--quiet",
    "--format=json",
]
DESCRIBE_CMD = [
    "gcloud",
    "logging",
    "sinks",
    "describe",
    SINK,
    f"--project={PROJECT}",
    "--quiet",
    "--format=json",
]
LIST_CMD = [
    "gcloud",
    "logging",
    "sinks",
    "list",
    f"--project={PROJECT}",
    "--quiet",
    "--format=json",
]
DELETE_CMD = [
    "gcloud",
    "logging",
    "sinks",
    "delete",
    SINK,
    f"--project={PROJECT}",
    "--quiet",
]


def _storage_params(**overrides) -> CreateSink:
    data = {"sink": SINK, "dest_type": "storage", "dest_id": BUCKET}
    data.update(overrides)
    return CreateSink(**data)


def _sink_json(**overrides) -> str:
    payload = {
        "name": SINK,
        "destination": STORAGE_DEST,
        "filter": "",
        "writerIdentity": WRITER,
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_actions_register_from_discover():
    actions = discover()
    for name in ("logging.create_sink", "logging.list_sinks", "logging.delete_sink"):
        assert name in actions
        action = get(name)
        assert action is not None
        assert action.maturity == Maturity.OFFLINE_TESTED
        assert action.cost == Cost.FREE
        assert action.apis == ("logging.googleapis.com",)
        assert action.docs
    assert get("logging.delete_sink").destructive is True
    assert get("logging.list_sinks").creates is False
    assert get("logging.create_sink").creates is True


def test_create_sink_success_exact_command_and_iam_offer():
    with fake_runner(strict=True) as fr:
        fr.on(*CREATE_CMD, stdout=_sink_json())
        fr.on(*DESCRIBE_CMD, stdout=_sink_json())
        result = logging_plugin.create_sink(_storage_params(), CTX)

    assert result.status == Status.CREATED
    assert result.resource == SINK
    assert result.ok
    assert WRITER in result.message
    assert "IAM" in result.message
    assert result.details["iam"]["needed"] is True
    assert "roles/storage.objectCreator" in result.details["iam"]["roles"]
    assert fr.commands == [CREATE_CMD, DESCRIBE_CMD]


def test_create_sink_with_filter_and_description_appends_verified_flags():
    params = _storage_params(log_filter='severity>=ERROR', description="errors to gcs")
    expected = CREATE_CMD + ["--log-filter=severity>=ERROR", "--description=errors to gcs"]
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "logging", "sinks", "create", stdout=_sink_json())
        fr.on("gcloud", "logging", "sinks", "describe", stdout=_sink_json())
        result = logging_plugin.create_sink(params, CTX)

    assert result.status == Status.CREATED
    assert fr.commands[0] == expected


def test_create_sink_already_exists_same_destination():
    with fake_runner(strict=True) as fr:
        fr.on(*CREATE_CMD, returncode=1, stderr="ERROR: (gcloud.logging.sinks.create) ALREADY_EXISTS: sink exists")
        fr.on(*DESCRIBE_CMD, stdout=_sink_json())
        result = logging_plugin.create_sink(_storage_params(), CTX)

    assert result.status == Status.EXISTS_OWNED
    assert result.ok
    assert fr.commands == [CREATE_CMD, DESCRIBE_CMD]


def test_create_sink_already_exists_different_destination_fails():
    with fake_runner(strict=True) as fr:
        fr.on(*CREATE_CMD, returncode=1, stderr="already exists")
        fr.on(*DESCRIBE_CMD, stdout=_sink_json(destination="storage.googleapis.com/other-bucket"))
        result = logging_plugin.create_sink(_storage_params(), CTX)

    assert result.status == Status.FAILED
    assert "already there, but different" in result.message
    assert "other-bucket" in result.message


def test_create_sink_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*CREATE_CMD, returncode=1, stderr="ERROR: destination bucket does not exist")
        fr.on(*DESCRIBE_CMD, returncode=1, stderr="ERROR: (gcloud.logging.sinks.describe) NOT_FOUND")
        result = logging_plugin.create_sink(_storage_params(), CTX)

    assert result.status == Status.FAILED
    assert "destination bucket does not exist" in result.message
    assert fr.commands == [CREATE_CMD, DESCRIBE_CMD]


@pytest.mark.parametrize(
    "bad_sink",
    ["", "-sink", "--quiet", "bad name", "sink/name", "goog" + ("x" * 200), "_Default"],
)
def test_create_sink_rejects_bad_name_without_calling_gcloud(bad_sink):
    with fake_runner(strict=True) as fr:
        result = logging_plugin.create_sink(_storage_params(sink=bad_sink), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_sink_rejects_bad_bucket_without_calling_gcloud():
    with fake_runner(strict=True) as fr:
        result = logging_plugin.create_sink(_storage_params(dest_id="BAD_BUCKET"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_sink_bigquery_partitioned_tables_command():
    params = CreateSink(
        sink="bq-sink",
        dest_type="bigquery",
        dest_id="app_logs",
        use_partitioned_tables=True,
    )
    dest = f"bigquery.googleapis.com/projects/{PROJECT}/datasets/app_logs"
    create_cmd = [
        "gcloud",
        "logging",
        "sinks",
        "create",
        "bq-sink",
        dest,
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
        "--use-partitioned-tables",
    ]
    describe_cmd = [
        "gcloud",
        "logging",
        "sinks",
        "describe",
        "bq-sink",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]
    info = json.dumps({"name": "bq-sink", "destination": dest, "writerIdentity": WRITER})
    with fake_runner(strict=True) as fr:
        fr.on(*create_cmd, stdout=info)
        fr.on(*describe_cmd, stdout=info)
        result = logging_plugin.create_sink(params, CTX)

    assert result.status == Status.CREATED
    assert fr.commands == [create_cmd, describe_cmd]
    assert "roles/bigquery.dataEditor" in result.details["iam"]["roles"]


def test_create_sink_pubsub_and_project_destinations():
    pubsub = CreateSink(sink="ps-sink", dest_type="pubsub", dest_id="AppErrors")
    dest = f"pubsub.googleapis.com/projects/{PROJECT}/topics/AppErrors"
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "logging",
            "sinks",
            "create",
            "ps-sink",
            dest,
            stdout=json.dumps({"name": "ps-sink", "destination": dest, "writerIdentity": WRITER}),
        )
        fr.on(
            "gcloud",
            "logging",
            "sinks",
            "describe",
            "ps-sink",
            stdout=json.dumps({"name": "ps-sink", "destination": dest, "writerIdentity": WRITER}),
        )
        result = logging_plugin.create_sink(pubsub, CTX)
    assert result.status == Status.CREATED
    assert "roles/pubsub.publisher" in result.details["iam"]["roles"]

    project_dest = CreateSink(sink="proj-sink", dest_type="project", dest_project="other-logging-2")
    dest = "logging.googleapis.com/projects/other-logging-2"
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "logging",
            "sinks",
            "create",
            "proj-sink",
            dest,
            stdout=json.dumps({"name": "proj-sink", "destination": dest, "writerIdentity": WRITER}),
        )
        fr.on(
            "gcloud",
            "logging",
            "sinks",
            "describe",
            "proj-sink",
            stdout=json.dumps({"name": "proj-sink", "destination": dest, "writerIdentity": WRITER}),
        )
        result = logging_plugin.create_sink(project_dest, CTX)
    assert result.status == Status.CREATED
    assert result.details["iam"]["dest_project"] == "other-logging-2"


def test_create_sink_cross_project_log_bucket_offers_iam():
    params = CreateSink(
        sink="remote-bucket-sink",
        dest_type="logging_bucket",
        dest_id="central-logs",
        dest_project="other-logging-2",
        dest_location="global",
    )
    dest = "logging.googleapis.com/projects/other-logging-2/locations/global/buckets/central-logs"
    info = json.dumps({"name": "remote-bucket-sink", "destination": dest, "writerIdentity": WRITER})
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "logging", "sinks", "create", "remote-bucket-sink", dest, stdout=info)
        fr.on("gcloud", "logging", "sinks", "describe", "remote-bucket-sink", stdout=info)
        result = logging_plugin.create_sink(params, CTX)

    assert result.status == Status.CREATED
    assert result.details["iam"]["needed"] is True
    assert "roles/logging.bucketWriter" in result.details["iam"]["roles"]


def test_create_sink_same_project_log_bucket_skips_iam_when_no_writer():
    params = CreateSink(sink="local-bucket-sink", dest_type="logging_bucket", dest_id="_Default")
    dest = f"logging.googleapis.com/projects/{PROJECT}/locations/global/buckets/_Default"
    info = json.dumps({"name": "local-bucket-sink", "destination": dest})
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "logging", "sinks", "create", "local-bucket-sink", dest, stdout=info)
        fr.on("gcloud", "logging", "sinks", "describe", "local-bucket-sink", stdout=info)
        result = logging_plugin.create_sink(params, CTX)

    assert result.status == Status.CREATED
    assert result.details["iam"]["needed"] is False
    assert "no extra" in result.message


def test_list_sinks_success_exact_command():
    stdout = json.dumps(
        [
            {"name": SINK, "destination": STORAGE_DEST, "filter": "", "writerIdentity": WRITER},
            {"name": "_Default", "destination": f"logging.googleapis.com/projects/{PROJECT}/locations/global/buckets/_Default"},
        ]
    )
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, stdout=stdout)
        result = logging_plugin.list_sinks(ListSinks(), CTX)

    assert result.status == Status.OK
    assert result.ok
    assert result.details["count"] == 2
    assert result.details["sinks"][0]["name"] == SINK
    assert WRITER in result.message
    assert fr.commands == [LIST_CMD]


def test_list_sinks_empty_and_invalid_json_and_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, stdout="[]")
        empty = logging_plugin.list_sinks(ListSinks(), CTX)
    assert empty.status == Status.OK
    assert empty.details["count"] == 0

    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, stdout="not-json")
        bad = logging_plugin.list_sinks(ListSinks(), CTX)
    assert bad.status == Status.FAILED

    with fake_runner(strict=True) as fr:
        fr.on(*LIST_CMD, returncode=1, stderr="ERROR: permission denied")
        failed = logging_plugin.list_sinks(ListSinks(), CTX)
    assert failed.status == Status.FAILED
    assert "permission denied" in failed.message


def test_list_sinks_rejects_bad_project_without_calling_gcloud():
    with fake_runner(strict=True) as fr:
        result = logging_plugin.list_sinks(ListSinks(), RunContext(project="BAD"))
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_delete_sink_success_exact_command():
    with fake_runner(strict=True) as fr:
        fr.on(*DELETE_CMD, returncode=0)
        result = logging_plugin.delete_sink(DeleteSink(sink=SINK), CTX)

    assert result.status == Status.DELETED
    assert result.ok
    assert fr.commands == [DELETE_CMD]


def test_delete_sink_already_absent_is_idempotent():
    with fake_runner(strict=True) as fr:
        fr.on(*DELETE_CMD, returncode=1, stderr="ERROR: (gcloud.logging.sinks.delete) NOT_FOUND: sink not found")
        fr.on(*DESCRIBE_CMD, returncode=1, stderr="ERROR: NOT_FOUND: sink not found")
        result = logging_plugin.delete_sink(DeleteSink(sink=SINK), CTX)

    assert result.status == Status.DELETED
    assert "already absent" in result.message
    assert fr.commands == [DELETE_CMD, DESCRIBE_CMD]


def test_delete_sink_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*DELETE_CMD, returncode=1, stderr="ERROR: permission denied")
        fr.on(*DESCRIBE_CMD, stdout=_sink_json())
        result = logging_plugin.delete_sink(DeleteSink(sink=SINK), CTX)

    assert result.status == Status.FAILED
    assert "permission denied" in result.message


@pytest.mark.parametrize("bad_sink", ["", "--all", "sink with space", "_Required"])
def test_delete_sink_rejects_bad_name_without_calling_gcloud(bad_sink):
    with fake_runner(strict=True) as fr:
        result = logging_plugin.delete_sink(DeleteSink(sink=bad_sink), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_sink_rejects_partitioned_tables_on_non_bigquery():
    with fake_runner(strict=True) as fr:
        result = logging_plugin.create_sink(_storage_params(use_partitioned_tables=True), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []
