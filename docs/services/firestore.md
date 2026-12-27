# Firestore

Plugin: `orchestrator_core/services/firestore.py`

All actions stay `offline_tested` until a live eval promotes them. Creating a database does not enable APIs; the worker does that.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `firestore.create_db` | `database` (default `(default)`), `location` (default `ctx.region`; `nam5` / `eur3` / `nam7` allowed), `type` (`firestore-native` or `datastore-mode`) | low | offline_tested | [create](https://cloud.google.com/sdk/gcloud/reference/firestore/databases/create), [locations](https://cloud.google.com/firestore/docs/locations) |
| `firestore.seed_docs` | `database`, `collection`, `documents` (`id` + `data`; IDs required) | low | offline_tested | [Python Client](https://cloud.google.com/python/docs/reference/firestore/latest/google.cloud.firestore_v1.client.Client), [add data](https://cloud.google.com/firestore/docs/manage-data/add-data) |
| `firestore.set_ttl` | `database`, `collection`, `field`, optional `expiration_offset` (`7d`, `24h`, …) | low | offline_tested | [ttls update](https://cloud.google.com/sdk/gcloud/reference/firestore/fields/ttls/update), [TTL](https://cloud.google.com/firestore/docs/ttl) |
| `firestore.export_gcs` | `database`, `bucket`, optional `prefix`, optional `collection_ids` | low | offline_tested | [export](https://cloud.google.com/sdk/gcloud/reference/firestore/export), [export/import](https://cloud.google.com/firestore/docs/manage-data/export-import) |
| `firestore.delete_db` | `database` (required; `(default)` allowed) | free, destructive | offline_tested | [delete](https://cloud.google.com/sdk/gcloud/reference/firestore/databases/delete) |

`gcloud firestore` has no document-write command, so `seed_docs` uses `google-cloud-firestore` (`Client(project=..., database=...)`, `collection().document().get()` / `.set()`). Results list document IDs only.

## Verify live

- Create `(default)` and a named database in `nam5` and in `ctx.region`.
- Re-run create and confirm `exists_owned`.
- Seed the same document IDs twice; second run is `exists_owned` or `updated`, never a duplicate auto-ID.
- Enable TTL on a timestamp field; confirm `gcloud firestore fields ttls list`. Enablement can take 10+ minutes.
- Export to a same-project bucket; confirm objects under the prefix. Billing must be on. The Firestore service agent needs bucket access if the bucket is in another project.
- Delete a named database. Confirm `(default)` delete only when delete protection is off.
- Confirm no secret field values appear in results.
