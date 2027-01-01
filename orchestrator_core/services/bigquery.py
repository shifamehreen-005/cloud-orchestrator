"""BigQuery service plugin. Uses the bq CLI only. See docs/build-on-it.md."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from pydantic import BaseModel, Field

from orchestrator_core import google_errors, runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import compare, parsed

_API = "bigquery.googleapis.com"
_BQ_CLI = "https://cloud.google.com/bigquery/docs/reference/bq-cli-reference"
_MAX_INSERT_ROWS = 500
_MAX_INSERT_BYTES = 1_000_000
_SCHEMA_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]{0,299}"
    r":(?:STRING|BYTES|INTEGER|INT64|FLOAT|FLOAT64|BOOLEAN|BOOL|"
    r"TIMESTAMP|DATE|TIME|DATETIME|GEOGRAPHY|NUMERIC|BIGNUMERIC|JSON)"
    r"(?:,[A-Za-z_][A-Za-z0-9_]{0,299}"
    r":(?:STRING|BYTES|INTEGER|INT64|FLOAT|FLOAT64|BOOLEAN|BOOL|"
    r"TIMESTAMP|DATE|TIME|DATETIME|GEOGRAPHY|NUMERIC|BIGNUMERIC|JSON))*$"
)
_OBJECT_RE = re.compile(r"^[A-Za-z0-9._~/-]{1,1024}$")
_FORMATS = {
    "CSV": "CSV",
    "JSON": "NEWLINE_DELIMITED_JSON",
    "NEWLINE_DELIMITED_JSON": "NEWLINE_DELIMITED_JSON",
    "AVRO": "AVRO",
    "PARQUET": "PARQUET",
}


class CreateDataset(BaseModel):
    dataset: str
    location: str = ""


class CreateTable(BaseModel):
    dataset: str
    table: str
    schema_: str = Field(alias="schema")

    model_config = {"populate_by_name": True}


class InsertJson(BaseModel):
    dataset: str
    table: str
    rows: list[dict[str, Any]]


class ExportTableGcs(BaseModel):
    dataset: str
    table: str
    gcs_uri: str
    export_format: str = "CSV"


class DeleteDataset(BaseModel):
    dataset: str
    recursive: bool = False


class DeleteTable(BaseModel):
    dataset: str
    table: str


def _fail(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, message.strip()[:500])


def _text(result: runner.RunResult) -> str:
    return f"{result.stderr}\n{result.stdout}"


def _already_exists(result: runner.RunResult) -> bool:
    blob = _text(result).lower()
    return "already exists" in blob or "duplicate" in blob


def _not_found(result: runner.RunResult) -> bool:
    return google_errors.not_found(result)


def _project(ctx: RunContext) -> str:
    return validate.check("project", ctx.project)


def _bq_id(value: str) -> str:
    return validate.check("bq_id", value)


def _location(value: str, ctx: RunContext) -> str:
    loc = (value or ctx.region or "us-central1").strip().lower()
    return validate.check("location", loc)


def _schema(value: str) -> str:
    if not isinstance(value, str) or not _SCHEMA_RE.fullmatch(value):
        raise validate.ValidationError(f"invalid BigQuery schema: {value!r}")
    if "/" in value or value.endswith(".json"):
        raise validate.ValidationError("schema must be an inline field list, not a file path")
    return value


def _gcs_uri(uri: str) -> str:
    if not isinstance(uri, str) or not uri.startswith("gs://"):
        raise validate.ValidationError(f"invalid Cloud Storage URI: {uri!r}")
    rest = uri[5:]
    if "/" not in rest:
        raise validate.ValidationError(f"Cloud Storage URI must include an object path: {uri!r}")
    bucket, obj = rest.split("/", 1)
    validate.check("bucket", bucket)
    if not obj or obj.startswith("-") or ".." in obj or not _OBJECT_RE.fullmatch(obj):
        raise validate.ValidationError(f"invalid Cloud Storage object path: {uri!r}")
    return uri


def _export_format(value: str) -> str:
    key = (value or "CSV").strip().upper()
    if key not in _FORMATS:
        raise validate.ValidationError(f"unsupported export format: {value!r}")
    return _FORMATS[key]


def _global(project: str, *, location: str | None = None, json_format: bool = False) -> list[str]:
    args = [f"--project_id={project}", "--quiet", "--headless"]
    if json_format:
        args.append("--format=json")
    if location:
        args.append(f"--location={location}")
    return args


def _dataset_ref(project: str, dataset: str) -> str:
    return f"{project}:{dataset}"


def _table_ref(project: str, dataset: str, table: str) -> str:
    return f"{project}:{dataset}.{table}"


def _show_dataset(project: str, dataset: str) -> runner.RunResult:
    return runner.run_bq(
        [*_global(project, json_format=True), "show", "--dataset", _dataset_ref(project, dataset)]
    )


def _show_table(project: str, dataset: str, table: str) -> runner.RunResult:
    return runner.run_bq(
        [*_global(project, json_format=True), "show", _table_ref(project, dataset, table)]
    )


def _ndjson(rows: list[dict[str, Any]]) -> str:
    if not rows:
        raise validate.ValidationError("insert_json requires at least one row")
    if len(rows) > _MAX_INSERT_ROWS:
        raise validate.ValidationError(f"insert_json accepts at most {_MAX_INSERT_ROWS} rows")
    lines: list[str] = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise validate.ValidationError(f"row {i} must be a JSON object")
        lines.append(json.dumps(row, separators=(",", ":"), sort_keys=True, default=str))
    payload = "\n".join(lines) + "\n"
    if len(payload.encode()) > _MAX_INSERT_BYTES:
        raise validate.ValidationError("insert_json payload exceeds 1 MB")
    return payload


# Two names for one type. https://cloud.google.com/bigquery/docs/reference/rest/v2/tables#TableFieldSchema
_SAME_TYPE = {"INT64": "INTEGER", "FLOAT64": "FLOAT", "BOOL": "BOOLEAN"}


def _columns_planned(schema: str) -> list[str]:
    pairs = (column.split(":") for column in schema.split(","))
    return sorted(f"{name}:{_SAME_TYPE.get(kind, kind)}" for name, kind in pairs)


def _columns_now(info: dict[str, Any]) -> list[str] | None:
    schema = info.get("schema")
    if not isinstance(schema, dict):
        return None
    out = []
    for column in schema.get("fields") or []:
        kind, mode = str(column.get("type") or "").upper(), str(column.get("mode") or "NULLABLE").upper()
        out.append(f"{column.get('name')}:{_SAME_TYPE.get(kind, kind)}" + ("" if mode == "NULLABLE" else f" {mode}"))
    return sorted(out)


def _insert_id(payload: str) -> str:
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


def _insert_errors(result: runner.RunResult) -> bool:
    out = (result.stdout or "").strip()
    if not out:
        return False
    low = out.lower()
    return "error" in low or "reason" in low


@action(
    "bigquery.create_dataset",
    params=CreateDataset,
    summary="Create a BigQuery dataset in the plan region (or the given location)",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(_API,),
    creates=True,
    docs=(_BQ_CLI, "https://cloud.google.com/bigquery/docs/datasets"),
)
def create_dataset(p: CreateDataset, ctx: RunContext) -> ActionResult:
    name = "bigquery.create_dataset"
    try:
        project = _project(ctx)
        dataset = _bq_id(p.dataset)
        location = _location(p.location, ctx)
    except validate.ValidationError as exc:
        return _fail(name, getattr(p, "dataset", ""), str(exc))

    resource = _dataset_ref(project, dataset)
    created = runner.run_bq([*_global(project, location=location), "mk", "--dataset", resource])
    if created.ok:
        return ActionResult(name, Status.CREATED, resource)
    if _already_exists(created):
        shown = _show_dataset(project, dataset)
        if shown.ok:
            place = str(parsed(shown.stdout).get("location") or "").lower() or None
            return compare(name, resource, [("its location", place, location)], "The dataset already exists.")
        return _fail(name, resource, _text(shown) or _text(created))
    return _fail(name, resource, _text(created))


@action(
    "bigquery.create_table",
    params=CreateTable,
    summary="Create a BigQuery table from an inline schema such as id:STRING,n:INTEGER",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(_API,),
    creates=True,
    docs=(_BQ_CLI, "https://cloud.google.com/bigquery/docs/tables"),
)
def create_table(p: CreateTable, ctx: RunContext) -> ActionResult:
    name = "bigquery.create_table"
    try:
        project = _project(ctx)
        dataset = _bq_id(p.dataset)
        table = _bq_id(p.table)
        schema = _schema(p.schema_)
    except validate.ValidationError as exc:
        return _fail(name, f"{getattr(p, 'dataset', '')}.{getattr(p, 'table', '')}", str(exc))

    resource = _table_ref(project, dataset, table)
    created = runner.run_bq(
        [*_global(project), "mk", "--table", f"--schema={schema}", resource]
    )
    if created.ok:
        return ActionResult(name, Status.CREATED, resource)
    if _already_exists(created):
        shown = _show_table(project, dataset, table)
        if shown.ok:
            info = parsed(shown.stdout)
            checks = [("its column list", _columns_now(info), _columns_planned(schema)), ("its kind", info.get("type") or "TABLE", "TABLE")]
            return compare(name, resource, checks, "The table already exists.")
        return _fail(name, resource, _text(shown) or _text(created))
    return _fail(name, resource, _text(created))


@action(
    "bigquery.insert_json",
    params=InsertJson,
    summary="Insert JSON rows into a BigQuery table through bq insert stdin (testing-sized batches)",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(_API,),
    creates=False,
    docs=(_BQ_CLI, "https://cloud.google.com/bigquery/docs/streaming-data-into-bigquery"),
)
def insert_json(p: InsertJson, ctx: RunContext) -> ActionResult:
    name = "bigquery.insert_json"
    try:
        project = _project(ctx)
        dataset = _bq_id(p.dataset)
        table = _bq_id(p.table)
        payload = _ndjson(p.rows)
    except validate.ValidationError as exc:
        return _fail(name, f"{getattr(p, 'dataset', '')}.{getattr(p, 'table', '')}", str(exc))

    resource = _table_ref(project, dataset, table)
    insert_id = _insert_id(payload)
    result = runner.run_bq(
        [*_global(project), "insert", f"--insert_id={insert_id}", resource],
        stdin=payload,
    )
    if result.ok and not _insert_errors(result):
        return ActionResult(
            name,
            Status.OK,
            resource,
            f"inserted {len(p.rows)} rows",
            details={"row_count": len(p.rows), "insert_id": insert_id},
        )
    return _fail(name, resource, _text(result))


@action(
    "bigquery.export_table_gcs",
    params=ExportTableGcs,
    summary="Export a BigQuery table to a Cloud Storage URI",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(_API,),
    creates=False,
    docs=(_BQ_CLI, "https://cloud.google.com/bigquery/docs/exporting-data"),
)
def export_table_gcs(p: ExportTableGcs, ctx: RunContext) -> ActionResult:
    name = "bigquery.export_table_gcs"
    try:
        project = _project(ctx)
        dataset = _bq_id(p.dataset)
        table = _bq_id(p.table)
        uri = _gcs_uri(p.gcs_uri)
        fmt = _export_format(p.export_format)
    except validate.ValidationError as exc:
        return _fail(name, getattr(p, "gcs_uri", ""), str(exc))

    resource = _table_ref(project, dataset, table)
    result = runner.run_bq(
        [
            *_global(project),
            "extract",
            f"--destination_format={fmt}",
            resource,
            uri,
        ]
    )
    if result.ok:
        return ActionResult(name, Status.OK, uri, f"exported {resource} as {fmt}")
    return _fail(name, resource, _text(result))


@action(
    "bigquery.delete_dataset",
    params=DeleteDataset,
    summary="Delete a BigQuery dataset; set recursive=true to also delete its tables",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(_API,),
    creates=False,
    destructive=True,
    docs=(_BQ_CLI, "https://cloud.google.com/bigquery/docs/managing-datasets"),
)
def delete_dataset(p: DeleteDataset, ctx: RunContext) -> ActionResult:
    name = "bigquery.delete_dataset"
    try:
        project = _project(ctx)
        dataset = _bq_id(p.dataset)
    except validate.ValidationError as exc:
        return _fail(name, getattr(p, "dataset", ""), str(exc))

    resource = _dataset_ref(project, dataset)
    shown = _show_dataset(project, dataset)
    if not shown.ok:
        if _not_found(shown):
            return ActionResult(name, Status.DELETED, resource, "dataset already absent")
        return _fail(name, resource, _text(shown))

    args = [*_global(project), "rm", "--dataset", "--force"]
    if p.recursive:
        args.append("--recursive")
    args.append(resource)
    removed = runner.run_bq(args)
    if removed.ok:
        return ActionResult(name, Status.DELETED, resource)
    if _not_found(removed):
        return ActionResult(name, Status.DELETED, resource, "dataset already absent")
    return _fail(name, resource, _text(removed))


@action(
    "bigquery.delete_table",
    params=DeleteTable,
    summary="Delete one BigQuery table and its rows",
    cost=Cost.LOW,
    maturity=Maturity.OFFLINE_TESTED,
    apis=(_API,),
    creates=False,
    destructive=True,
    docs=(_BQ_CLI, "https://cloud.google.com/bigquery/docs/managing-tables"),
)
def delete_table(p: DeleteTable, ctx: RunContext) -> ActionResult:
    name = "bigquery.delete_table"
    try:
        project, dataset, table = _project(ctx), _bq_id(p.dataset), _bq_id(p.table)
    except validate.ValidationError as exc:
        return _fail(name, f"{p.dataset}.{p.table}", str(exc))

    resource = _table_ref(project, dataset, table)
    shown = _show_table(project, dataset, table)
    # With --force, bq says nothing when the table is not there, so look first.
    if not shown.ok:
        if _not_found(shown):
            return ActionResult(name, Status.DELETED, resource, "table already absent")
        return _fail(name, resource, _text(shown))
    removed = runner.run_bq([*_global(project), "rm", "--table", "--force", resource])
    return ActionResult(name, Status.DELETED, resource) if removed.ok else _fail(name, resource, _text(removed))
