# BigQuery

Plugin: `orchestrator_core/services/bigquery.py`. CLI: `bq` (Google Cloud CLI). All actions stay `offline_tested` until the live eval promotes them.

Project comes from `RunContext.project`. Dataset and table names use the frozen `bq_id` rule (`[A-Za-z0-9_]{1,1024}`). Handlers never enable APIs.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `bigquery.create_dataset` | `dataset`; optional `location` (default: plan region, lowercased) | low | offline_tested | [bq mk](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference), [datasets](https://cloud.google.com/bigquery/docs/datasets) |
| `bigquery.create_table` | `dataset`, `table`, `schema` (inline `field:TYPE,...`) | low | offline_tested | [bq mk](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference), [tables](https://cloud.google.com/bigquery/docs/tables) |
| `bigquery.insert_json` | `dataset`, `table`, `rows` (list of objects; max 500 rows / 1 MB) | low | offline_tested | [bq insert](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference), [streaming](https://cloud.google.com/bigquery/docs/streaming-data-into-bigquery) |
| `bigquery.export_table_gcs` | `dataset`, `table`, `gcs_uri` (`gs://bucket/object`); optional `export_format` (`CSV`, `JSON`/`NEWLINE_DELIMITED_JSON`, `AVRO`, `PARQUET`) | low | offline_tested | [bq extract](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference), [export](https://cloud.google.com/bigquery/docs/exporting-data) |
| `bigquery.delete_dataset` | `dataset`; optional `recursive` (default `false`) | low | offline_tested | [bq rm](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference), [managing datasets](https://cloud.google.com/bigquery/docs/managing-datasets) |

`delete_dataset` is destructive and needs step approval. Dataset delete is not recursive unless `recursive=true`.

## Commands (verified with local `bq --help` / `bq help <cmd>`)

`bq` uses `--project_id`, not gcloud's `--project`. Global flags used: `--project_id`, `--quiet`, `--headless`, `--format=json` (reads), `--location` (dataset create).

- Create dataset: `bq --project_id=PROJECT --quiet --headless --location=LOCATION mk --dataset PROJECT:DATASET`
- Show dataset: `bq --project_id=PROJECT --quiet --headless --format=json show --dataset PROJECT:DATASET`
- Create table: `bq --project_id=PROJECT --quiet --headless mk --table --schema=SCHEMA PROJECT:DATASET.TABLE`
- Show table: `bq --project_id=PROJECT --quiet --headless --format=json show PROJECT:DATASET.TABLE`
- Insert: `bq --project_id=PROJECT --quiet --headless insert --insert_id=ID PROJECT:DATASET.TABLE` with newline-delimited JSON on stdin
- Export: `bq --project_id=PROJECT --quiet --headless extract --destination_format=FORMAT PROJECT:DATASET.TABLE gs://BUCKET/OBJECT`
- Delete: `bq --project_id=PROJECT --quiet --headless rm --dataset --force [--recursive] PROJECT:DATASET`

## Idempotency

- Create dataset/table: `Already Exists` then a successful `bq show` in this project → `exists_owned`. If show fails, the step is `failed`.
- Insert: payload hash is passed as `--insert_id`. BigQuery streaming de-duplication is best-effort and short-lived (about one minute). A later re-run can insert duplicate rows.
- Export: re-running overwrites the same GCS object and returns `ok`.
- Delete: missing dataset → `deleted`. `--force` is required so `bq rm` does not prompt.

## Verify live

1. Enable `bigquery.googleapis.com` through the worker, then create a tiny dataset in the plan region.
2. Re-run create dataset and confirm `exists_owned`, not a second dataset.
3. Create a two-column table, insert two JSON rows, and query them.
4. Re-run insert immediately and check whether rows duplicated (`insert_id` window).
5. Export CSV to a bucket in the same project and confirm the object exists.
6. Delete with `recursive=true` after approval; confirm the dataset is gone. Re-run delete and confirm `deleted`.
7. Confirm a hyphenated dataset name is rejected before any `bq` call.
8. Confirm handlers never print and never run `gcloud services enable`.
