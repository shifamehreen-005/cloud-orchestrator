"""Offline tests for the BigQuery plugin. Never calls real Google Cloud."""

from __future__ import annotations

import hashlib
import json

import pytest

from orchestrator_core.registry import Cost, Maturity, RunContext, discover, get
from orchestrator_core.results import Status
from orchestrator_core.services.bigquery import (
    CreateDataset,
    CreateTable,
    DeleteDataset,
    ExportTableGcs,
    InsertJson,
    create_dataset,
    create_table,
    delete_dataset,
    export_table_gcs,
    insert_json,
)
from orchestrator_core.testing import fake_runner

CTX = RunContext(project="demo-proj1", region="us-central1")
DATASET = "analytics"
TABLE = "events"
SCHEMA = "id:STRING,n:INTEGER"
ROWS = [{"id": "a", "n": 1}, {"id": "b", "n": 2}]
GCS = "gs://demo-bucket1/exports/events.csv"


def _payload(rows=ROWS) -> str:
    lines = [json.dumps(row, separators=(",", ":"), sort_keys=True) for row in rows]
    return "\n".join(lines) + "\n"


def _insert_id(rows=ROWS) -> str:
    return hashlib.sha256(_payload(rows).encode()).hexdigest()[:32]


@pytest.fixture(autouse=True)
def _register():
    discover()


def test_actions_registered_offline_tested_and_never_stable():
    names = [
        "bigquery.create_dataset",
        "bigquery.create_table",
        "bigquery.insert_json",
        "bigquery.export_table_gcs",
        "bigquery.delete_dataset",
    ]
    for name in names:
        act = get(name)
        assert act is not None, name
        assert act.maturity == Maturity.OFFLINE_TESTED
        assert act.maturity != Maturity.STABLE
        assert act.cost == Cost.LOW
        assert "bigquery.googleapis.com" in act.apis
        assert act.docs
    assert get("bigquery.delete_dataset").destructive is True
    assert get("bigquery.create_dataset").creates is True
    assert get("bigquery.insert_json").creates is False


def test_create_dataset_success_and_exact_command():
    with fake_runner() as fr:
        result = create_dataset(CreateDataset(dataset=DATASET), CTX)
    assert result.status == Status.CREATED
    assert result.resource == "demo-proj1:analytics"
    assert fr.commands == [
        [
            "bq",
            "--project_id=demo-proj1",
            "--quiet",
            "--headless",
            "--location=us-central1",
            "mk",
            "--dataset",
            "demo-proj1:analytics",
        ]
    ]


def test_create_dataset_uses_explicit_location_lowercased():
    with fake_runner() as fr:
        result = create_dataset(CreateDataset(dataset=DATASET, location="US"), CTX)
    assert result.status == Status.CREATED
    assert "--location=us" in fr.commands[0]


def test_create_dataset_already_exists_is_exists_owned():
    with fake_runner() as fr:
        fr.on(
            "bq",
            "--project_id=demo-proj1",
            "--quiet",
            "--headless",
            "--location=us-central1",
            "mk",
            returncode=1,
            stderr="BigQuery error in mk operation: Already Exists: Dataset demo-proj1:analytics",
        )
        fr.on(
            "bq",
            "--project_id=demo-proj1",
            "--quiet",
            "--headless",
            "--format=json",
            "show",
            "--dataset",
            returncode=0,
            stdout='{"id":"demo-proj1:analytics"}',
        )
        result = create_dataset(CreateDataset(dataset=DATASET), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands[1] == [
        "bq",
        "--project_id=demo-proj1",
        "--quiet",
        "--headless",
        "--format=json",
        "show",
        "--dataset",
        "demo-proj1:analytics",
    ]


def test_create_dataset_already_exists_but_show_fails_is_failed():
    with fake_runner() as fr:
        fr.on("bq", "--project_id=demo-proj1", "--quiet", "--headless", "--location=us-central1", "mk",
              returncode=1, stderr="Already Exists: Dataset demo-proj1:analytics")
        fr.on("bq", "--project_id=demo-proj1", "--quiet", "--headless", "--format=json", "show",
              returncode=1, stderr="Not found: Dataset demo-proj1:analytics")
        result = create_dataset(CreateDataset(dataset=DATASET), CTX)
    assert result.status == Status.FAILED


def test_create_dataset_failure():
    with fake_runner() as fr:
        fr.on("bq", returncode=1, stderr="Access Denied: Project demo-proj1")
        result = create_dataset(CreateDataset(dataset=DATASET), CTX)
    assert result.status == Status.FAILED
    assert "Access Denied" in result.message


@pytest.mark.parametrize("bad", ["bad-name", "has space", "--flag", "semi;colon", ""])
def test_create_dataset_rejects_bad_name(bad):
    with fake_runner() as fr:
        result = create_dataset(CreateDataset(dataset=bad), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_table_success_and_exact_command():
    with fake_runner() as fr:
        result = create_table(CreateTable(dataset=DATASET, table=TABLE, schema=SCHEMA), CTX)
    assert result.status == Status.CREATED
    assert result.resource == "demo-proj1:analytics.events"
    assert fr.commands == [
        [
            "bq",
            "--project_id=demo-proj1",
            "--quiet",
            "--headless",
            "mk",
            "--table",
            f"--schema={SCHEMA}",
            "demo-proj1:analytics.events",
        ]
    ]


def test_create_table_already_exists_is_exists_owned():
    with fake_runner() as fr:
        fr.on("bq", "--project_id=demo-proj1", "--quiet", "--headless", "mk",
              returncode=1, stderr="Already Exists: Table demo-proj1:analytics.events")
        fr.on("bq", "--project_id=demo-proj1", "--quiet", "--headless", "--format=json", "show",
              returncode=0, stdout='{"id":"events"}')
        result = create_table(CreateTable(dataset=DATASET, table=TABLE, schema=SCHEMA), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands[1][-1] == "demo-proj1:analytics.events"


def test_create_table_failure():
    with fake_runner() as fr:
        fr.on("bq", returncode=1, stderr="Not found: Dataset demo-proj1:analytics")
        result = create_table(CreateTable(dataset=DATASET, table=TABLE, schema=SCHEMA), CTX)
    assert result.status == Status.FAILED
    assert "Not found" in result.message


@pytest.mark.parametrize("bad", ["bad-table", "a.b", "--x"])
def test_create_table_rejects_bad_name(bad):
    with fake_runner() as fr:
        result = create_table(CreateTable(dataset=DATASET, table=bad, schema=SCHEMA), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_table_rejects_bad_schema_and_path():
    with fake_runner() as fr:
        bad = create_table(CreateTable(dataset=DATASET, table=TABLE, schema="id STRING"), CTX)
        path = create_table(CreateTable(dataset=DATASET, table=TABLE, schema="/tmp/schema.json"), CTX)
    assert bad.status == Status.FAILED
    assert path.status == Status.FAILED
    assert fr.commands == []


def test_insert_json_success_exact_command_and_stdin():
    with fake_runner() as fr:
        result = insert_json(InsertJson(dataset=DATASET, table=TABLE, rows=ROWS), CTX)
    assert result.status == Status.OK
    assert result.details["row_count"] == 2
    assert fr.commands == [
        [
            "bq",
            "--project_id=demo-proj1",
            "--quiet",
            "--headless",
            "insert",
            f"--insert_id={_insert_id()}",
            "demo-proj1:analytics.events",
        ]
    ]
    assert fr.calls[0]["stdin"] == _payload()
    assert "DummyPass" not in json.dumps(result.details)


def test_insert_json_rerun_uses_same_insert_id():
    with fake_runner() as fr:
        first = insert_json(InsertJson(dataset=DATASET, table=TABLE, rows=ROWS), CTX)
        second = insert_json(InsertJson(dataset=DATASET, table=TABLE, rows=ROWS), CTX)
    assert first.status == Status.OK
    assert second.status == Status.OK
    assert fr.commands[0] == fr.commands[1]


def test_insert_json_failure_and_stdout_errors():
    with fake_runner() as fr:
        fr.on("bq", returncode=1, stderr="Not found: Table demo-proj1:analytics.events")
        missing = insert_json(InsertJson(dataset=DATASET, table=TABLE, rows=ROWS), CTX)
    assert missing.status == Status.FAILED
    with fake_runner() as fr:
        fr.on("bq", returncode=0, stdout='{"insertErrors":[{"errors":[{"reason":"invalid"}]}]}')
        bad_rows = insert_json(InsertJson(dataset=DATASET, table=TABLE, rows=ROWS), CTX)
    assert bad_rows.status == Status.FAILED


def test_insert_json_rejects_bad_name_and_empty_rows():
    with fake_runner() as fr:
        bad = insert_json(InsertJson(dataset="no-dash", table=TABLE, rows=ROWS), CTX)
        empty = insert_json(InsertJson(dataset=DATASET, table=TABLE, rows=[]), CTX)
    assert bad.status == Status.FAILED
    assert empty.status == Status.FAILED
    assert fr.commands == []


def test_export_table_gcs_success_and_exact_command():
    with fake_runner() as fr:
        result = export_table_gcs(
            ExportTableGcs(dataset=DATASET, table=TABLE, gcs_uri=GCS), CTX
        )
    assert result.status == Status.OK
    assert fr.commands == [
        [
            "bq",
            "--project_id=demo-proj1",
            "--quiet",
            "--headless",
            "extract",
            "--destination_format=CSV",
            "demo-proj1:analytics.events",
            GCS,
        ]
    ]


def test_export_table_gcs_maps_json_alias():
    with fake_runner() as fr:
        result = export_table_gcs(
            ExportTableGcs(dataset=DATASET, table=TABLE, gcs_uri=GCS, export_format="JSON"),
            CTX,
        )
    assert result.status == Status.OK
    assert "--destination_format=NEWLINE_DELIMITED_JSON" in fr.commands[0]


def test_export_table_gcs_rerun_is_ok():
    with fake_runner() as fr:
        first = export_table_gcs(ExportTableGcs(dataset=DATASET, table=TABLE, gcs_uri=GCS), CTX)
        second = export_table_gcs(ExportTableGcs(dataset=DATASET, table=TABLE, gcs_uri=GCS), CTX)
    assert first.status == Status.OK
    assert second.status == Status.OK


def test_export_table_gcs_failure():
    with fake_runner() as fr:
        fr.on("bq", returncode=1, stderr="Not found: Table demo-proj1:analytics.events")
        result = export_table_gcs(ExportTableGcs(dataset=DATASET, table=TABLE, gcs_uri=GCS), CTX)
    assert result.status == Status.FAILED


@pytest.mark.parametrize(
    "uri",
    ["https://example.com/x", "gs://demo-bucket1", "gs://BAD_BUCKET/obj", "gs://demo-bucket1/-flag", "gs://demo-bucket1/../x"],
)
def test_export_table_gcs_rejects_bad_uri(uri):
    with fake_runner() as fr:
        result = export_table_gcs(ExportTableGcs(dataset=DATASET, table=TABLE, gcs_uri=uri), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_export_table_gcs_rejects_bad_table_name():
    with fake_runner() as fr:
        result = export_table_gcs(
            ExportTableGcs(dataset=DATASET, table="bad-name", gcs_uri=GCS), CTX
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_delete_dataset_success_and_exact_command():
    with fake_runner() as fr:
        fr.on("bq", "--project_id=demo-proj1", "--quiet", "--headless", "--format=json", "show",
              returncode=0, stdout="{}")
        result = delete_dataset(DeleteDataset(dataset=DATASET), CTX)
    assert result.status == Status.DELETED
    assert fr.commands[0] == [
        "bq",
        "--project_id=demo-proj1",
        "--quiet",
        "--headless",
        "--format=json",
        "show",
        "--dataset",
        "demo-proj1:analytics",
    ]
    assert fr.commands[1] == [
        "bq",
        "--project_id=demo-proj1",
        "--quiet",
        "--headless",
        "rm",
        "--dataset",
        "--force",
        "demo-proj1:analytics",
    ]


def test_delete_dataset_recursive_flag():
    with fake_runner() as fr:
        fr.on("bq", "--project_id=demo-proj1", "--quiet", "--headless", "--format=json", "show",
              returncode=0, stdout="{}")
        result = delete_dataset(DeleteDataset(dataset=DATASET, recursive=True), CTX)
    assert result.status == Status.DELETED
    assert fr.commands[1] == [
        "bq",
        "--project_id=demo-proj1",
        "--quiet",
        "--headless",
        "rm",
        "--dataset",
        "--force",
        "--recursive",
        "demo-proj1:analytics",
    ]


def test_delete_dataset_already_absent_is_deleted():
    with fake_runner() as fr:
        fr.on("bq", returncode=1, stderr="BigQuery error in show operation: Not found: Dataset demo-proj1:analytics")
        result = delete_dataset(DeleteDataset(dataset=DATASET), CTX)
    assert result.status == Status.DELETED
    assert len(fr.commands) == 1


def test_delete_dataset_failure_when_not_empty():
    with fake_runner() as fr:
        fr.on("bq", "--project_id=demo-proj1", "--quiet", "--headless", "--format=json", "show",
              returncode=0, stdout="{}")
        fr.on("bq", "--project_id=demo-proj1", "--quiet", "--headless", "rm",
              returncode=1, stderr="Dataset demo-proj1:analytics is still in use")
        result = delete_dataset(DeleteDataset(dataset=DATASET), CTX)
    assert result.status == Status.FAILED
    assert "still in use" in result.message


def test_delete_dataset_rejects_bad_name():
    with fake_runner() as fr:
        result = delete_dataset(DeleteDataset(dataset="no-dash"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_handlers_do_not_enable_apis_or_print(capsys):
    with fake_runner() as fr:
        create_dataset(CreateDataset(dataset=DATASET), CTX)
    joined = " ".join(" ".join(cmd) for cmd in fr.commands)
    assert "services" not in joined
    assert "enable" not in joined
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
