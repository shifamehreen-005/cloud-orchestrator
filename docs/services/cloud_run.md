# Cloud Run (`cloud_run`)

Plugin: `orchestrator_core/services/cloud_run.py`  
Maturity for every action below: **offline_tested** (not live-verified).  
Default image: `us-docker.pkg.dev/cloudrun/container/hello`  
Default access: **private** (`--no-allow-unauthenticated`). Public access needs approval.  
Default scaling: `--min-instances=0`.

The worker enables `run.googleapis.com`. This plugin never enables APIs.

| Action | Params | Cost | Maturity | Destructive | Docs |
|---|---|---|---|---|---|
| `cloud_run.deploy_service` | `service` (required), `image` (default hello container), `region` (default `ctx.region`), `public` (default `false`), `env` (optional map) | low | offline_tested | no | [gcloud run deploy](https://cloud.google.com/sdk/gcloud/reference/run/deploy), [Deploying](https://cloud.google.com/run/docs/deploying) |
| `cloud_run.update_env` | `service`, `env` (required map), `region` (default `ctx.region`) | low | offline_tested | no | [gcloud run services update](https://cloud.google.com/sdk/gcloud/reference/run/services/update), [Environment variables](https://cloud.google.com/run/docs/configuring/services/environment-variables) |
| `cloud_run.get_url` | `service`, `region` (default `ctx.region`) | free | offline_tested | no | [gcloud run services describe](https://cloud.google.com/sdk/gcloud/reference/run/services/describe) |
| `cloud_run.delete_service` | `service`, `region` (default `ctx.region`) | low | offline_tested | **yes** (needs approval) | [gcloud run services delete](https://cloud.google.com/sdk/gcloud/reference/run/services/delete) |

## Behavior

- Names are checked with `validate.check("resource", ...)` and Cloud Run's 49-character limit before any `gcloud` call.
- Every command includes `--project=<ctx.project>` and `--quiet`. Reads use `--format=json`.
- `deploy_service` describes first. Same image already present → `exists_owned`. Missing → deploy → `created`. Existing service with a new image → deploy → `updated`.
- Re-running `update_env` with the same keys and values → `exists_owned`. Uses `--update-env-vars` so other variables stay in place.
- `delete_service` is idempotent: a missing service returns `deleted`.
- `public=true` returns `needs_approval` unless `cloud_run.deploy_service` (or `public`) is in `ctx.approved`. Approved public deploys pass `--allow-unauthenticated`.
- Environment values are not copied into result messages. Prefer Secret Manager for credentials.

## Verify live

In your own project, with billing on:

1. Deploy private hello service; `gcloud run services describe` shows the service and unauthenticated requests fail.
2. `get_url` matches `status.url`.
3. Re-run the same deploy; no duplicate service.
4. `update_env` with `COLOR=blue`; hello container background changes after an authenticated request.
5. Request `public=true` without approval; nothing is deployed.
6. After approval, unauthenticated GET succeeds.
7. Delete the service; a second delete stays successful.
8. Confirm `min-instances` is 0 and the service scales to zero.
9. Confirm a name with uppercase letters or a leading hyphen is rejected before any API call.
