"""The delete actions that clean-up needed and that did not exist yet."""

import pytest

from orchestrator_core.registry import RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.testing import fake_runner

CTX = RunContext(project="demo-project", region="us-central1")
POLICY = "projects/demo-project/alertPolicies/123"
G = ["--project=demo-project", "--quiet"]

CASES = [
    ("vpc.delete_subnet", {"subnet": "demo-sub"},
     ["gcloud", "compute", "networks", "subnets", "delete", "demo-sub", "--region=us-central1", *G]),
    ("vpc.delete_firewall_rule", {"name": "demo-rule"},
     ["gcloud", "compute", "firewall-rules", "delete", "demo-rule", *G]),
    ("vpc.delete_serverless_connector", {"connector": "demo-link"},
     ["gcloud", "compute", "networks", "vpc-access", "connectors", "delete", "demo-link", "--region=us-central1", *G]),
    ("monitoring.delete_alert", {"policy": POLICY}, ["gcloud", "monitoring", "policies", "delete", POLICY, *G]),
    ("monitoring.delete_alert", {"policy": "123"}, ["gcloud", "monitoring", "policies", "delete", "123", *G]),
    ("storage.delete_file", {"bucket": "demo-photos", "file": "a/cat.png"},
     ["gcloud", "storage", "rm", "gs://demo-photos/a/cat.png", *G]),
    ("bigquery.delete_table", {"dataset": "demo_data", "table": "visits"},
     ["bq", "--project_id=demo-project", "--quiet", "--headless", "rm", "--table", "--force", "demo-project:demo_data.visits"]),
]
IDS = [case[0] for case in CASES]


def run(name, params):
    found = get(name)
    return found.handler(found.params.model_validate(params), CTX)


@pytest.mark.parametrize("name, params, command", CASES, ids=IDS)
def test_it_deletes_this_one_piece(name, params, command):
    with fake_runner() as cloud:
        result = run(name, params)
    assert result.status == Status.DELETED and not result.message
    assert cloud.commands[-1] == command


@pytest.mark.parametrize("name, params, command", CASES, ids=IDS)
def test_nothing_there_is_said_as_already_gone(name, params, command):
    from orchestrator_core import built

    with fake_runner() as cloud:
        cloud.on(command[0], returncode=1, stderr="NOT_FOUND: Not found: it was not found")
        result = run(name, params)
    assert result.ok and built.outcome({"action": name, "status": result.status.value, "message": result.message}) == "gone"


@pytest.mark.parametrize("name, params, command", CASES, ids=IDS)
def test_no_permission_is_a_failure(name, params, command):
    with fake_runner() as cloud:
        cloud.on(command[0], returncode=1, stderr="PERMISSION_DENIED: no")
        assert run(name, params).status == Status.FAILED


@pytest.mark.parametrize("name, params, command", CASES, ids=IDS)
def test_it_needs_its_own_yes_and_makes_nothing(name, params, command):
    found = get(name)
    assert found.destructive and found.needs_approval and not found.creates and found.docs


@pytest.mark.parametrize("name, params", [
    ("vpc.delete_subnet", {"subnet": "--all"}),
    ("vpc.delete_firewall_rule", {"name": "a b"}),
    ("vpc.delete_serverless_connector", {"connector": "-x"}),
    ("monitoring.delete_alert", {"policy": "projects/other-project/alertPolicies/123"}),
    ("monitoring.delete_alert", {"policy": "--help"}),
    ("storage.delete_file", {"bucket": "demo-photos", "file": "*"}),
    ("storage.delete_file", {"bucket": "demo-photos", "file": "a/**"}),
    ("storage.delete_file", {"bucket": "demo-photos", "file": ""}),
    ("bigquery.delete_table", {"dataset": "demo_data", "table": "*"}),
])
def test_a_name_that_could_mean_more_than_one_piece_is_refused(name, params):
    with fake_runner() as cloud:
        try:
            assert run(name, params).status == Status.FAILED
        except ValueError:
            pass  # The worker turns this into a failure.
    assert cloud.commands == []
