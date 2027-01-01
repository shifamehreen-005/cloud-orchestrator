"""Every delete that can say "already gone" says it for Google's real 404, and never for "no access"."""

import pytest

from orchestrator_core.registry import RunContext, discover, get
from orchestrator_core.testing import fake_runner

discover()
ACCOUNT = "This command is authenticated as someone@example.com which is the active account specified by the [core/account] property."
GCLOUD_404 = "ERROR: (gcloud.x) NOT_FOUND: Requested entity was not found. " + ACCOUNT
GCLOUD_403 = "ERROR: (gcloud.x) PERMISSION_DENIED: Permission denied on resource (or it may not exist). " + ACCOUNT
SQL_403 = "ERROR: (gcloud.sql.instances.describe) There was no instance found at projects/demo-project/instances/a or you are not authorized to access it."
BQ_404 = "BigQuery error in show operation: Not found: Dataset demo-project:sales"
BQ_403 = "BigQuery error in show operation: Access Denied: Dataset demo-project:not_found: Permission denied. The dataset was not found."

DELETES = [
    ("artifacts.delete_repo", {"repository": "db-credentials", "location": "us-central1"}, GCLOUD_404, GCLOUD_403),
    ("bigquery.delete_dataset", {"dataset": "sales"}, BQ_404, BQ_403),
    ("bigquery.delete_table", {"dataset": "sales", "table": "rows"}, BQ_404, BQ_403),
    ("cloud_run.delete_service", {"service": "login-app"}, "ERROR: (gcloud.run.services.describe) Cannot find service [login-app]", GCLOUD_403),
    ("cloud_sql.delete_instance", {"instance": "db-credentials"}, GCLOUD_404, SQL_403),
    ("compute.delete_vm", {"instance": "login", "zone": "us-central1-a"},
     "ERROR: (gcloud.compute.instances.delete) Could not fetch resource:\n - The resource 'projects/p/zones/z/instances/login' was not found",
     "ERROR: (gcloud.compute.instances.delete) Could not fetch resource:\n - Required 'compute.instances.get' permission for 'projects/p/zones/z/instances/not-found'"),
    ("firestore.delete_db", {"database": "credentials"}, GCLOUD_404, GCLOUD_403 + " Trace 404a."),
    ("gke.delete_cluster", {"cluster": "login-app", "region": "us-central1"},
     f"ERROR: (gcloud.container.clusters.describe) ResponseError: code=404, message=Not found: projects/p/locations/r/clusters/login-app. {ACCOUNT}",
     "ERROR: (gcloud.container.clusters.describe) ResponseError: code=403, message=Required permission for clusters/not-found. It was not found."),
    ("logging.delete_sink", {"sink": "login"}, GCLOUD_404, GCLOUD_403),
    ("monitoring.delete_dashboard", {"dashboard_id": "projects/demo-project/dashboards/abc"}, GCLOUD_404, GCLOUD_403),
    ("monitoring.delete_alert", {"policy": "123"}, GCLOUD_404, GCLOUD_403),
    ("pubsub.delete_topic", {"topic": "login"}, GCLOUD_404, GCLOUD_403),
    ("pubsub.delete_subscription", {"subscription": "login"}, GCLOUD_404, GCLOUD_403),
    ("secret_manager.delete_secret", {"secret_id": "db-credentials"}, GCLOUD_404, GCLOUD_403),
    ("storage.delete_bucket", {"bucket": "demo-not-found"},
     "ERROR: (gcloud.storage.buckets.delete) gs://demo-not-found not found: 404.",
     "ERROR: (gcloud.storage.buckets.delete) [a@b.c] does not have permission to access b instance [demo-not-found] (or it may not exist): no"),
    ("storage.delete_file", {"bucket": "demo-photos", "file": "a.txt"},
     "ERROR: (gcloud.storage.rm) The following URLs matched no objects or files:\ngs://demo-photos/a.txt",
     "ERROR: (gcloud.storage.rm) [a@b.c] does not have permission to access b instance [not found] (or it may not exist): no"),
    ("vertex.delete_endpoint", {"endpoint": "123", "region": "us-central1"}, GCLOUD_404, GCLOUD_403),
    ("vpc.delete_firewall_rule", {"name": "login"},
     "ERROR: (gcloud.compute.firewall-rules.delete) Could not fetch resource:\n - The resource 'projects/p/global/firewalls/login' was not found",
     "ERROR: (gcloud.compute.firewall-rules.delete) Could not fetch resource:\n - Required 'compute.firewalls.get' permission for 'projects/p/global/firewalls/a'. It was not found."),
]


def _delete(name, params, text):
    action = get(name)
    with fake_runner() as cloud:
        cloud.on("gcloud", returncode=1, stderr=text).on("bq", returncode=1, stdout=text)
        return action.handler(action.params.model_validate(params), RunContext("demo-project", "us-central1", approved=frozenset({name})))


@pytest.mark.parametrize("name,params,gone,no_access", DELETES, ids=[row[0] for row in DELETES])
def test_a_real_404_is_already_gone_and_no_access_is_not(name, params, gone, no_access):
    assert _delete(name, params, gone).ok
    assert not _delete(name, params, no_access).ok
    assert not _delete(name, params, "ERROR: gcloud crashed (ServerNotFoundError): Unable to find the server at x.googleapis.com, not found").ok


def test_a_running_job_whose_name_says_already_is_not_finished():
    action = get("dataflow.cancel_job")
    job = "2026-12-30_01_02_03-123456789"
    with fake_runner() as cloud:
        cloud.on("gcloud", "dataflow", "jobs", "describe", stdout='{"id": "%s", "name": "already-moved", "currentState": "JOB_STATE_RUNNING"}' % job)
        cloud.on("gcloud", "dataflow", "jobs", "cancel", returncode=1, stderr="Failed to cancel job [already-moved]: UNAVAILABLE")
        done = action.handler(action.params(job_id=job, region="us-central1"),
                              RunContext("demo-project", "us-central1", approved=frozenset({"dataflow.cancel_job"})))
    assert not done.ok
