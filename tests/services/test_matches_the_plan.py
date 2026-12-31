"""A piece that is already there but not as the plan says is never reported as fine."""

from __future__ import annotations

import base64
import hashlib
import json

import pytest

from orchestrator_core.registry import RunContext, discover, get
from orchestrator_core.results import Status
from orchestrator_core.services import cloud_sql, vertex
from orchestrator_core.testing import fake_runner

P, R = "demo-proj-1", "us-central1"
CTX = RunContext(project=P, region=R)
TAKEN = {"returncode": 1, "stderr": "ERROR: ALREADY_EXISTS: it already exists. HTTPError 409"}
FW = {"name": "web", "network": "app-net", "allow": ["tcp:443"], "source_ranges": ["10.0.0.0/8"]}
FW_NOW = {
    "network": f"https://x/projects/{P}/global/networks/app-net", "direction": "INGRESS", "disabled": False,
    "allowed": [{"IPProtocol": "tcp", "ports": ["443"]}], "sourceRanges": ["10.0.0.0/8"],
}
CONN = {"connector": "app-conn", "network": "app-net", "range": "10.8.0.0/28"}
CONN_NOW = {"network": "app-net", "ipCidrRange": "10.8.0.0/28", "machineType": "e2-micro", "minInstances": 2, "maxInstances": 3}
SINK = {"sink": "errors", "dest_type": "storage", "dest_id": "demo-logs", "log_filter": "severity>=ERROR"}
SINK_NOW = {"name": "errors", "destination": "storage.googleapis.com/demo-logs", "filter": "severity>=ERROR"}
ALERT = {"display_name": "busy", "topic": "events", "threshold_value": 5}
ALERT_NOW = {
    "name": "policies/1", "displayName": "busy",
    "conditions": [{"conditionThreshold": {
        "filter": 'metric.type="pubsub.googleapis.com/topic/send_request_count" AND resource.type="pubsub_topic" AND resource.labels.topic_id="events"',
        "comparison": "COMPARISON_GT", "thresholdValue": 5, "duration": "300s"}}],
}
BUCKET_CHART = {"title": "Bucket objects (demo-a)", "xyChart": {"dataSets": [{"timeSeriesQuery": {"timeSeriesFilter": {
    "filter": 'metric.type="storage.googleapis.com/storage/object_count" AND resource.type="gcs_bucket" AND resource.labels.bucket_name="demo-a"'}}}]}}
SQL = {"instance": "demo-sql", "root_password": "DummyPass-123"}
SQL_NOW = {"databaseVersion": "POSTGRES_16", "region": R, "settings": {"tier": "db-f1-micro", "ipConfiguration": {"ipv4Enabled": False}}}
SUB_NOW = {"topic": f"projects/{P}/topics/events", "pushConfig": {}}
HELM_NOW = {"name": "web", "info": {"status": "deployed"}, "chart": {"metadata": {"name": "nginx", "version": "1.0.0"}}, "config": {"a": 1}}
HELM = {"cluster": "demo-gke", "release": "web", "chart": "bitnami/nginx", "repo_url": "https://charts.example.com/x", "version": "1.0.0", "values_yaml": "a: 1"}
TTL = {"database": "app-db", "collection": "items", "field": "expiresAt"}
TTL_ROW = {"name": f"projects/{P}/databases/app-db/collectionGroups/items/fields/expiresAt", "ttlConfig": {"state": "ACTIVE"}}
VM_NOW = {"name": "web", "status": "RUNNING", "machineType": "https://x/machineTypes/e2-micro", "networkInterfaces": [{"network": "default"}]}
SNAP = {"instance": "web", "zone": "us-central1-a", "snapshot": "web-snap"}
VM_DISK = {"disks": [{"boot": True, "source": f"https://x/projects/{P}/zones/us-central1-a/disks/web"}]}

# name: (action, params, command that looks, what matches the plan, what does not, words in the message, other rules)
CASES = {
    "repo format": ("artifacts.create_repo", {"repository": "app"}, "artifacts repositories describe", {"format": "DOCKER"}, {"format": "NPM"}, "NPM", []),
    "dataset place": ("bigquery.create_dataset", {"dataset": "sales"}, "bq show", {"location": R}, {"location": "EU"}, "eu", [("bq mk", TAKEN)]),
    "table columns": (
        "bigquery.create_table", {"dataset": "sales", "table": "t", "schema": "id:STRING,n:INT64"}, "bq show",
        {"schema": {"fields": [{"name": "id", "type": "STRING"}, {"name": "n", "type": "INTEGER", "mode": "NULLABLE"}]}},
        {"schema": {"fields": [{"name": "id", "type": "STRING"}]}}, "n:INTEGER", [("bq mk", TAKEN)],
    ),
    "sql version": ("cloud_sql.create_instance", SQL, "sql instances describe", SQL_NOW, {**SQL_NOW, "databaseVersion": "MYSQL_8_0"}, "MYSQL_8_0", []),
    "sql place": ("cloud_sql.create_instance", SQL, "sql instances describe", SQL_NOW, {**SQL_NOW, "region": "europe-west1"}, "europe-west1", []),
    "sql size": ("cloud_sql.create_instance", SQL, "sql instances describe", SQL_NOW, {**SQL_NOW, "settings": {"tier": "db-n1-highmem-8"}}, "db-n1-highmem-8", []),
    "sql open": (
        "cloud_sql.create_instance", SQL, "sql instances describe", SQL_NOW,
        {**SQL_NOW, "settings": {"tier": "db-f1-micro", "ipConfiguration": {"ipv4Enabled": True, "authorizedNetworks": [{"value": "0.0.0.0/0"}]}}},
        "anyone on the internet", [],
    ),
    "bucket place": ("storage.create_bucket", {"bucket": "demo-a"}, "storage buckets list", [{"name": "demo-a", "location": "US-CENTRAL1"}], [{"name": "demo-a", "location": "EU"}], "eu", [("storage buckets create", TAKEN)]),
    "vm size": ("compute.create_vm", {"instance": "web", "zone": "us-central1-a"}, "compute instances describe", VM_NOW, {**VM_NOW, "machineType": "x/n2-standard-32"}, "n2-standard-32", []),
    "vm address": (
        "compute.create_vm", {"instance": "web", "zone": "us-central1-a"}, "compute instances describe", VM_NOW,
        {**VM_NOW, "networkInterfaces": [{"accessConfigs": [{"natIP": "203.0.113.9"}]}]}, "public address", [],
    ),
    "snapshot of another disk": (
        "compute.snapshot_disk", SNAP, "compute snapshots describe", {"sourceDisk": f"https://x/projects/{P}/zones/us-central1-a/disks/web"},
        {"sourceDisk": f"https://x/projects/{P}/zones/us-central1-a/disks/old"}, "old", [("compute instances describe", {"stdout": json.dumps(VM_DISK)})],
    ),
    "batch script": ("dataproc.submit_pyspark_batch", {"batch": "nightly", "main_python_file": "gs://demo-a/new.py"}, "dataproc batches describe",
                     {"state": "RUNNING", "pysparkBatch": {"mainPythonFileUri": "gs://demo-a/new.py"}}, {"state": "RUNNING", "pysparkBatch": {"mainPythonFileUri": "gs://demo-a/old.py"}}, "old.py", []),
    "batch failed": ("dataproc.submit_pyspark_batch", {"batch": "nightly", "main_python_file": "gs://demo-a/new.py"}, "dataproc batches describe",
                     {"state": "SUCCEEDED"}, {"state": "FAILED"}, "FAILED", []),
    "firestore type": ("firestore.create_db", {"database": "app-db"}, "firestore databases describe", {"locationId": R, "type": "FIRESTORE_NATIVE"}, {"locationId": R, "type": "DATASTORE_MODE"}, "datastore-mode", []),
    "firestore place": ("firestore.create_db", {"database": "app-db", "location": R}, "firestore databases describe", {"locationId": R}, {"locationId": "nam5"}, "nam5", []),
    "ttl wait": ("firestore.set_ttl", {**TTL, "expiration_offset": "7d"}, "firestore fields ttls list", [{**TTL_ROW, "ttlConfig": {"expirationOffset": "604800s"}}], [TTL_ROW], "7d", [("firestore databases describe", {"stdout": "{}"})]),
    "gke mode": ("gke.create_autopilot_cluster", {"cluster": "demo-gke"}, "container clusters describe", {"autopilot": {"enabled": True}, "releaseChannel": {"channel": "REGULAR"}}, {"autopilot": {}, "releaseChannel": {"channel": "REGULAR"}}, "Autopilot", []),
    "gke channel": ("gke.create_autopilot_cluster", {"cluster": "demo-gke"}, "container clusters describe", {"autopilot": {"enabled": True}}, {"autopilot": {"enabled": True}, "releaseChannel": {"channel": "RAPID"}}, "rapid", []),
    "helm chart": ("gke.helm_install", HELM, "helm status", HELM_NOW, {**HELM_NOW, "chart": {"metadata": {"name": "redis", "version": "1.0.0"}}}, "redis", []),
    "helm failed": ("gke.helm_install", HELM, "helm status", HELM_NOW, {**HELM_NOW, "info": {"status": "failed"}}, "failed", []),
    "helm settings": ("gke.helm_install", HELM, "helm status", HELM_NOW, {**HELM_NOW, "config": {"a": "zqx-secret"}}, "settings", []),
    "account off": ("iam.create_sa", {"account_id": "app-sa"}, "iam service-accounts list", [{"email": f"app-sa@{P}.iam.gserviceaccount.com"}], [{"email": f"app-sa@{P}.iam.gserviceaccount.com", "disabled": True}], "turned off", []),
    "sink filter": ("logging.create_sink", SINK, "logging sinks describe", SINK_NOW, {**SINK_NOW, "filter": ""}, "severity>=ERROR", [("logging sinks create", TAKEN)]),
    "sink off": ("logging.create_sink", SINK, "logging sinks describe", SINK_NOW, {**SINK_NOW, "disabled": True}, "turned off", [("logging sinks create", TAKEN)]),
    "dashboard": ("monitoring.create_dashboard", {"display_name": "home", "bucket": "demo-a"}, "monitoring dashboards list",
                  [{"name": "d/1", "displayName": "home", "mosaicLayout": {"tiles": [{"widget": BUCKET_CHART}]}}],
                  [{"name": "d/1", "displayName": "home", "gridLayout": {"widgets": []}}], "Bucket objects (demo-a)", []),
    "alert number": ("monitoring.create_alert", ALERT, "monitoring policies list", [ALERT_NOW],
                     [{**ALERT_NOW, "conditions": [{"conditionThreshold": {**ALERT_NOW["conditions"][0]["conditionThreshold"], "thresholdValue": 900}}]}], "900", []),
    "alert off": ("monitoring.create_alert", ALERT, "monitoring policies list", [ALERT_NOW], [{**ALERT_NOW, "enabled": False}], "turned off", []),
    "subscription push": ("pubsub.create_subscription", {"subscription": "jobs", "topic": "events"}, "pubsub subscriptions describe", SUB_NOW,
                          {**SUB_NOW, "pushConfig": {"pushEndpoint": "https://x.example"}}, "https://x.example", [("pubsub subscriptions create", TAKEN)]),
    "subscription filter": ("pubsub.create_subscription", {"subscription": "jobs", "topic": "events"}, "pubsub subscriptions describe", SUB_NOW,
                            {**SUB_NOW, "filter": 'attributes.a="b"'}, "attributes.a", [("pubsub subscriptions create", TAKEN)]),
    "training image": ("vertex.train_custom", {"job_name": "train", "container_image_uri": "gcr.io/p/new:1"}, "ai custom-jobs list",
                       [{"displayName": "train", "state": "JOB_STATE_RUNNING", "jobSpec": {"workerPoolSpecs": [{"machineSpec": {"machineType": "e2-standard-4"}, "containerSpec": {"imageUri": "gcr.io/p/new:1"}}]}}],
                       [{"displayName": "train", "state": "JOB_STATE_RUNNING", "jobSpec": {"workerPoolSpecs": [{"machineSpec": {"machineType": "e2-standard-4"}, "containerSpec": {"imageUri": "gcr.io/p/old:1"}}]}}], "gcr.io/p/old:1", []),
    "network mode": ("vpc.create_network", {"network": "app-net"}, "compute networks describe", {"autoCreateSubnetworks": False}, {"autoCreateSubnetworks": True}, "auto", [("compute networks create", TAKEN)]),
    "subnet range": ("vpc.create_subnet", {"subnet": "app-sub", "network": "app-net", "range": "10.1.0.0/24"}, "compute networks subnets describe",
                     {"ipCidrRange": "10.1.0.0/24", "network": "x/app-net"}, {"ipCidrRange": "10.9.0.0/24", "network": "x/app-net"}, "10.9.0.0/24", [("compute networks subnets create", TAKEN)]),
    "firewall addresses": ("vpc.create_firewall_rule", FW, "compute firewall-rules describe", FW_NOW, {**FW_NOW, "sourceRanges": ["0.0.0.0/0"]}, "0.0.0.0/0", [("compute firewall-rules create", TAKEN)]),
    "firewall ports": ("vpc.create_firewall_rule", FW, "compute firewall-rules describe", FW_NOW, {**FW_NOW, "allowed": [{"IPProtocol": "tcp"}]}, "tcp", [("compute firewall-rules create", TAKEN)]),
    "firewall machines": ("vpc.create_firewall_rule", {**FW, "target_tags": ["web"]}, "compute firewall-rules describe", {**FW_NOW, "targetTags": ["web"]}, FW_NOW, "every machine", [("compute firewall-rules create", TAKEN)]),
    "firewall blocks": ("vpc.create_firewall_rule", FW, "compute firewall-rules describe", FW_NOW, {**FW_NOW, "allowed": [], "denied": [{"IPProtocol": "tcp"}]}, "blocks", [("compute firewall-rules create", TAKEN)]),
    "connector size": ("vpc.create_serverless_connector", CONN, "compute networks vpc-access connectors describe", CONN_NOW, {**CONN_NOW, "maxInstances": 10}, "10", [("compute networks vpc-access connectors create", TAKEN)]),
}
READS = {"describe", "list", "show", "status", "get-credentials", "get-iam-policy"}


def _command(words: str) -> list[str]:
    first = words.split()
    if first[0] == "bq":
        # Global bq flags come before the verb.
        flags = [f"--project_id={P}", "--quiet", "--headless"]
        if first[1] == "show":
            flags.append("--format=json")
        return ["bq", *flags]
    return first if first[0] == "helm" else ["gcloud", *first]


def _run(case: str, matching: bool, monkeypatch):
    discover()
    monkeypatch.setattr("orchestrator_core.services.gke._which", lambda name: name)
    action, params, look, same, other, words, rules = CASES[case]
    spec = get(action)
    with fake_runner() as fr:
        for prefix, answer in rules:
            fr.on(*_command(prefix), **answer)
        fr.on(*_command(look), stdout=json.dumps(same if matching else other))
        result = spec.handler(spec.params.model_validate(params), CTX)
    tried = [_command(prefix) for prefix, answer in rules if answer is TAKEN]
    changes = [c for c in fr.commands if not READS & set(c) and not any(c[: len(t)] == t for t in tried)]
    return result, words, changes


@pytest.mark.parametrize("case", CASES)
def test_different_from_the_plan_stops_and_says_what(case, monkeypatch):
    result, words, changes = _run(case, False, monkeypatch)
    assert result.status == Status.FAILED, result
    assert result.message.startswith("already there, but different: ")
    assert words in result.message
    assert "Nothing was changed." in result.message
    assert "zqx-secret" not in str(result)
    assert changes == []


@pytest.mark.parametrize("case", CASES)
def test_the_same_as_the_plan_is_fine(case, monkeypatch):
    result, _words, changes = _run(case, True, monkeypatch)
    assert result.status == Status.EXISTS_OWNED, result
    assert changes == []


def test_what_google_does_not_tell_us_is_said():
    discover()
    with fake_runner() as fr:
        fr.on("gcloud", "artifacts", "repositories", "describe", stdout="{}")
        result = get("artifacts.create_repo").handler(get("artifacts.create_repo").params(repository="app"), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert "could not check" in result.message


@pytest.mark.parametrize("same", [True, False])
def test_upload_checks_the_file_that_is_already_there(tmp_path, same):
    discover()
    source = tmp_path / "a.txt"
    source.write_bytes(b"new")
    md5 = base64.b64encode(hashlib.md5(b"new" if same else b"old").digest()).decode()
    spec = get("storage.upload_blob")
    with fake_runner() as fr:
        fr.on("gcloud", "storage", "objects", "describe", stdout=json.dumps({"name": "a.txt", "md5_hash": md5}))
        result = spec.handler(spec.params(bucket="demo-a", source=str(source)), CTX)
    assert result.status == (Status.EXISTS_OWNED if same else Status.FAILED)
    assert ("already there, but different" in result.message) is not same
    assert len(fr.commands) == 1


def _lifecycle(rules, **params):
    discover()
    spec = get("storage.set_lifecycle_rule")
    with fake_runner() as fr:
        fr.on("gcloud", "storage", "buckets", "describe", stdout=json.dumps({"lifecycle_config": {"rule": rules}}))
        result = spec.handler(spec.params(bucket="demo-a", **params), CTX)
    return result, [c for c in fr.commands if "update" in c]


def test_lifecycle_does_not_remove_rules_the_plan_never_mentioned():
    other = {"action": {"type": "SetStorageClass", "storageClass": "NEARLINE"}, "condition": {"age": 30}}
    result, changes = _lifecycle([other], expire_after_days=60)
    assert result.status == Status.FAILED
    assert "already there, but different" in result.message and changes == []


def test_lifecycle_can_change_its_own_number_and_says_what_it_was():
    result, changes = _lifecycle([{"action": {"type": "Delete"}, "condition": {"age": 30}}], expire_after_days=60)
    assert result.status == Status.UPDATED and len(changes) == 1
    assert "30" in result.message


def test_a_grant_with_a_condition_is_not_the_grant_in_the_plan():
    discover()
    member, role = "user:ana@example.com", "roles/viewer"
    policy = {"bindings": [{"role": role, "members": [member], "condition": {"expression": "false"}}]}
    spec = get("iam.grant_role")
    with fake_runner() as fr:
        fr.on("gcloud", "projects", "get-iam-policy", stdout=json.dumps(policy))
        fr.on("gcloud", "projects", "add-iam-policy-binding", returncode=1, stderr="ERROR: a condition is required")
        result = spec.handler(spec.params(member=member, role=role), CTX)
    assert result.status == Status.FAILED


def test_an_existing_secret_says_your_value_was_not_saved():
    discover()
    spec = get("secret_manager.create_secret")
    with fake_runner() as fr:
        fr.on("gcloud", "secrets", "describe", stdout="{}")
        result = spec.handler(spec.params(secret_id="demo-key", value="DummyPass-123"), CTX)
    assert "was not saved" in result.message and "DummyPass-123" not in result.message


# --- vertex endpoint ---


def _deploy(models, deployed, endpoint_there=True):
    name = f"projects/{P}/locations/{R}"
    with fake_runner() as fr:
        fr.on("gcloud", "ai", "models", "list", stdout=json.dumps(models))
        fr.on("gcloud", "ai", "models", "upload", stdout=json.dumps({"name": f"{name}/models/55"}))
        rows = [{"displayName": "serve", "name": f"{name}/endpoints/77"}] if endpoint_there else []
        fr.on("gcloud", "ai", "endpoints", "list", stdout=json.dumps(rows))
        fr.on("gcloud", "ai", "endpoints", "describe", stdout=json.dumps({"deployedModels": deployed}))
        result = vertex.deploy_endpoint(
            vertex.DeployEndpoint(endpoint="serve", model_display_name="m", artifact_uri="gs://demo-a/m"), CTX
        )
    return result, [c for c in fr.commands if not READS & set(c)]


def test_endpoint_that_serves_another_model_is_left_alone():
    result, changes = _deploy([], [{"id": "1", "displayName": "live-model", "model": "x/models/9"}])
    assert result.status == Status.FAILED
    assert "already there, but different" in result.message and "live-model" in result.message
    assert changes == []


def test_model_made_from_other_files_is_not_served():
    model = {"displayName": "m", "name": "x/models/55", "artifactUri": "gs://demo-a/old"}
    result, changes = _deploy([model], [])
    assert result.status == Status.FAILED and "gs://demo-a/old" in result.message and changes == []


def test_endpoint_on_a_bigger_machine_is_different():
    model = {"displayName": "m", "name": "x/models/55", "artifactUri": "gs://demo-a/m"}
    row = {"id": "1", "model": "x/models/55", "dedicatedResources": {"machineSpec": {"machineType": "n1-highmem-96"}}}
    result, changes = _deploy([model], [row])
    assert result.status == Status.FAILED and "n1-highmem-96" in result.message and changes == []


def test_vertex_never_takes_a_row_with_another_name():
    assert vertex._first_named([{"displayName": "prod", "name": "x/9"}], "test") is None


# --- cloud deploy ---


def _promote(pipeline, rollouts="[]", promote=None):
    discover()
    spec = get("cloud_deploy.promote_release")
    with fake_runner() as fr:
        fr.on("gcloud", "deploy", "delivery-pipelines", "describe", stdout=json.dumps(pipeline))
        fr.on("gcloud", "deploy", "releases", "describe", stdout="{}")
        fr.on("gcloud", "deploy", "rollouts", "list", stdout=rollouts)
        fr.on("gcloud", "deploy", "releases", "promote", **(promote or {"stdout": "{}"}))
        return spec.handler(spec.params(pipeline="pipe", release="rel-1", to_target="prod"), CTX)


def test_an_old_rollout_does_not_count_when_another_release_is_live():
    # The shape `gcloud deploy delivery-pipelines describe` really prints.
    live = {"Targets": [{"Target": "x/targets/prod", "Latest release": "x/releases/rel-2"}]}
    done = json.dumps([{"targetId": "prod", "state": "SUCCEEDED"}])
    assert _promote(live, done).status == Status.UPDATED
    live["Targets"][0]["Latest release"] = "x/releases/rel-1"
    assert _promote(live, done).status == Status.EXISTS_OWNED


def test_already_in_an_error_is_not_success():
    result = _promote({}, promote={"returncode": 1, "stderr": "ERROR: a rollout is already in progress for rel-2"})
    assert result.status == Status.FAILED


# --- deletes that are only asked for ---


def test_an_async_dataproc_delete_is_asked_for_not_deleted():
    discover()
    spec = get("dataproc.delete_dataproc_cluster")
    with fake_runner() as fr:
        fr.on("gcloud", "dataproc", "clusters", "describe", stdout='{"clusterName": "c"}')
        result = spec.handler(spec.params(cluster="demo-c"), CTX)
    assert result.status == Status.UPDATED
    assert "asked" in result.message.lower() and "not finished" in result.message


def test_a_firestore_delete_that_is_still_running_is_asked_for():
    # gcloud firestore databases delete returns the operation and does not wait for it.
    discover()
    spec = get("firestore.delete_db")
    with fake_runner() as fr:
        fr.on("gcloud", "firestore", "databases", "describe", stdout="{}")
        result = spec.handler(spec.params(database="app-db"), CTX)
    assert result.status == Status.UPDATED
    assert "not finished" in result.message


# --- database users ---


@pytest.fixture
def users(monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(cloud_sql, "_sqladmin", lambda: None)
    monkeypatch.setattr(cloud_sql, "_insert_user", lambda s, p, i, user, pw, host: sent.append({"user": user, "host": host}))
    return sent


def _user(rows, version, **params):
    with fake_runner() as fr:
        fr.on("gcloud", "sql", "users", "list", stdout=json.dumps(rows))
        fr.on("gcloud", "sql", "instances", "describe", stdout=json.dumps({"databaseVersion": version} if version else {}))
        return cloud_sql.create_user(
            cloud_sql.CreateUser(instance="demo-sql", username="app", password="DummyPass-123", **params), CTX
        )


@pytest.mark.parametrize("version", ["MYSQL_8_0", ""])
def test_a_user_without_a_host_is_never_made_for_any_address(users, version):
    result = _user([], version)
    assert result.status == Status.FAILED and users == []
    assert "sign in from" in result.message and "Nothing was changed" in result.message


def test_a_mysql_user_for_any_address_says_so(users):
    result = _user([], "MYSQL_8_0", host="%")
    assert result.status == Status.CREATED and users == [{"user": "app", "host": "%"}]
    assert "any address" in result.message


def test_postgres_user_does_not_claim_a_host_rule(users):
    result = _user([], "POSTGRES_16")
    assert result.status == Status.CREATED
    assert "any address" not in result.message


@pytest.mark.parametrize("version", ["POSTGRES_16", ""])
def test_a_host_limit_that_would_not_work_is_refused(users, version):
    result = _user([], version, host="10.0.0.5")
    assert result.status == Status.FAILED and users == []


@pytest.mark.parametrize("rows", [[{"name": "app", "host": "%"}], [{"name": "app", "host": "10.0.0.5"}, {"name": "app", "host": "%"}]])
def test_a_user_who_can_sign_in_from_more_places_is_different(users, rows):
    result = _user(rows, "MYSQL_8_0", host="10.0.0.5")
    assert result.status == Status.FAILED and users == []
    assert "already there, but different" in result.message


def test_a_user_limited_to_one_host_is_not_a_user_from_anywhere(users):
    result = _user([{"name": "app", "host": "10.0.0.5"}], "MYSQL_8_0")
    assert result.status == Status.FAILED and "10.0.0.5" in result.message and users == []


def test_an_existing_user_says_the_password_was_not_changed(users):
    result = _user([{"name": "app", "host": "%"}], "MYSQL_8_0")
    assert result.status == Status.EXISTS_OWNED and "new password was not saved" in result.message
    assert "any address" in result.message
