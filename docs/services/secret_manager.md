# Secret Manager

Plugin: `orchestrator_core/services/secret_manager.py`  
API enabled by the worker: `secretmanager.googleapis.com`  
Maturity for every action: `offline_tested` (not live-verified)

Secret values are pydantic `SecretStr` fields. They are sent to `gcloud` only on stdin with `--data-file=-`. Results, messages, and command lines never include the value. `access_secret` returns only byte length and a SHA-256 fingerprint.

Default create uses global automatic replication. This plugin does not pass `--location` and does not change the user's gcloud defaults.

| Action | Params | Cost | Maturity | Destructive | Docs |
|---|---|---|---|---|---|
| `secret_manager.create_secret` | `secret_id` (Secret Manager id), `value` (`SecretStr`) | low | offline_tested | no | [gcloud secrets create](https://cloud.google.com/sdk/gcloud/reference/secrets/create), [create a secret](https://cloud.google.com/secret-manager/docs/creating-and-accessing-secrets) |
| `secret_manager.add_version` | `secret_id`, `value` (`SecretStr`) | low | offline_tested | no | [gcloud secrets versions add](https://cloud.google.com/sdk/gcloud/reference/secrets/versions/add), [add a version](https://cloud.google.com/secret-manager/docs/add-secret-version) |
| `secret_manager.access_secret` | `secret_id`, optional `version` (`latest` or a positive integer; default `latest`) | low | offline_tested | no | [gcloud secrets versions access](https://cloud.google.com/sdk/gcloud/reference/secrets/versions/access), [access a version](https://cloud.google.com/secret-manager/docs/access-secret-version) |
| `secret_manager.delete_secret` | `secret_id` | low | offline_tested | yes (needs approval) | [gcloud secrets delete](https://cloud.google.com/sdk/gcloud/reference/secrets/delete), [delete a secret](https://cloud.google.com/secret-manager/docs/delete-secrets) |

## Behavior

- Names are checked with `validate.check("secret", ...)` before any `gcloud` call. A leading hyphen is also rejected so the id cannot be parsed as a flag. Project ids are checked with `validate.check("project", ...)`.
- `create_secret` describes the secret first. If it already exists in this project, the handler returns `exists_owned` and does **not** add a version.
- `add_version` is the rotate path. Each successful call creates a new version.
- `delete_secret` is idempotent: a missing secret returns `ok` with `secret already absent`.
- Empty values, NUL bytes, and payloads larger than 64 KiB are rejected before `gcloud` runs.
- Commands always pass `--project=<ctx.project>` and `--quiet`. Reads use `--format=json`.

## Verify live

Use a throwaway secret id with the demo prefix. Do not print the secret value.

1. Enable `secretmanager.googleapis.com` if needed.
2. `create_secret` with a dummy value such as `DummyPass-123`. Confirm the secret exists and version 1 is enabled.
3. Re-run the same `create_secret`. Confirm status `exists_owned` and that the version count did not increase.
4. `add_version` with a second dummy value. Confirm version 2 exists and `latest` is version 2.
5. `access_secret`. Confirm the result has `length` and `fingerprint` only, matching `len(value)` and `sha256(value)`, and that logs/chat never show the dummy value.
6. `delete_secret` without approval must return `needs_approval` from the worker. After approval, confirm the secret is gone.
7. Re-run `delete_secret`. Confirm it succeeds as already absent.
8. Confirm a bad name such as `--flag` is rejected and never reaches `gcloud`.
9. Delete leftover secrets with the demo prefix.
