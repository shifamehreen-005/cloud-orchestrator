"""Google's own answers, read by their type. The texts come from gcloud 526.0.1's own error classes."""

import pytest

from orchestrator_core.google_errors import (
    ALREADY_EXISTS, BAD_ARGUMENT, DENIED, NOT_FOUND, SIGNED_OUT, UNKNOWN, kind, not_found, refused,
)
from orchestrator_core.runner import RunResult

ACCOUNT = "This command is authenticated as someone@example.com which is the active account specified by the [core/account] property"
SQL_403 = ("ERROR: (gcloud.sql.instances.describe) There was no instance found at projects/demo-project/instances/demo-sql"
           " or you are not authorized to access it.")

SAID = [
    (f"ERROR: (gcloud.secrets.describe) NOT_FOUND: Secret [projects/1/secrets/db-credentials] not found. {ACCOUNT}.", NOT_FOUND),
    (f"ERROR: (gcloud.sql.instances.describe) HTTPError 404: The Cloud SQL instance does not exist. {ACCOUNT}.", NOT_FOUND),
    (f"ERROR: (gcloud.sql.instances.describe) NOT_FOUND: The Cloud SQL instance does not exist. {ACCOUNT}.", NOT_FOUND),
    (f"ERROR: (gcloud.iam.service-accounts.describe) NOT_FOUND: Unknown service account. {ACCOUNT}", NOT_FOUND),
    (f"ERROR: (gcloud.container.clusters.describe) ResponseError: code=404, message=Not found: projects/p/locations/r/clusters/login-app. {ACCOUNT}."
     "\nNo cluster named 'login-app' in p.", NOT_FOUND),
    (f"ERROR: (gcloud.pubsub.topics.describe) Projects instance [demo-project] not found: Resource not found (resource=permission-denied). {ACCOUNT}.", NOT_FOUND),
    ("ERROR: (gcloud.storage.buckets.describe) gs://demo-forbidden not found: 404.", NOT_FOUND),
    ("ERROR: (gcloud.storage.rm) The following URLs matched no objects or files:\ngs://demo-photos/a.txt", NOT_FOUND),
    ("ERROR: (gcloud.run.services.describe) Cannot find service [login-app]", NOT_FOUND),
    ("ERROR: (gcloud.compute.instances.describe) Could not fetch resource:\n"
     " - The resource 'projects/demo-project/zones/us-central1-a/instances/disabled' was not found", NOT_FOUND),
    ("BigQuery error in show operation: Not found: Dataset demo-project:sales", NOT_FOUND),
    ("BigQuery error in rm operation: Not found: Table demo-project:sales.rows", NOT_FOUND),
    # No access is never "not found", whatever else it says.
    (SQL_403, DENIED),
    (f"ERROR: (gcloud.secrets.describe) PERMISSION_DENIED: Permission denied on resource (or it may not exist). {ACCOUNT}.", DENIED),
    (f"ERROR: (gcloud.storage.buckets.describe) [someone@example.com] does not have permission to access b instance [not-found] (or it may not exist): no. {ACCOUNT}", DENIED),
    (f"ERROR: (gcloud.container.clusters.create-auto) ResponseError: code=403, message=Required \"container.clusters.create\" permission(s). {ACCOUNT}.", DENIED),
    ("ERROR: (gcloud.compute.instances.describe) Could not fetch resource:\n - Required 'compute.instances.get' permission for 'projects/p/zones/z/instances/v'", DENIED),
    ("BigQuery error in show operation: Access Denied: Dataset demo-project:not_found: Permission bigquery.datasets.get denied", DENIED),
    # Signed out.
    ("ERROR: (gcloud.sql.instances.create) There was a problem refreshing your current auth tokens: Reauthentication failed.", SIGNED_OUT),
    ("ERROR: (gcloud.secrets.describe) You do not currently have an active account selected.", SIGNED_OUT),
    (f"ERROR: (gcloud.pubsub.topics.describe) UNAUTHENTICATED: Request had invalid authentication credentials. {ACCOUNT}.", SIGNED_OUT),
    # Clear refusals of a create.
    ("ERROR: (gcloud.pubsub.topics.create) ALREADY_EXISTS: Resource already exists in the project (resource=a).", ALREADY_EXISTS),
    ("ERROR: (gcloud.storage.buckets.create) HTTPError 409: Your previous request to create the named bucket succeeded and you already own it.", ALREADY_EXISTS),
    ("ERROR: (gcloud.iam.service-accounts.create) Resource in projects [demo-project] is the subject of a conflict: Service account app already exists.", ALREADY_EXISTS),
    ("ERROR: (gcloud.compute.networks.create) Could not fetch resource:\n - The resource 'projects/p/global/networks/n' already exists", ALREADY_EXISTS),
    ("BigQuery error in mk operation: Already Exists: Dataset demo-project:sales", ALREADY_EXISTS),
    ("ERROR: (gcloud.artifacts.repositories.create) INVALID_ARGUMENT: Request contains an invalid argument.", BAD_ARGUMENT),
    ("ERROR: (gcloud.sql.instances.create) argument --tier: expected one argument\nUsage: gcloud sql instances create", BAD_ARGUMENT),
    ("ERROR: (gcloud.run.deploy) unrecognized arguments: --lables", BAD_ARGUMENT),
    ("ERROR: (gcloud.monitoring) Invalid choice: 'policies'.\nMaybe you meant:\n  gcloud alpha monitoring policies list", BAD_ARGUMENT),
    # Google had started, or nobody can tell.
    ("ERROR: (gcloud.container.clusters.create-auto) Operation [<Operation name: 'op-1'>] finished with error: PERMISSION_DENIED: not found", UNKNOWN),
    ("ERROR: gcloud crashed (ServerNotFoundError): Unable to find the server at sqladmin.googleapis.com", UNKNOWN),
    ("ERROR: gcloud crashed (SSLError): EOF occurred in violation of protocol", UNKNOWN),
    ("Command killed by keyboard interrupt", UNKNOWN),
    ("The system cannot find the path specified.", UNKNOWN),
    ("'gcloud' is not recognized as an internal or external command", UNKNOWN),
    ("bash: gcloud: command not found", UNKNOWN),
    ("ERROR: (gcloud.sql.instances.create) UNAVAILABLE: 404 not found", UNKNOWN),
    ("ERROR: (gcloud.compute.instances.describe) Could not fetch resource:\n - The resource 'projects/demo-project' was not found", UNKNOWN),
    ("BigQuery error in show operation: Not found: Project demo-project", UNKNOWN),
    ("ERROR: (gcloud.run.deploy) Image 'gcr.io/p/a:latest' not found.", UNKNOWN),
    ("", UNKNOWN),
]


@pytest.mark.parametrize("text,expected", SAID)
def test_reads_the_type_of_the_error(text, expected):
    assert kind(RunResult(["gcloud"], 1, "", text)) == expected
    assert not_found(RunResult(["gcloud"], 1, "", text)) is (expected == NOT_FOUND)
    assert refused(RunResult(["gcloud"], 1, "", text)) is (expected in {DENIED, ALREADY_EXISTS, BAD_ARGUMENT})


def test_a_command_that_worked_is_no_error():
    assert not not_found(RunResult(["gcloud"], 0, "NOT_FOUND: x", "NOT_FOUND: x"))


def test_bq_writes_its_errors_to_stdout():
    assert not_found(RunResult(["bq"], 2, "BigQuery error in show operation: Not found: Table p:d.t", ""))


def test_a_warning_before_the_error_does_not_count():
    text = f"WARNING: NOT_FOUND: something else\n{SQL_403}"
    assert kind(RunResult(["gcloud"], 1, "", text)) == DENIED


@pytest.mark.parametrize("why", ["ALREADY_EXISTS: the name is taken", "HTTPError 409: exists", "PERMISSION_DENIED: no", "INVALID_ARGUMENT: bad"])
def test_an_operation_that_began_is_never_a_clear_no(why):
    """Google had started, so a piece may be there whatever the line after it says."""
    said = RunResult([], 1, "", f"ERROR: (gcloud.x) Operation [op-1] finished with error:\n{why}")
    assert kind(said) == UNKNOWN and not refused(said)
    assert refused(RunResult([], 1, "", f"ERROR: (gcloud.x) {why}"))  # The same words without it are one.
