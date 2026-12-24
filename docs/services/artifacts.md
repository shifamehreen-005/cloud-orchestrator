# Artifact Registry and Cloud Build

Plugin: `orchestrator_core/services/artifacts.py`

Maturity for every action is `offline_tested`. Nothing here is `stable` until a live eval passes.

The worker enables APIs. Handlers never call `gcloud services enable`. Builds use `gcloud builds submit --tag=...` so Cloud Build runs the Dockerfile remotely. Local Docker is not used.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `artifacts.create_repo` | `repository` (required), `location` (defaults to `ctx.region`), `description` (optional) | low | offline_tested | [gcloud artifacts repositories create](https://cloud.google.com/sdk/gcloud/reference/artifacts/repositories/create), [Create standard repositories](https://cloud.google.com/artifact-registry/docs/repositories/create-repos) |
| `artifacts.build_image` | `repository`, `image`, `source` (local directory with a `Dockerfile`), `tag` (default `latest`), `location` (defaults to `ctx.region`) | paid | offline_tested | [gcloud builds submit](https://cloud.google.com/sdk/gcloud/reference/builds/submit), [Build container images](https://cloud.google.com/build/docs/building/build-containers) |
| `artifacts.delete_repo` | `repository`, `location` (defaults to `ctx.region`) | free, destructive | offline_tested | [gcloud artifacts repositories delete](https://cloud.google.com/sdk/gcloud/reference/artifacts/repositories/delete), [Delete repositories](https://cloud.google.com/artifact-registry/docs/repositories/delete-repos) |

APIs the worker must enable on create:

- `artifacts.create_repo`: `artifactregistry.googleapis.com`
- `artifacts.build_image`: `cloudbuild.googleapis.com`, `artifactregistry.googleapis.com`, `storage.googleapis.com` (Cloud Build stages source in Cloud Storage)
- `artifacts.delete_repo`: `artifactregistry.googleapis.com`

`artifacts.build_image` is PAID (Cloud Build minutes) and needs explicit approval. `artifacts.delete_repo` is destructive and needs explicit approval.

Repository IDs are validated with the frozen `resource` name rule: start with a lowercase letter, then lowercase letters, digits, or hyphens, max 63 characters.

## What to verify live

1. Create a Docker repository in the demo project and confirm `gcloud artifacts repositories describe` shows format `DOCKER`.
2. Re-run create and confirm the plugin returns `exists_owned` without a second repository.
3. Build a tiny image from a local directory that contains a `Dockerfile` with `gcloud builds submit --tag=LOCATION-docker.pkg.dev/PROJECT/REPO/IMAGE:TAG` and confirm the image appears in Artifact Registry. Do not use local Docker.
4. Re-run the same build and confirm `exists_owned` and that no second Cloud Build is started.
5. Confirm Cloud Build used the repository location as `--region` for a regional repository such as `us-central1`.
6. Delete the repository with approval, then re-run delete and confirm it is treated as already gone.
7. Confirm a bad name such as `Bad_Repo` or `--flag` is rejected before any `gcloud` call.
8. Confirm Cloud Build minutes and Artifact Registry storage stay within the budget, then delete leftover repositories.
9. Confirm the Cloud Build service account can push to the new Artifact Registry repository. If the push is denied, grant Artifact Registry Writer; do not mark the action `stable` until that live path works.
