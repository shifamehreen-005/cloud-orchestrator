# Cloud Storage (`storage.*`)

Plugin: `orchestrator_core/services/cloud_storage.py`.
All actions use `gcloud storage` (no `gsutil`, no shell). Maturity stays `offline_tested` until a live eval promotes them.

| Action | Params | Cost | Destructive | Maturity | Docs |
|---|---|---|---|---|---|
| `storage.create_bucket` | `bucket` (required), `location` (optional; defaults to `ctx.region`) | free | no | offline_tested | [buckets create](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/create) |
| `storage.upload_blob` | `bucket`, `source` (local file), `destination` (optional object name) | free | no | offline_tested | [storage cp](https://cloud.google.com/sdk/gcloud/reference/storage/cp) |
| `storage.set_lifecycle_rule` | `bucket`, `expire_after_days` (>=1, optional), `num_newer_versions` (>=1, optional); at least one required | free | no | offline_tested | [buckets update](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/update), [lifecycle](https://cloud.google.com/storage/docs/lifecycle) |
| `storage.set_public_read` | `bucket` | free | yes (needs approval) | offline_tested | [add-iam-policy-binding](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/add-iam-policy-binding), [making data public](https://cloud.google.com/storage/docs/access-control/making-data-public) |
| `storage.delete_bucket` | `bucket` | free | yes (needs approval) | offline_tested | [buckets delete](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/delete) |

## Behavior notes

- Create always passes `--uniform-bucket-level-access` and `--public-access-prevention`.
- On HTTP 409, the plugin lists buckets in `ctx.project`. If the name is in that list, the result is `exists_owned`. If it is not, the result is `FAILED: name owned by another project` and `details.suggested_name` is `<prefix>-<name>-<4 hex chars>` (prefix omitted when `ctx.name_prefix` is empty).
- Upload describes the object first. An existing object returns `exists_owned` and is not overwritten.
- Lifecycle JSON is written to a temporary file and passed with `--lifecycle-file`. `--lifecycle-file=-` is not used; this gcloud reads a real path.
- `set_public_read` turns off bucket public-access prevention when it is `enforced`, then grants `allUsers` `roles/storage.objectViewer`.
- `delete_bucket` deletes only an empty bucket. It does not recursively wipe objects. A missing bucket returns `deleted`.

## Verify live

1. Create a bucket; confirm uniform access and public-access prevention are on.
2. Re-run create; expect `exists_owned`.
3. Try a bucket name owned by another project; expect `FAILED: name owned by another project` and a suggested name. Confirm the plugin did not treat 409 as ownership.
4. Upload a small file; re-run and expect `exists_owned` with the original object unchanged.
5. Set a lifecycle rule; describe the bucket and confirm the rule JSON.
6. `set_public_read` without approval must stop at the worker (`needs_approval`). After approval, confirm PAP is inherited/off and `allUsers` has objectViewer. An org policy that enforces PAP should fail honestly.
7. Delete an empty bucket; confirm it is gone. Delete of a non-empty bucket should fail without deleting objects.
8. Reject names with uppercase letters, a leading `-`, or a `goog` prefix before any `gcloud` call.
