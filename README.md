# Cloud Orchestrator

Describe a backend in plain English. Cloud Orchestrator turns that request into a Google Cloud plan, checks the plan, and can create the resources in **your** project.

This is a bring-your-own-cloud tool. You clone it, sign in with your Google account, and point it at a project you control. It is not a public hosted service that runs on someone else's cloud.

**Last updated:** December 27, 2026

## What it is

You type a request such as "I need a place for files and a mailbox for events." The planner proposes an ordered plan. The guard checks that the plan is allowed. The worker runs only the steps that passed, using the Google Cloud CLI with your login.

After Swarm 2 integration, the day-to-day front door is a local web app: chat on the left, and Progress, Diagram, Results, and Cleanup on the right. The developer terminal prints emoji-tagged agent lines from the same event stream. `adk web` stays available as the developer UI.

Nothing in this README claims a live success rate. Maturity labels stay honest until a live eval in a real project promotes an action. No action is labeled `stable` yet.

## Architecture

```mermaid
flowchart TD
  you[You, in plain English] --> orch[Orchestrator]
  orch --> planner[Planner]
  planner --> registry[Action registry]
  planner --> guard[Guard]
  guard --> worker[Worker]
  worker --> registry
  worker --> cloud[Your Google Cloud project]
  planner --> events[Event bus]
  guard --> events
  worker --> events
  events --> web[Web app]
  events --> logs[Terminal logs]
```

The frozen contract lives in `orchestrator_core/`. Each Google Cloud service is a plugin under `orchestrator_core/services/`. The planner menu, the worker, and the table below all read that registry. More detail is in [docs/architecture.md](docs/architecture.md). The user-facing walkthrough is in [docs/USER_GUIDE.md](docs/USER_GUIDE.md).

## 5-minute quickstart

You need Python 3.11+, the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install), and a Google Cloud project with billing on.

From the git repo root, on macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
gcloud auth login
gcloud auth application-default login
./scripts/setup.sh --project YOUR_PROJECT_ID
python -m orchestrator_core.server
```

On Windows, activate with `.venv\Scripts\activate`, then run `python scripts/setup_cloud.py --project YOUR_PROJECT_ID` if the `.sh` wrapper is not executable.

`setup.sh` checks the tools and login, sets the project and quota project, writes `.env`, and asks before it enables any API. Full login notes are in [SETUP.md](SETUP.md).

Open [http://127.0.0.1:8080](http://127.0.0.1:8080). Describe what you want. Plan-only is the default until you ask it to create resources. Paid or destructive steps need explicit approval.

`python -m orchestrator_core.server` is the local web app (`orchestrator_core/server.py` and `web/`). Keep `adk web` for inspecting agents:

```bash
adk web cloud_orchestrator/agents
```

Chat through the `orchestrator` agent. The two servers use different default ports (`8080` and `8000`).

Developer terminal logs use `LOG_STYLE=pretty|plain|json`. Run the web app in one pane and watch the server terminal in another.

<!-- screenshot: web app empty state at http://127.0.0.1:8080 — chat on the left, Progress / Diagram / Results / Cleanup on the right. Capture a real screenshot after Swarm 2 merge. Do not invent an image. -->

> Screenshot placeholder: web app UI. Add a real capture of the empty state and of a finished run (Progress, Diagram, Results). No image is committed here.

<!-- screenshot: developer terminal during the same run — timestamped agent lines with secrets redacted. Capture a real screenshot after Swarm 2 merge. Do not invent an image. -->

> Screenshot placeholder: terminal logs. Add a real capture of the split-screen demo (web app + terminal). No image is committed here.

To remove a demo later:

```bash
./scripts/cleanup.sh --prefix demo
```

## Safety model

- Commands are argument lists. The worker does not build shell strings from chat text.
- Names are checked before any create or delete.
- `ALLOWED_PROJECTS` limits which projects this install may touch.
- `NAME_PREFIX` keeps demo resources findable and cleanable.
- `DRY_RUN=true` validates without creating.
- Paid or destructive actions need approval for that step.
- Secret values are not copied into results or logs.
- The guard is read-only. It does not enable APIs or create budgets.
- Local auth is Application Default Credentials. This setup does not create service-account key files.

## Maturity

| Label | Meaning |
| --- | --- |
| `stable` | Live-verified in a real Google Cloud project. Reserved for the morning live eval. Nothing in this tree is labeled `stable`. |
| `offline_tested` | Offline tests pass. Not yet proven live. |
| `experimental` | Offered only when you name that service. Needs extra setup. |

Until a live eval says otherwise, treat every action as `offline_tested` or `experimental`. Do not read `offline_tested` as "works on Google Cloud."

## Services

This table is generated from the registry:

```bash
python scripts/gen_service_table.py --write
```

The table below is generated from the plugins on this checkout. GKE, Vertex AI, Dataflow, Dataproc, and Cloud Deploy are **experimental** and **PAID**.

<!-- service-table:start -->
| Action | Summary | Cost | Maturity | Needs approval | Docs |
| --- | --- | --- | --- | --- | --- |
| `artifacts.build_image` | Build a container image with Cloud Build and push it to Artifact Registry (no local Docker) | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/builds/submit) [docs](https://cloud.google.com/build/docs/building/build-containers) [docs](https://cloud.google.com/sdk/gcloud/reference/artifacts/docker/images/describe) [docs](https://cloud.google.com/artifact-registry/docs/docker/names) |
| `artifacts.create_repo` | Create a Docker Artifact Registry repository | low | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/artifacts/repositories/create) [docs](https://cloud.google.com/artifact-registry/docs/repositories/create-repos) [docs](https://cloud.google.com/artifact-registry/docs/docker/names) |
| `artifacts.delete_repo` | Delete an Artifact Registry repository and its images | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/artifacts/repositories/delete) [docs](https://cloud.google.com/artifact-registry/docs/repositories/delete-repos) |
| `bigquery.create_dataset` | Create a BigQuery dataset in the plan region (or the given location) | low | offline_tested | no | [docs](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference) [docs](https://cloud.google.com/bigquery/docs/datasets) |
| `bigquery.create_table` | Create a BigQuery table from an inline schema such as id:STRING,n:INTEGER | low | offline_tested | no | [docs](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference) [docs](https://cloud.google.com/bigquery/docs/tables) |
| `bigquery.delete_dataset` | Delete a BigQuery dataset; set recursive=true to also delete its tables | low | offline_tested | yes | [docs](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference) [docs](https://cloud.google.com/bigquery/docs/managing-datasets) |
| `bigquery.export_table_gcs` | Export a BigQuery table to a Cloud Storage URI | low | offline_tested | no | [docs](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference) [docs](https://cloud.google.com/bigquery/docs/exporting-data) |
| `bigquery.insert_json` | Insert JSON rows into a BigQuery table through bq insert stdin (testing-sized batches) | low | offline_tested | no | [docs](https://cloud.google.com/bigquery/docs/reference/bq-cli-reference) [docs](https://cloud.google.com/bigquery/docs/streaming-data-into-bigquery) |
| `cloud_deploy.create_pipeline` | Create a Cloud Deploy delivery pipeline. Not supported yet: returns NOT_SUPPORTED. Create the pipeline outside this tool, then promote or roll back releases on that existing pipeline. | paid | experimental | yes | [docs](https://cloud.google.com/deploy/docs/create-pipeline) |
| `cloud_deploy.list_pipelines` | List existing Cloud Deploy delivery pipelines in a region. Use this before promote release or rollback. Does not create pipelines. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/deploy/delivery-pipelines/list) |
| `cloud_deploy.promote_release` | Promote an existing Cloud Deploy release to the next target or to to_target. The delivery pipeline must already exist. PAID because the rolled-out workload can bill. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/deploy/releases/promote) [docs](https://cloud.google.com/sdk/gcloud/reference/deploy/delivery-pipelines/describe) [docs](https://cloud.google.com/sdk/gcloud/reference/deploy/releases/describe) [docs](https://cloud.google.com/sdk/gcloud/reference/deploy/rollouts/list) |
| `cloud_deploy.rollback` | Roll back a Cloud Deploy target on an existing delivery pipeline. Destructive. Uses gcloud deploy targets rollback. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/deploy/targets/rollback) [docs](https://cloud.google.com/sdk/gcloud/reference/deploy/delivery-pipelines/describe) |
| `cloud_run.delete_service` | Delete a Cloud Run service | low | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/run/services/delete) [docs](https://cloud.google.com/run/docs/managing/services) |
| `cloud_run.deploy_service` | Deploy a Cloud Run service from a container image (private by default) | low | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/run/deploy) [docs](https://cloud.google.com/run/docs/deploying) |
| `cloud_run.get_url` | Read the HTTPS URL of a Cloud Run service | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/run/services/describe) |
| `cloud_run.update_env` | Add or change environment variables on an existing Cloud Run service | low | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/run/services/update) [docs](https://cloud.google.com/run/docs/configuring/services/environment-variables) |
| `cloud_sql.create_database` | Create a database on an existing Cloud SQL instance (paid instance). | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/sql/databases/create) |
| `cloud_sql.create_instance` | Create a smallest-tier Cloud SQL instance (paid). Password is set through the Admin API, never argv. | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/sql/instances/create) [docs](https://cloud.google.com/sql/docs/postgres/admin-api/rest/v1/users/update) [docs](https://cloud.google.com/sql/docs/postgres/instance-settings) |
| `cloud_sql.create_user` | Create a Cloud SQL user. Password is sent in the Admin API body, never argv. | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/sql/users/list) [docs](https://cloud.google.com/sql/docs/postgres/admin-api/rest/v1/users/insert) |
| `cloud_sql.delete_instance` | Delete a Cloud SQL instance after clearing deletion protection (paid, destructive). | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/sql/instances/delete) |
| `cloud_sql.import_sql` | Import a SQL dump from Cloud Storage into a Cloud SQL instance (paid). | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/sql/import/sql) |
| `cloud_sql.set_authorized_network` | Add one IPv4 authorized network and enable public IP if needed (paid). | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/sql/instances/patch) [docs](https://cloud.google.com/sql/docs/postgres/authorize-networks) |
| `compute.create_vm` | Create a Compute Engine VM (e2-micro only, Debian 12, no firewall tags) | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/instances/create) [docs](https://cloud.google.com/sdk/gcloud/reference/compute/instances/describe) |
| `compute.delete_vm` | Delete a Compute Engine VM | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/instances/delete) |
| `compute.get_external_ip` | Read a VM external IP from instances describe | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/instances/describe) |
| `compute.snapshot_disk` | Snapshot a VM boot disk | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/instances/describe) [docs](https://cloud.google.com/sdk/gcloud/reference/compute/disks/snapshot) [docs](https://cloud.google.com/sdk/gcloud/reference/compute/snapshots/describe) |
| `compute.start_vm` | Start a stopped Compute Engine VM | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/instances/start) [docs](https://cloud.google.com/sdk/gcloud/reference/compute/instances/describe) |
| `compute.stop_vm` | Stop a running Compute Engine VM | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/instances/stop) [docs](https://cloud.google.com/sdk/gcloud/reference/compute/instances/describe) |
| `dataflow.cancel_job` | Cancel a running Dataflow job by job ID or job name. Stops a paid data pipeline. Destructive. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/dataflow/jobs/cancel) [docs](https://cloud.google.com/sdk/gcloud/reference/dataflow/jobs/describe) [docs](https://cloud.google.com/sdk/gcloud/reference/dataflow/jobs/list) |
| `dataflow.launch_flex_template` | Launch a Google-provided Dataflow Flex template for a data pipeline (Pub/Sub to BigQuery, GCS to BigQuery, and other provided templates). PAID: workers bill while the job runs. Experimental; name Dataflow to use it. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/dataflow/flex-template/run) [docs](https://cloud.google.com/dataflow/docs/guides/templates/provided-templates) |
| `dataflow.list_jobs` | List Dataflow jobs for a data pipeline in this project and region. Read-only, still marked PAID because Dataflow is a paid service. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/dataflow/jobs/list) |
| `dataproc.delete_dataproc_cluster` | Delete an existing Dataproc cluster. Does not create clusters. PAID/destructive; use this to stop cluster billing. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/dataproc/clusters/delete) [docs](https://cloud.google.com/sdk/gcloud/reference/dataproc/clusters/describe) |
| `dataproc.submit_pyspark_batch` | Submit a Dataproc Serverless PySpark batch (Spark batch job) from a gs:// .py file. No cluster to manage. PAID while the batch runs. Experimental; name Dataproc or Spark batch to use it. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/dataproc/batches/submit/pyspark) [docs](https://cloud.google.com/dataproc-serverless/docs/guides/spark) [docs](https://cloud.google.com/sdk/gcloud/reference/dataproc/batches/describe) |
| `firestore.create_db` | Create a Firestore Native database; (default) and multi-region IDs such as nam5 are allowed | low | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/firestore/databases/create) [docs](https://cloud.google.com/firestore/docs/manage-databases) [docs](https://cloud.google.com/firestore/docs/locations) |
| `firestore.delete_db` | Delete a Firestore database, including (default) when delete protection is off | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/firestore/databases/delete) [docs](https://cloud.google.com/firestore/docs/manage-databases) |
| `firestore.export_gcs` | Export Firestore documents to a Cloud Storage bucket | low | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/firestore/export) [docs](https://cloud.google.com/firestore/docs/manage-data/export-import) |
| `firestore.seed_docs` | Write documents with explicit IDs into a Firestore collection (idempotent set) | low | offline_tested | no | [docs](https://cloud.google.com/python/docs/reference/firestore/latest/google.cloud.firestore_v1.client.Client) [docs](https://cloud.google.com/firestore/docs/manage-data/add-data) [docs](https://firebase.google.com/docs/firestore/quotas) |
| `firestore.set_ttl` | Enable a TTL policy on one collection-group field | low | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/firestore/fields/ttls/update) [docs](https://cloud.google.com/firestore/docs/ttl) |
| `gke.create_autopilot_cluster` | Create a GKE Autopilot cluster to run a container cluster on Google Kubernetes Engine. PAID: clusters bill while they exist. Needs approval. Experimental. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/container/clusters/create-auto) [docs](https://cloud.google.com/sdk/gcloud/reference/container/clusters/describe) |
| `gke.delete_cluster` | Delete a GKE cluster. Destructive and PAID. Needs approval. Experimental. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/container/clusters/delete) [docs](https://cloud.google.com/sdk/gcloud/reference/container/clusters/describe) |
| `gke.helm_install` | Install a Helm chart onto a GKE cluster. Release name is separate from the chart. Supports oci:// charts and HTTPS repo charts. PAID. Needs approval. Experimental. | paid | experimental | yes | [docs](https://helm.sh/docs/helm/helm_upgrade/) [docs](https://cloud.google.com/sdk/gcloud/reference/container/clusters/get-credentials) [docs](https://helm.sh/docs/intro/install/) |
| `gke.scale_deployment` | Scale a Kubernetes Deployment on a GKE cluster to a replica count (0-10). PAID. Needs approval. Experimental. | paid | experimental | yes | [docs](https://kubernetes.io/docs/reference/kubectl/generated/kubectl_scale/) [docs](https://cloud.google.com/sdk/gcloud/reference/container/clusters/get-credentials) |
| `iam.create_sa` | Create a service account in the project | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/create) [docs](https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/list) [docs](https://cloud.google.com/iam/docs/service-accounts-create) |
| `iam.delete_sa` | Delete a service account from the project | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/delete) [docs](https://cloud.google.com/sdk/gcloud/reference/iam/service-accounts/list) |
| `iam.grant_resource_role` | Grant an IAM role on a bucket, Pub/Sub topic, or secret | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/add-iam-policy-binding) [docs](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/get-iam-policy) [docs](https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/add-iam-policy-binding) [docs](https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/get-iam-policy) [docs](https://cloud.google.com/sdk/gcloud/reference/secrets/add-iam-policy-binding) [docs](https://cloud.google.com/sdk/gcloud/reference/secrets/get-iam-policy) |
| `iam.grant_role` | Grant a project-level IAM role to a member | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/projects/add-iam-policy-binding) [docs](https://cloud.google.com/sdk/gcloud/reference/projects/get-iam-policy) |
| `logging.create_sink` | Create a Cloud Logging sink that routes matching logs to an existing destination | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/logging/sinks/create) [docs](https://cloud.google.com/logging/docs/export/configure_export_v2) [docs](https://cloud.google.com/sdk/gcloud/reference/logging/sinks/describe) |
| `logging.delete_sink` | Delete a Cloud Logging sink | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/logging/sinks/delete) [docs](https://cloud.google.com/logging/docs/export/configure_export_v2) [docs](https://cloud.google.com/sdk/gcloud/reference/logging/sinks/describe) |
| `logging.list_sinks` | List Cloud Logging sinks in the current project | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/logging/sinks/list) |
| `monitoring.create_alert` | Create a threshold alert on a plan resource metric; skip if a policy with the same display name already exists | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/monitoring/policies/create) [docs](https://cloud.google.com/sdk/gcloud/reference/monitoring/policies/list) [docs](https://cloud.google.com/monitoring/alerts/using-alerting-api) [docs](https://cloud.google.com/monitoring/api/metrics_gcp) |
| `monitoring.create_dashboard` | Create a Monitoring dashboard for the plan's Storage, Pub/Sub, and Firestore resources; Cloud Run charts only when a service is named | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/create) [docs](https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/list) [docs](https://cloud.google.com/monitoring/dashboards/api-examples) [docs](https://cloud.google.com/monitoring/api/metrics_gcp) |
| `monitoring.delete_dashboard` | Delete a Monitoring dashboard by display name or dashboard id | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/delete) [docs](https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/list) |
| `pubsub.create_subscription` | Create a pull subscription on an existing Pub/Sub topic (global, no region needed) | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/pubsub/subscriptions/create) |
| `pubsub.create_topic` | Create a Pub/Sub topic (global, no region needed) | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/create) |
| `pubsub.delete_subscription` | Delete a Pub/Sub subscription | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/pubsub/subscriptions/delete) |
| `pubsub.delete_topic` | Delete a Pub/Sub topic | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/delete) |
| `pubsub.publish` | Publish one message to an existing Pub/Sub topic | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/publish) |
| `pubsub.pull` | Pull messages from a Pub/Sub subscription | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/pubsub/subscriptions/pull) |
| `secret_manager.access_secret` | Access a secret version and return only length and SHA-256 fingerprint | low | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/secrets/versions/access) [docs](https://cloud.google.com/secret-manager/docs/access-secret-version) |
| `secret_manager.add_version` | Add a new Secret Manager version from stdin | low | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/secrets/versions/add) [docs](https://cloud.google.com/secret-manager/docs/add-secret-version) |
| `secret_manager.create_secret` | Create a Secret Manager secret and store the first version from stdin | low | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/secrets/create) [docs](https://cloud.google.com/secret-manager/docs/creating-and-accessing-secrets) [docs](https://cloud.google.com/sdk/gcloud/reference/secrets/describe) |
| `secret_manager.delete_secret` | Delete a Secret Manager secret and all of its versions | low | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/secrets/delete) [docs](https://cloud.google.com/secret-manager/docs/delete-secrets) [docs](https://cloud.google.com/sdk/gcloud/reference/secrets/describe) |
| `storage.create_bucket` | Create a Cloud Storage bucket with uniform access and public-access prevention | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/create) [docs](https://cloud.google.com/storage/docs/naming-buckets) [docs](https://cloud.google.com/storage/docs/uniform-bucket-level-access) [docs](https://cloud.google.com/storage/docs/public-access-prevention) |
| `storage.delete_bucket` | Delete an empty Cloud Storage bucket (requires approval) | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/delete) [docs](https://cloud.google.com/storage/docs/deleting-buckets) |
| `storage.set_lifecycle_rule` | Set lifecycle rules that delete aged objects or extra noncurrent versions | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/update) [docs](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/describe) [docs](https://cloud.google.com/storage/docs/lifecycle) |
| `storage.set_public_read` | Make bucket objects publicly readable (requires approval) | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/update) [docs](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/add-iam-policy-binding) [docs](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/get-iam-policy) [docs](https://cloud.google.com/storage/docs/access-control/making-data-public) [docs](https://cloud.google.com/storage/docs/public-access-prevention) |
| `storage.upload_blob` | Upload a local file to a Cloud Storage bucket | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/storage/cp) [docs](https://cloud.google.com/sdk/gcloud/reference/storage/objects/describe) [docs](https://cloud.google.com/storage/docs/naming-objects) |
| `vertex.batch_predict` | Run Vertex AI batch prediction to score a dataset and write predictions to Cloud Storage. PAID. Needs approval. Experimental. Uses the Vertex Python client because GA gcloud has no ai batch-prediction-jobs command. | paid | experimental | yes | [docs](https://cloud.google.com/vertex-ai/docs/predictions/get-batch-predictions) [docs](https://cloud.google.com/sdk/gcloud/reference/ai/models/list) |
| `vertex.delete_endpoint` | Undeploy models and delete a Vertex AI endpoint. Destructive and PAID. Needs approval. Experimental. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/describe) [docs](https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/undeploy-model) [docs](https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/delete) [docs](https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/list) |
| `vertex.deploy_endpoint` | Serve predictions from a Vertex AI endpoint: upload a model if needed, create the endpoint, and deploy with one replica. PAID: endpoints bill while deployed. Needs approval. Experimental. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/ai/models/upload) [docs](https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/create) [docs](https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/deploy-model) [docs](https://cloud.google.com/sdk/gcloud/reference/ai/endpoints/describe) [docs](https://cloud.google.com/vertex-ai/docs/predictions/pre-built-containers) |
| `vertex.train_custom` | Train a model with a Vertex AI custom job. PAID: training bills while the job runs. Needs approval. Experimental. Pass a custom container_image_uri, or python_package_uris with python_module and executor_image_uri. Does not use python_package_uri. | paid | experimental | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/ai/custom-jobs/create) [docs](https://cloud.google.com/sdk/gcloud/reference/ai/custom-jobs/list) [docs](https://cloud.google.com/vertex-ai/docs/training/pre-built-containers) |
| `vpc.create_firewall_rule` | Create a VPC firewall rule; SSH from 0.0.0.0/0 or ::/0 is refused | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/firewall-rules/create) |
| `vpc.create_network` | Create a VPC network (custom subnet mode by default) | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/networks/create) [docs](https://cloud.google.com/vpc/docs/vpc) |
| `vpc.create_serverless_connector` | Create a Serverless VPC Access connector (PAID; smallest e2-micro size) | paid | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/networks/vpc-access/connectors/create) [docs](https://cloud.google.com/vpc/docs/configure-serverless-vpc-access) |
| `vpc.create_subnet` | Create a subnet on a custom-mode VPC network | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/networks/subnets/create) |
| `vpc.delete_network` | Delete a VPC network (fails if subnets, routes, or other resources remain) | free | offline_tested | yes | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/networks/delete) |
| `vpc.list_subnets` | List VPC subnets, optionally filtered by network and region | free | offline_tested | no | [docs](https://cloud.google.com/sdk/gcloud/reference/compute/networks/subnets/list) |
<!-- service-table:end -->

### Swarm 2 experimental paid services

These services are out of the default path. The planner offers an experimental action only when you name that service. Every action below is `experimental` and `PAID`, and needs explicit approval. Writing the plugins costs $0. Live use bills your project. None of these are `stable`.

| Service | Cost | Maturity | Notes |
| --- | --- | --- | --- |
| GKE | paid | experimental | Autopilot clusters, Helm, scale, delete. Clusters bill while they exist. |
| Vertex AI | paid | experimental | Custom training, endpoints, batch predict, delete endpoint. |
| Dataflow | paid | experimental | Google-provided Flex templates only. Custom templates are `not_supported`. |
| Dataproc | paid | experimental | Serverless PySpark submit; cluster delete. Local `.py` paths are `not_supported`. |
| Cloud Deploy | paid | experimental | List, promote, rollback on an existing pipeline. Creating a pipeline is `not_supported`. |

## Limits

- It runs against one Google Cloud project at a time, using your login.
- Plan-only does not create the backend. Creation is a separate, approved step.
- Experimental services such as GKE, Vertex training, Dataflow, Dataproc, and Cloud Deploy are out of the default path. They are experimental and paid.
- The web app, conversation cards, interactive diagram, and terminal logs are part of this checkout.
- Live pass rates: <!-- fill after live eval -->
- Live resource checks from the last eval: <!-- fill after live eval -->

## How it was tested

Offline tests use a fake Google Cloud CLI. They do not call Gemini or a real project. Run them with `python -m pytest -q`. How those tests work, and what broke when the overnight branches were combined, is in [docs/TESTING.md](docs/TESTING.md).

Live numbers belong only in your own `evals/results/` files after you run the eval harness. This README leaves those figures blank on purpose: <!-- fill after live eval -->

## More

- [docs/USER_GUIDE.md](docs/USER_GUIDE.md) — where to go, what you will see, results, diagram, cleanup, and cost
- [SETUP.md](SETUP.md) — install, login, billing, Gemini
- [docs/architecture.md](docs/architecture.md) — components and statuses
- [docs/TESTING.md](docs/TESTING.md) — offline tests, live eval, and integration fixes
- [docs/session_state.md](docs/session_state.md) — session keys
- [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) — short demo outline, including the web app and terminal split screen
- [docs/LIVE_TEST_CHECKLIST.md](docs/LIVE_TEST_CHECKLIST.md) — morning live checks
- [docs/deploy_own_cloud_run.md](docs/deploy_own_cloud_run.md) — optional Cloud Run + IAP in your project
- [CHANGELOG.md](CHANGELOG.md) — Swarm 1 findings and Swarm 2 additions
- [PLAN.md](PLAN.md) — the swarm plan
