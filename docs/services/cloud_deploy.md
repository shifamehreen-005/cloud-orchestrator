# Cloud Deploy (`cloud_deploy`)

Plugin: `orchestrator_core/services/cloud_deploy.py`

All actions are `cost=paid` and `maturity=experimental`. None are `stable`. This plugin works with an **existing** delivery pipeline only. Creating a pipeline returns `not_supported`. Summaries mention **promote release** and **rollback**.

Rollback uses `gcloud deploy targets rollback`. This Cloud SDK has no `gcloud deploy rollouts rollback` command.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `cloud_deploy.list_pipelines` | optional `region` | paid | experimental | [delivery-pipelines list](https://cloud.google.com/sdk/gcloud/reference/deploy/delivery-pipelines/list) |
| `cloud_deploy.promote_release` | `pipeline`, `release`, optional `to_target`, `region` | paid | experimental | [releases promote](https://cloud.google.com/sdk/gcloud/reference/deploy/releases/promote) |
| `cloud_deploy.rollback` | `pipeline`, `target`, optional `release`, `region` | paid, destructive | experimental | [targets rollback](https://cloud.google.com/sdk/gcloud/reference/deploy/targets/rollback) |
| `cloud_deploy.create_pipeline` | `pipeline`, optional `region` | paid | experimental | [create a pipeline](https://cloud.google.com/deploy/docs/create-pipeline) |

## Behavior

- Pipeline, release, and target names use the frozen `resource` rule.
- Commands always include `--project=<ctx.project>` and `--quiet`. Reads use `--format=json`.
- `list_pipelines` is a read. Re-running it returns `ok`.
- `promote_release` describes the pipeline and release first. If the target already runs that release, or a successful rollout to `to_target` exists, it returns `exists_owned`.
- A missing pipeline returns `failed` and tells the user to create it with the console or `gcloud deploy apply`.
- `rollback` describes the pipeline first. If the target is already on the requested release, it returns `exists_owned`.
- `create_pipeline` always returns `not_supported` and explains what is missing and how to create the pipeline outside this tool.
- The plugin never enables APIs, never prints, and never returns secrets.

## Verify live

Expensive. Needs an existing pipeline, release, and targets. Do not create those from this plugin.

1. List pipelines in the region and match names to the console.
2. Promote a release to the next target. Re-run and confirm `exists_owned` when that target already has the release.
3. Roll back the target. Confirm a new rollback rollout starts.
4. Ask to create a pipeline and confirm `not_supported` with create instructions, and that no pipeline appears.
5. Confirm a bad name is rejected before `gcloud` runs.
6. Confirm paid steps are refused until the user approves them.
