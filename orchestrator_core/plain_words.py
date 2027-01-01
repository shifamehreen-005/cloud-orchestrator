"""Plain names and short purposes for every action. Shown in plans and results.

Each entry: (type, what it is for). A purpose is a full phrase of eight words or
fewer. The model never writes one.
"""

from __future__ import annotations

from typing import Iterable

MAX_PURPOSE_WORDS = 8

_BUCKET = "Storage bucket"
_DB = "Database"
_TOPIC = "Message topic"
_SUB = "Subscription"
_ALERT = "Alert"
_PAGE = "Status page"
_ACCOUNT = "App account"
_ACCESS = "Permission"
_SECRET = "Secret"
_VM = "Virtual machine"
_SQL = "SQL database server"
_WEB = "Web service"
_IMAGES = "App image store"
_DATASET = "Analytics dataset"
_TABLE = "Analytics table"
_LOGS = "Log export"
_NET = "Private network"
_RELEASE = "Release pipeline"
_DATA_JOB = "Data job"
_K8S = "Kubernetes cluster"
_MODEL = "AI model job"

_UPLOADED = "Uploaded AI model"
_ONLINE = "AI model that is online"
_PARTS = {"vertex.upload_model": _UPLOADED, "vertex.deploy_model": _ONLINE}  # Made inside a bigger step.

_ACTIONS: dict[str, tuple[str, str]] = {
    "artifacts.build_image": (_IMAGES, "Packs your app so it can run"),
    "artifacts.create_repo": (_IMAGES, "Keeps packed copies of your app"),
    "artifacts.delete_repo": (_IMAGES, "Deletes the store and its app images"),
    "bigquery.create_dataset": (_DATASET, "Groups tables you want to analyse"),
    "bigquery.create_table": (_TABLE, "Holds rows you want to analyse"),
    "bigquery.delete_dataset": (_DATASET, "Deletes the dataset"),
    "bigquery.delete_table": (_TABLE, "Deletes the table and its rows"),
    "bigquery.export_table_gcs": (_TABLE, "Copies the table to file storage"),
    "bigquery.insert_json": (_TABLE, "Adds rows to the table"),
    "cloud_deploy.create_pipeline": (_RELEASE, "Moves new versions through your stages"),
    "cloud_deploy.list_pipelines": (_RELEASE, "Lists your release pipelines"),
    "cloud_deploy.promote_release": (_RELEASE, "Moves a version to the next stage"),
    "cloud_deploy.rollback": (_RELEASE, "Goes back to an earlier version"),
    "cloud_run.delete_service": (_WEB, "Deletes the web service"),
    "cloud_run.deploy_service": (_WEB, "Runs your website or app online"),
    "cloud_run.get_url": (_WEB, "Finds the web address of your app"),
    "cloud_run.update_env": (_WEB, "Changes settings your app reads"),
    "cloud_sql.create_database": (_DB, "Holds your app's SQL tables"),
    "cloud_sql.create_instance": (_SQL, "Runs a SQL database for your app"),
    "cloud_sql.create_user": ("Database user", "Lets your app sign in to SQL"),
    "cloud_sql.delete_instance": (_SQL, "Deletes the server and its data"),
    "cloud_sql.import_sql": (_SQL, "Loads a SQL file into the database"),
    "cloud_sql.set_authorized_network": (_SQL, "Lets one address reach the database"),
    "compute.create_vm": (_VM, "Runs programs on a small computer"),
    "compute.delete_vm": (_VM, "Deletes the machine"),
    "compute.get_external_ip": (_VM, "Finds the machine's public address"),
    "compute.snapshot_disk": (_VM, "Saves a copy of the machine's disk"),
    "compute.start_vm": (_VM, "Turns the machine on"),
    "compute.stop_vm": (_VM, "Turns the machine off"),
    "dataflow.cancel_job": (_DATA_JOB, "Stops the running data job"),
    "dataflow.launch_flex_template": (_DATA_JOB, "Moves data from one place to another"),
    "dataflow.list_jobs": (_DATA_JOB, "Lists your data jobs"),
    "dataproc.delete_dataproc_cluster": ("Spark cluster", "Deletes the cluster"),
    "dataproc.submit_pyspark_batch": ("Spark job", "Runs your data script once"),
    "firestore.create_db": (_DB, "Keeps your app's list of records"),
    "firestore.delete_db": (_DB, "Deletes the database and its records"),
    "firestore.export_gcs": (_DB, "Copies your records to file storage"),
    "firestore.seed_docs": (_DB, "Adds first records to the database"),
    "firestore.set_ttl": (_DB, "Removes old records automatically"),
    "gke.create_autopilot_cluster": (_K8S, "Runs apps packed in containers"),
    "gke.delete_cluster": (_K8S, "Deletes the cluster"),
    "gke.helm_install": (_K8S, "Installs an app on the cluster"),
    "gke.scale_deployment": (_K8S, "Changes how many copies run"),
    "iam.create_sa": (_ACCOUNT, "Gives your app its own login"),
    "iam.delete_sa": (_ACCOUNT, "Deletes the app account"),
    "iam.grant_resource_role": (_ACCESS, "Lets an account use one resource"),
    "iam.grant_role": (_ACCESS, "Lets an account use your project"),
    "logging.create_sink": (_LOGS, "Sends chosen logs to another place"),
    "logging.delete_sink": (_LOGS, "Stops the log export"),
    "logging.list_sinks": (_LOGS, "Lists your log exports"),
    "monitoring.create_alert": (_ALERT, "Shows an alert in Google Cloud"),
    "monitoring.create_dashboard": (_PAGE, "Shows whether everything is working"),
    "monitoring.delete_dashboard": (_PAGE, "Deletes the status page"),
    "monitoring.delete_alert": (_ALERT, "Deletes the alert"),
    "pubsub.create_subscription": (_SUB, "Receives messages sent to the topic"),
    "pubsub.create_topic": (_TOPIC, "Passes messages between parts of your app"),
    "pubsub.delete_subscription": (_SUB, "Deletes the subscription"),
    "pubsub.delete_topic": (_TOPIC, "Deletes the topic"),
    "pubsub.publish": (_TOPIC, "Sends one message to the topic"),
    "pubsub.pull": (_SUB, "Reads waiting messages"),
    "secret_manager.access_secret": (_SECRET, "Checks the secret without showing it"),
    "secret_manager.add_version": (_SECRET, "Saves a new value for the secret"),
    "secret_manager.create_secret": (_SECRET, "Keeps a password or key safe"),
    "secret_manager.delete_secret": (_SECRET, "Deletes the secret"),
    "storage.create_bucket": (_BUCKET, "Keeps photos and other files"),
    "storage.delete_bucket": (_BUCKET, "Deletes the empty bucket"),
    "storage.delete_file": (_BUCKET, "Deletes one file"),
    "storage.set_lifecycle_rule": (_BUCKET, "Deletes old files automatically"),
    "storage.set_public_read": ("Public access", "Lets anyone on the internet see files"),
    "storage.upload_blob": (_BUCKET, "Adds a file to the bucket"),
    "vertex.batch_predict": (_MODEL, "Runs your model on many rows"),
    "vertex.delete_model": (_UPLOADED, "Deletes the uploaded model"),
    "vertex.delete_endpoint": (_MODEL, "Takes the model offline"),
    "vertex.deploy_endpoint": (_MODEL, "Puts your model online"),
    "vertex.undeploy_model": (_ONLINE, "Takes one model offline"),
    "vertex.train_custom": (_MODEL, "Trains your model"),
    "vpc.create_firewall_rule": ("Firewall rule", "Controls who can reach your network"),
    "vpc.create_network": (_NET, "Connects your machines privately"),
    "vpc.create_serverless_connector": (_NET, "Links web services to your network"),
    "vpc.create_subnet": (_NET, "Adds a section to your network"),
    "vpc.delete_network": (_NET, "Deletes the network"),
    "vpc.delete_firewall_rule": ("Firewall rule", "Deletes the firewall rule"),
    "vpc.delete_serverless_connector": (_NET, "Removes the link to your network"),
    "vpc.delete_subnet": (_NET, "Deletes a section of your network"),
    "vpc.list_subnets": (_NET, "Lists the sections of your network"),
}
_UNKNOWN = ("Cloud piece", "Part of this plan")


# People expect these to send the email.
_MESSAGES = {"pubsub.create_topic", "pubsub.create_subscription"}
_ALERTS = {"monitoring.create_alert"}  # It has no notification channel.


def your_app_sends() -> str:
    return "Your app still has to send the email or text."


def message_note(actions: Iterable[str]) -> str:
    """What a topic, a subscription and an alert do not do, or "" when there are none."""
    actions = set(actions)
    alert = no_email_yet() if _ALERTS & actions else ""
    if not _MESSAGES & actions:
        return f"{type_name('monitoring.create_alert')}: {alert}" if alert else ""
    pass_on = "A topic and a subscription only pass a message along."
    return f"{pass_on} {your_app_sends()}" + (f" {type_name('monitoring.create_alert')}: {alert}" if alert else "")


def no_email_yet() -> str:
    return "It doesn't email you yet."


def step_note(action: str) -> str:
    """What this one piece does not do, or ""."""
    if action in _MESSAGES:
        return your_app_sends()
    return no_email_yet() if action in _ALERTS else ""


def type_name(action: str) -> str:
    return _PARTS.get(action or "") or _ACTIONS.get(action or "", _UNKNOWN)[0]


def known_actions() -> set[str]:
    return set(_ACTIONS)


def purpose(action: str) -> str:
    """What the piece is for."""
    return _ACTIONS.get(action or "", _UNKNOWN)[1]
