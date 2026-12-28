# Dataproc (`dataproc`)

Plugin: `orchestrator_core/services/dataproc.py`

S16 is split across `dataflow.py` and this module. All actions are `cost=paid` and `maturity=experimental`. None are `stable`. Summaries mention **Spark batch** and **PySpark** so a registry-driven planner can map those requests.

`submit_pyspark_batch` uses Dataproc Serverless. It does not create a cluster. `delete_dataproc_cluster` only deletes an existing cluster.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `dataproc.submit_pyspark_batch` | `batch`, `main_python_file` (`gs://.../*.py`), optional `region`, `deps_bucket` | paid | experimental | [batches submit pyspark](https://cloud.google.com/sdk/gcloud/reference/dataproc/batches/submit/pyspark), [Serverless Spark](https://cloud.google.com/dataproc-serverless/docs/guides/spark) |
| `dataproc.delete_dataproc_cluster` | `cluster`, optional `region` | paid, destructive | experimental | [clusters delete](https://cloud.google.com/sdk/gcloud/reference/dataproc/clusters/delete) |

## Behavior

- Batch IDs use the frozen `resource` rule and must be 4–63 characters. Cluster names use `resource` and at most 51 characters.
- Commands always include `--project=<ctx.project>` and `--quiet`. Reads use `--format=json`.
- Submit describes the batch first. An existing batch returns `exists_owned`. Submit uses `--async`.
- A local `.py` path returns `not_supported` and tells the user to `gcloud storage cp` the file to `gs://` first.
- Delete describes first. A missing cluster returns `deleted`. Delete uses `--async`.
- The plugin never enables APIs, never prints, and never returns secrets.

## Verify live

Expensive. Do not run on the default eval. Delete leftovers immediately.

1. Upload a tiny PySpark file to a bucket. Submit a serverless batch. Confirm it appears in `gcloud dataproc batches list`.
2. Re-run submit with the same batch ID and confirm `exists_owned`.
3. Pass a local file path and confirm `not_supported` with upload steps.
4. If a cluster exists, delete it and confirm a second delete is still `deleted`.
5. Confirm a bad name is rejected before `gcloud` runs.
6. Confirm the paid step is refused until the user approves it.
