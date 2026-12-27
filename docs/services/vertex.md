# Vertex AI (`vertex`)

Plugin: `orchestrator_core/services/vertex.py`

All actions are `cost=paid`, `maturity=experimental`, and need explicit approval. Nothing here is `stable`. Training jobs and endpoints bill while they run.

Planner phrases this plugin is meant to match: **train a model**, **serve predictions**, Vertex AI.

The worker enables `aiplatform.googleapis.com` (and `storage.googleapis.com` for artifact and batch URIs). This plugin never enables APIs, never prints, and never returns secrets.

| Action | Params | Cost | Maturity | Destructive | Docs |
|---|---|---|---|---|---|
| `vertex.train_custom` | `job_name`, `container_image_uri` **or** (`python_package_uris`, `python_module`, `executor_image_uri`), `machine_type` (default `e2-standard-4`), `region` | paid | experimental | no | [custom-jobs create](https://cloud.google.com/sdk/gcloud/reference/ai/custom-jobs/create) |
| `vertex.deploy_endpoint` | `endpoint`, `model_display_name`, `artifact_uri`, `serving_container_image_uri` (default sklearn 1.6 CPU), `machine_type` (default `n1-standard-2`), `region` | paid | experimental | no | [models upload](https://cloud.google.com/sdk/gcloud/reference/ai/models/upload), [deploy-model](https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/deploy-model) |
| `vertex.batch_predict` | `job_name`, `model` (id or display name), `input_uri`, `output_uri`, `machine_type`, `region` | paid | experimental | no | [batch predictions](https://cloud.google.com/vertex-ai/docs/predictions/get-batch-predictions) |
| `vertex.delete_endpoint` | `endpoint` (display name or numeric id), `region` | paid | experimental | **yes** | [endpoints delete](https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/delete) |

## Behavior

- Display names must start with a letter and use letters, digits, `.`, `_`, or `-`.
- GCS URIs must be `gs://` plus a valid bucket name.
- Every `gcloud` command includes `--project=<ctx.project>` and `--quiet`. Reads use `--format=json`.
- Training uses `--python-package-uris` (plural). The old SDK argument `python_package_uri` is not accepted.
- Prebuilt sklearn/XGBoost **training** images have ended availability, so `train_custom` requires a custom `container_image_uri` or an explicit executor image plus package URIs. See [prebuilt training containers](https://cloud.google.com/vertex-ai/docs/training/pre-built-containers).
- Default serving image is `us-docker.pkg.dev/vertex-ai/prediction/sklearn-cpu.1-6:latest` ([prebuilt prediction containers](https://cloud.google.com/vertex-ai/docs/predictions/pre-built-containers)).
- `deploy_endpoint` uploads the model if needed, creates the endpoint if needed, and deploys with min=max=1 replica.
- Re-running train or deploy returns `exists_owned` when the job or served model is already present.
- `gcloud ai batch-prediction-jobs` is **not** in the GA `gcloud ai` group on SDK 596.0.2, so batch prediction uses `google-cloud-aiplatform` 1.96.0. `inspect.signature` on that version: `BatchPredictionJob.create(job_display_name, model_name, ..., gcs_source=None, gcs_destination_prefix=None, machine_type=None, starting_replica_count=None, max_replica_count=None, project=None, location=None, sync=True, ...)`.
- If `google-cloud-aiplatform` is missing, batch prediction returns `not_supported` with `pip install` steps.
- `delete_endpoint` undeploys every deployed model, then deletes the endpoint. A missing endpoint returns `deleted`.
- Allowed machine types are small on purpose: training `e2-standard-4` or `n1-standard-4`; serving/batch `n1-standard-2` or `n1-standard-4`.

## Verify live

These checks need a billed project, `--include-paid`, and cleanup immediately after:

1. Train a tiny custom container job. Confirm the job appears in `gcloud ai custom-jobs list`.
2. Re-run the same train step and confirm `exists_owned`.
3. Upload a sklearn artifact and deploy an endpoint with one replica. Confirm the endpoint serves.
4. Re-run deploy and confirm `exists_owned`.
5. Run a tiny batch prediction to a GCS prefix. Confirm output files appear.
6. Delete the endpoint. Confirm a second delete is still `deleted`. Also delete leftover models and buckets.
7. Confirm a paid step is refused until the user approves it.
8. Confirm a name with a space or a leading `--` is rejected before any API call.
