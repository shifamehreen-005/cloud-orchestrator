# IAM

Service plugin: `orchestrator_core/services/iam.py`.

All actions are `offline_tested` and `free`. None enable APIs; the worker does that.

| Action | Params | Cost | Maturity | Destructive | Docs |
|---|---|---|---|---|---|
| `iam.create_sa` | `account_id` (required, service account ID, not email), optional `display_name`, optional `description` | free | offline_tested | no | [create](https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/create), [list](https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/list) |
| `iam.grant_role` | `member` (required, `user:` / `serviceAccount:` / `group:` / `domain:`), `role` (required, `roles/...` or `projects/<id>/roles/...`) | free | offline_tested | no | [add binding](https://cloud.google.com/sdk/gcloud/reference/projects/add-iam-policy-binding), [get policy](https://cloud.google.com/sdk/gcloud/reference/projects/get-iam-policy) |
| `iam.grant_resource_role` | `resource_type` (`bucket`, `topic`, or `secret`), `resource` (bare name), `member`, `role`, optional `location` (secrets only) | free | offline_tested | no | [bucket](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/add-iam-policy-binding), [topic](https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/add-iam-policy-binding), [secret](https://cloud.google.com/sdk/gcloud/reference/secrets/add-iam-policy-binding) |
| `iam.delete_sa` | `account_id` (required, service account ID, not email) | free | offline_tested | yes | [delete](https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/delete) |

IDs are never rewritten. An email in `account_id`, a role without `roles/`, a bare member email, a `gs://` bucket URL, a secret name that starts with `-`, or `resource_type` with the wrong spelling is rejected with a clear error.

Re-running `create_sa` or a grant returns `exists_owned` when the account or binding is already in this project. Re-running `delete_sa` when the account is already gone returns `ok`.

## What to verify live

- Create a service account by ID, confirm the email is `<account_id>@<project>.iam.gserviceaccount.com`.
- Re-run create and confirm `exists_owned`, not a duplicate.
- Grant a project role and a resource role on a bucket, topic, and secret; re-run and confirm `exists_owned`.
- Confirm a role such as `pubsub.publisher` (missing `roles/`) is rejected and not rewritten.
- Delete the service account (needs approval), then re-run delete and confirm `ok`.
- Confirm handlers never call `gcloud services enable`.
- Confirm a missing target resource on `grant_resource_role` returns `failed` with the gcloud error, not success.
