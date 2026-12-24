# Cloud Monitoring (`monitoring`)

Plugin: `orchestrator_core/services/monitoring.py`  
API enabled by the worker: `monitoring.googleapis.com`  
Maturity for every action: `offline_tested` (not live-verified).

Dashboards chart the plan's real resources. Cloud Run charts are added only when `cloud_run_service` is set. A dashboard or alert whose display name already exists in the project is skipped (`exists_owned`). Alerting uses GA `gcloud monitoring policies`, so this plugin does not need the alpha/beta components or `google-cloud-monitoring`.

## Actions

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `monitoring.create_dashboard` | `display_name`, optional `bucket`, `topic`, `firestore_database`, `cloud_run_service`, `cloud_run_region` | free | offline_tested | [dashboards create](https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/create), [dashboards list](https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/list), [dashboard examples](https://cloud.google.com/monitoring/dashboards/api-examples), [metrics](https://cloud.google.com/monitoring/api/metrics_gcp) |
| `monitoring.create_alert` | `display_name`, one of `bucket` / `topic` / `firestore_database` / `cloud_run_service`, optional `cloud_run_region`, `threshold_value` (default 0), `duration_seconds` (default 300, multiple of 60), `comparison` (`COMPARISON_GT` or `COMPARISON_LT`) | free | offline_tested | [policies create](https://cloud.google.com/sdk/gcloud/reference/monitoring/policies/create), [policies list](https://cloud.google.com/sdk/gcloud/reference/monitoring/policies/list), [alerting API](https://cloud.google.com/monitoring/alerts/using-alerting-api) |
| `monitoring.delete_dashboard` | `display_name` and/or `dashboard_id` (destructive; needs approval) | free | offline_tested | [dashboards delete](https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/delete), [dashboards list](https://cloud.google.com/sdk/gcloud/reference/monitoring/dashboards/list) |

At least one chart/alert target is required. Names are validated before any `gcloud` call. Display names must start with a letter or digit.

## Metrics used

| Chart | Metric | Why this one |
|---|---|---|
| Bucket objects | `storage.googleapis.com/storage/object_count` | GA object count on `gcs_bucket`. Measured about once a day. Empty buckets emit no series. |
| Pub/Sub messages | PromQL count of `pubsub.googleapis.com/topic/message_sizes` (`message_sizes_count`) | Official published-message count. `topic/send_message_operation_count` is deprecated. `ALIGN_COUNT` is invalid on the DISTRIBUTION metric `topic/message_sizes`. Topic alerts use GA INT64 `topic/send_request_count` because threshold conditions need a numeric filter. |
| Firestore writes | `firestore.googleapis.com/document/write_ops_count` | GA writes on `firestore.googleapis.com/Database`, so a named database (including `(default)`) can be filtered. |
| Cloud Run requests | `run.googleapis.com/request_count` | Added only when `cloud_run_service` is provided. |

## Verify live

1. Create a bucket, topic, and Firestore database, then `monitoring.create_dashboard` with those names. Confirm the three charts appear and no Cloud Run chart is present.
2. Re-run the same create. Expect `exists_owned` and still one dashboard with that display name.
3. Pass `cloud_run_service` only after a Cloud Run service exists. Confirm the extra chart.
4. Create an alert on Firestore writes. Confirm the policy exists and has no notification channel unless one is added later.
5. Re-run the alert create. Expect `exists_owned`.
6. Delete the dashboard (approve the destructive step). Re-run delete. Expect `ok` / already absent.
7. Confirm Monitoring API `monitoring.googleapis.com` was enabled by the worker, not by this plugin.
8. Confirm metric series actually show data after traffic; empty new resources may chart as "no data" until the first sample.
