# Cloud Logging

Plugin: `orchestrator_core/services/logging.py`

Actions create, list, and delete project-level log sinks with `gcloud logging sinks`. The plugin never enables APIs and never grants IAM. After a sink is created, the sink writer identity usually needs destination access; the result tells the caller to offer an IAM step.

Maturity for every action is `offline_tested`. None of these actions are `stable` until a live eval promotes them.

| Action | Params | Cost | Maturity | Destructive | Docs |
|---|---|---|---|---|---|
| `logging.create_sink` | `sink`, `dest_type` (`storage`, `bigquery`, `pubsub`, `logging_bucket`, `project`), `dest_id`, optional `dest_project`, `dest_location` (default `global`), `log_filter`, `description`, `use_partitioned_tables` (BigQuery only) | free | offline_tested | no | [gcloud logging sinks create](https://cloud.google.com/sdk/gcloud/reference/logging/sinks/create), [Route logs](https://cloud.google.com/logging/docs/export/configure_export_v2), [describe](https://cloud.google.com/sdk/gcloud/reference/logging/sinks/describe) |
| `logging.list_sinks` | none | free | offline_tested | no | [gcloud logging sinks list](https://cloud.google.com/sdk/gcloud/reference/logging/sinks/list) |
| `logging.delete_sink` | `sink` | free | offline_tested | yes | [gcloud logging sinks delete](https://cloud.google.com/sdk/gcloud/reference/logging/sinks/delete) |

## Behavior

- Names are validated before any command. Sink names must start with a letter or digit and may contain letters, digits, `_`, `-`, and `.` (max 100). `--flag` values are rejected.
- Destination URIs are built from validated parts. A free-form destination string is not accepted.
- The destination must already exist. This plugin does not create buckets, datasets, topics, or log buckets.
- `create_sink` is idempotent: if the sink already exists in this project with the same destination, the result is `exists_owned`. A same-name sink with a different destination is `failed`.
- After create (or exists_owned), the handler describes the sink and returns `writerIdentity` when present.
- If a writer identity is present, the result asks the caller to offer IAM (`iam.grant_role`) for that identity:
  - all destinations: `roles/logging.logWriter`
  - Cloud Storage: `roles/storage.objectCreator`
  - BigQuery: `roles/bigquery.dataEditor`
  - Pub/Sub: `roles/pubsub.publisher`
  - log bucket in another project: `roles/logging.bucketWriter`
- A sink that writes to a log bucket in the same project often has no writer identity; then no extra destination grant is required.
- `delete_sink` is destructive and needs approval. Re-running delete on a missing sink returns `deleted`.
- System sinks `_Default` and `_Required` cannot be created or deleted through this plugin.
- Commands always pass `--project=<ctx.project>` and `--quiet`. Reads also pass `--format=json`.

## What to verify live

1. Enable `logging.googleapis.com` through the worker, not this plugin.
2. Create a destination first (for example a Cloud Storage bucket owned by the project).
3. `logging.create_sink` to that bucket. Confirm the sink appears in `gcloud logging sinks list --format=json` and that `describe` returns a `writerIdentity`.
4. Confirm logs do **not** arrive until the writer identity is granted the documented roles. Then grant them and confirm export.
5. Re-run create with the same name and destination; expect `exists_owned`, not a second sink.
6. Re-run create with the same name and a different destination; expect `failed`.
7. Create a sink to the same-project `_Default` log bucket and confirm whether `writerIdentity` is omitted.
8. `logging.list_sinks` matches the console / `gcloud logging sinks list`.
9. `logging.delete_sink` removes a custom sink. Confirm `_Default` and `_Required` are refused.
10. Confirm the live gcloud error text for a duplicate sink and for a missing sink (`already exists` / `NOT_FOUND`) matches the offline matchers.
11. Confirm no secret values appear in results.
