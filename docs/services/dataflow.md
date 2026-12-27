# Dataflow (`dataflow`)

Plugin: `orchestrator_core/services/dataflow.py`

All actions are `cost=paid` and `maturity=experimental`. None are `stable`. Paid steps need explicit approval. The planner currently shows experimental actions only when the user names the service; summaries mention **data pipeline** and **Flex template** so a registry-driven planner can map those requests once aliases include them.

Only Google-provided Flex templates are launched. A custom template path returns `not_supported` and explains how to pick a provided template.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `dataflow.launch_flex_template` | `job_name`, `template` (default `PubSub_to_BigQuery_Flex`), `parameters`, optional `temp_location`, `region`, `max_workers` (default 2, max 4) | paid | experimental | [flex-template run](https://cloud.google.com/sdk/gcloud/reference/dataflow/flex-template/run), [provided templates](https://cloud.google.com/dataflow/docs/guides/templates/provided-templates) |
| `dataflow.list_jobs` | optional `region`, `status` (`active` / `terminated` / `all`) | paid | experimental | [jobs list](https://cloud.google.com/sdk/gcloud/reference/dataflow/jobs/list) |
| `dataflow.cancel_job` | `job_id` and/or `job_name`, optional `region` | paid, destructive | experimental | [jobs cancel](https://cloud.google.com/sdk/gcloud/reference/dataflow/jobs/cancel) |

## Behavior

- Names are checked before any `gcloud` call. Job names use the frozen `resource` rule. Job IDs use a local pattern because they start with a date.
- Commands always include `--project=<ctx.project>` and `--quiet`. Reads use `--format=json`.
- `launch_flex_template` lists jobs first. An active job with the same name returns `exists_owned`.
- Template names resolve to `gs://dataflow-templates-<region>/latest/flex/<NAME>`. GCS paths must be in `gs://dataflow-templates` or `gs://dataflow-templates-<region>` under `/flex/`.
- Custom templates return `not_supported` with the Google path pattern and a link to the provided-templates list.
- `cancel_job` describes first. Already finished or missing jobs return `ok`.
- The plugin never enables APIs, never prints, and never returns secrets.

## Verify live

Expensive. Do not run on the default eval. If you do, cancel the job immediately after.

1. Launch `PubSub_to_BigQuery_Flex` with a tiny topic and table, `--max-workers=2`. Confirm the job appears in `gcloud dataflow jobs list`.
2. Re-run launch with the same job name while it is running and confirm `exists_owned`.
3. List jobs and match IDs to the console.
4. Cancel the job. Re-run cancel and confirm `ok`.
5. Confirm a custom template path returns `not_supported` with fix steps.
6. Confirm a bad name (`BAD_NAME`, `--job`) is rejected before `gcloud` runs.
7. Confirm the paid step is refused until the user approves it.
