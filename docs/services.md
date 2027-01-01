# Services

- Cost is what the code declares. Google Cloud can still bill for `free` actions (storage, traffic).
- Maturity: `offline_tested` means offline tests pass. `experimental` is offered only when you name the service. `stable` means a saved live result, and nothing has that yet.
- `paid` and delete or public-access actions need your approval.
- All 85 actions with docs links: `python scripts/gen_service_table.py`

| Service | What it can do | Cost note | Maturity | Not supported and limits |
| --- | --- | --- | --- | --- |
| `artifacts` | create_repo, build_image, delete_repo | build paid, repo low | offline_tested | Docker repos only; builds in Cloud Build, not local Docker |
| `bigquery` | create_dataset, create_table, insert_json, export_table_gcs, delete_table, delete_dataset | low | offline_tested | Inserts up to 500 rows or 1 MB, re-runs can duplicate rows |
| `cloud_deploy` | list_pipelines, promote_release, rollback, create_pipeline | paid | experimental | create_pipeline returns `not_supported`; use an existing pipeline |
| `cloud_run` | deploy_service, update_env, get_url, delete_service | low, get_url free | offline_tested | Private by default; public access needs approval |
| `cloud_sql` | create_instance, create_database, create_user, set_authorized_network, import_sql, delete_instance | paid | offline_tested | Creates a small `db-f1-micro` with no public IP and delete protection |
| `compute` | create_vm, start_vm, stop_vm, get_external_ip, snapshot_disk, delete_vm | paid | offline_tested | Default `e2-micro`, Debian 12, no firewall tags |
| `dataflow` | launch_flex_template, list_jobs, cancel_job | paid | experimental | Google-provided Flex templates only |
| `dataproc` | submit_pyspark_batch, delete_dataproc_cluster | paid | experimental | No cluster create; the `.py` file must be in Cloud Storage |
| `firestore` | create_db, seed_docs, set_ttl, export_gcs, delete_db | low, delete free | offline_tested | Documents need explicit ids |
| `gke` | create_autopilot_cluster, helm_install, scale_deployment, delete_cluster | paid, bills while it exists | experimental | Autopilot only; up to 10 replicas; needs `helm` and `kubectl` for those steps |
| `iam` | create_sa, grant_role, grant_resource_role, delete_sa | free | offline_tested | Resource grants only on buckets, topics and secrets |
| `logging` | create_sink, list_sinks, delete_sink | free | offline_tested | Destination must exist; grant the sink's writer account after |
| `monitoring` | create_dashboard, create_alert, delete_dashboard, delete_alert | free | offline_tested | Storage, Pub/Sub, Firestore and Cloud Run targets; alerts have no notification channel |
| `pubsub` | create_topic, create_subscription, publish, pull, delete_topic, delete_subscription | free | offline_tested | Pull subscriptions only; messages cannot contain newlines |
| `secret_manager` | create_secret, add_version, access_secret, delete_secret | low | offline_tested | Never shows a value, only length and fingerprint; creating an existing secret adds no version |
| `storage` | create_bucket, upload_blob, set_lifecycle_rule, set_public_read, delete_file, delete_bucket | free | offline_tested | Deletes only empty buckets; upload does not overwrite |
| `vertex` | train_custom, deploy_endpoint, batch_predict, delete_endpoint, undeploy_model, delete_model | paid, bills while running | experimental | Small machine types only; training needs your container or package |
| `vpc` | create_network, create_subnet, list_subnets, create_firewall_rule, create_serverless_connector, delete_subnet, delete_firewall_rule, delete_serverless_connector, delete_network | free, connector paid | offline_tested | SSH from anywhere is refused |
