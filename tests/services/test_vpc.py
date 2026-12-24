"""Offline tests for the VPC service plugin. Uses fake_runner only."""
from __future__ import annotations

import orchestrator_core.services.vpc as vpc
from orchestrator_core.registry import Cost, get
from orchestrator_core.results import Status
from orchestrator_core.testing import fake_runner
from orchestrator_core.registry import RunContext

PROJECT = "demo-project"
CTX = RunContext(project=PROJECT, region="us-central1")
EXISTS = "ERROR: (gcloud.compute) Could not fetch resource:\n - The resource already exists"


def test_actions_registered_with_honest_maturity_and_cost():
    names = [
        "vpc.create_network",
        "vpc.create_subnet",
        "vpc.list_subnets",
        "vpc.create_firewall_rule",
        "vpc.create_serverless_connector",
        "vpc.delete_network",
    ]
    for name in names:
        act = get(name)
        assert act is not None, name
        assert act.maturity.value == "offline_tested"
        assert act.docs
    connector = get("vpc.create_serverless_connector")
    assert connector.cost == Cost.PAID
    assert connector.needs_approval is True
    delete = get("vpc.delete_network")
    assert delete.destructive is True
    assert delete.needs_approval is True
    assert get("vpc.create_network").cost == Cost.FREE
    assert get("vpc.list_subnets").creates is False


# --- create_network ---


def test_create_network_success_and_exact_command():
    with fake_runner() as fr:
        result = vpc.create_network(vpc.CreateNetwork(network="app-net"), CTX)
    assert result.status == Status.CREATED
    assert result.resource == "app-net"
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "networks",
            "create",
            "app-net",
            "--subnet-mode=custom",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_create_network_already_exists():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "create",
            returncode=1,
            stderr=EXISTS,
        )
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "describe",
            stdout='{"name":"app-net"}',
        )
        result = vpc.create_network(vpc.CreateNetwork(network="app-net"), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands[0][:4] == ["gcloud", "compute", "networks", "create"]
    assert fr.commands[1][:4] == ["gcloud", "compute", "networks", "describe"]


def test_create_network_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "create",
            returncode=1,
            stderr="quota exceeded",
        )
        result = vpc.create_network(vpc.CreateNetwork(network="app-net"), CTX)
    assert result.status == Status.FAILED
    assert "quota exceeded" in result.message


def test_create_network_bad_name():
    with fake_runner(strict=True) as fr:
        result = vpc.create_network(vpc.CreateNetwork(network="Bad_Name"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- create_subnet ---


def test_create_subnet_success_and_exact_command():
    with fake_runner() as fr:
        result = vpc.create_subnet(
            vpc.CreateSubnet(
                subnet="app-sub",
                network="app-net",
                range="10.10.0.0/24",
                region="us-central1",
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "networks",
            "subnets",
            "create",
            "app-sub",
            "--network=app-net",
            "--range=10.10.0.0/24",
            "--region=us-central1",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_create_subnet_already_exists():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "subnets",
            "create",
            returncode=1,
            stderr=EXISTS,
        )
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "subnets",
            "describe",
            stdout='{"name":"app-sub"}',
        )
        result = vpc.create_subnet(
            vpc.CreateSubnet(subnet="app-sub", network="app-net", range="10.10.0.0/24"),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED


def test_create_subnet_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "subnets",
            "create",
            returncode=1,
            stderr="Invalid value for field 'resource.ipCidrRange'",
        )
        result = vpc.create_subnet(
            vpc.CreateSubnet(subnet="app-sub", network="app-net", range="10.10.0.0/24"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "ipCidrRange" in result.message


def test_create_subnet_bad_name():
    with fake_runner(strict=True) as fr:
        result = vpc.create_subnet(
            vpc.CreateSubnet(subnet="-bad", network="app-net", range="10.10.0.0/24"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_subnet_bad_cidr():
    with fake_runner(strict=True) as fr:
        result = vpc.create_subnet(
            vpc.CreateSubnet(subnet="app-sub", network="app-net", range="10.10.0.1/24"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- list_subnets ---


def test_list_subnets_success_and_exact_command():
    payload = '[{"name":"app-sub","region":"us-central1"}]'
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "subnets",
            "list",
            stdout=payload,
        )
        result = vpc.list_subnets(
            vpc.ListSubnets(network="app-net", region="us-central1"), CTX
        )
    assert result.status == Status.OK
    assert result.details["subnets"][0]["name"] == "app-sub"
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "networks",
            "subnets",
            "list",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
            "--network=app-net",
            "--regions=us-central1",
        ]
    ]


def test_list_subnets_already_exists_not_applicable_empty_list():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "compute", "networks", "subnets", "list", stdout="[]")
        result = vpc.list_subnets(vpc.ListSubnets(), CTX)
    assert result.status == Status.OK
    assert result.details["subnets"] == []
    assert fr.commands[0] == [
        "gcloud",
        "compute",
        "networks",
        "subnets",
        "list",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]


def test_list_subnets_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "subnets",
            "list",
            returncode=1,
            stderr="permission denied",
        )
        result = vpc.list_subnets(vpc.ListSubnets(), CTX)
    assert result.status == Status.FAILED
    assert "permission denied" in result.message


def test_list_subnets_bad_name():
    with fake_runner(strict=True) as fr:
        result = vpc.list_subnets(vpc.ListSubnets(network="NOPE!"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- create_firewall_rule ---


def _fw(**kw):
    data = dict(
        name="allow-https",
        network="app-net",
        allow=["tcp:443"],
        source_ranges=["10.0.0.0/8"],
    )
    data.update(kw)
    return vpc.CreateFirewallRule(**data)


def test_create_firewall_rule_success_and_exact_command():
    with fake_runner() as fr:
        result = vpc.create_firewall_rule(_fw(), CTX)
    assert result.status == Status.CREATED
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "firewall-rules",
            "create",
            "allow-https",
            "--network=app-net",
            "--allow=tcp:443",
            "--source-ranges=10.0.0.0/8",
            "--direction=INGRESS",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_create_firewall_rule_already_exists():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "firewall-rules",
            "create",
            returncode=1,
            stderr=EXISTS,
        )
        fr.on(
            "gcloud",
            "compute",
            "firewall-rules",
            "describe",
            stdout='{"name":"allow-https"}',
        )
        result = vpc.create_firewall_rule(_fw(), CTX)
    assert result.status == Status.EXISTS_OWNED


def test_create_firewall_rule_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "firewall-rules",
            "create",
            returncode=1,
            stderr="network app-net not found",
        )
        result = vpc.create_firewall_rule(_fw(), CTX)
    assert result.status == Status.FAILED
    assert "not found" in result.message


def test_create_firewall_rule_bad_name():
    with fake_runner(strict=True) as fr:
        result = vpc.create_firewall_rule(_fw(name="Allow HTTPS"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_firewall_never_defaults_source_to_world():
    with fake_runner(strict=True) as fr:
        result = vpc.create_firewall_rule(_fw(source_ranges=[]), CTX)
    assert result.status == Status.FAILED
    assert "0.0.0.0/0" in result.message
    assert fr.commands == []


def test_firewall_refuses_ssh_from_world():
    with fake_runner(strict=True) as fr:
        result = vpc.create_firewall_rule(
            _fw(name="allow-ssh", allow=["tcp:22"], source_ranges=["0.0.0.0/0"]),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "SSH" in result.message
    assert fr.commands == []


def test_firewall_refuses_all_tcp_from_ipv6_world():
    with fake_runner(strict=True) as fr:
        result = vpc.create_firewall_rule(
            _fw(name="allow-tcp", allow=["tcp"], source_ranges=["::/0"]),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_firewall_rule_with_target_tags_command():
    with fake_runner() as fr:
        result = vpc.create_firewall_rule(_fw(target_tags=["web"]), CTX)
    assert result.status == Status.CREATED
    assert "--target-tags=web" in fr.commands[0]


def test_create_network_auto_mode_command():
    with fake_runner() as fr:
        result = vpc.create_network(
            vpc.CreateNetwork(network="app-net", subnet_mode="auto"), CTX
        )
    assert result.status == Status.CREATED
    assert "--subnet-mode=auto" in fr.commands[0]


def test_create_network_rejects_legacy_mode():
    with fake_runner(strict=True) as fr:
        result = vpc.create_network(
            vpc.CreateNetwork(network="app-net", subnet_mode="legacy"), CTX
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_firewall_allows_ssh_from_restricted_cidr():
    with fake_runner() as fr:
        result = vpc.create_firewall_rule(
            _fw(name="allow-ssh", allow=["tcp:22"], source_ranges=["203.0.113.0/24"]),
            CTX,
        )
    assert result.status == Status.CREATED
    assert "--source-ranges=203.0.113.0/24" in fr.commands[0]
    assert "0.0.0.0/0" not in " ".join(fr.commands[0])


# --- create_serverless_connector ---


def _conn(**kw):
    data = dict(
        connector="app-conn",
        network="app-net",
        range="10.8.0.0/28",
        region="us-central1",
    )
    data.update(kw)
    return vpc.CreateServerlessConnector(**data)


def test_create_serverless_connector_success_and_exact_command():
    with fake_runner() as fr:
        result = vpc.create_serverless_connector(_conn(), CTX)
    assert result.status == Status.CREATED
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "networks",
            "vpc-access",
            "connectors",
            "create",
            "app-conn",
            "--region=us-central1",
            "--network=app-net",
            "--range=10.8.0.0/28",
            "--machine-type=e2-micro",
            "--min-instances=2",
            "--max-instances=3",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_create_serverless_connector_already_exists():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "vpc-access",
            "connectors",
            "create",
            returncode=1,
            stderr="An instance with the same name already exists.",
        )
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "vpc-access",
            "connectors",
            "describe",
            stdout='{"name":"app-conn","state":"READY"}',
        )
        result = vpc.create_serverless_connector(_conn(), CTX)
    assert result.status == Status.EXISTS_OWNED


def test_create_serverless_connector_failure():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "vpc-access",
            "connectors",
            "create",
            returncode=1,
            stderr="range overlaps an existing subnet",
        )
        result = vpc.create_serverless_connector(_conn(), CTX)
    assert result.status == Status.FAILED
    assert "overlaps" in result.message


def test_create_serverless_connector_bad_name():
    with fake_runner(strict=True) as fr:
        result = vpc.create_serverless_connector(_conn(connector="CONN_1"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_serverless_connector_requires_slash_28():
    with fake_runner(strict=True) as fr:
        result = vpc.create_serverless_connector(_conn(range="10.8.0.0/24"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_serverless_connector_name_too_long():
    with fake_runner(strict=True) as fr:
        result = vpc.create_serverless_connector(
            _conn(connector="connector-name-too-long"), CTX
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- delete_network ---


def test_delete_network_success_and_exact_command():
    with fake_runner() as fr:
        result = vpc.delete_network(vpc.DeleteNetwork(network="app-net"), CTX)
    assert result.status == Status.DELETED
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "networks",
            "delete",
            "app-net",
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_delete_network_missing_is_failure_not_fake_success():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "delete",
            returncode=1,
            stderr="The resource 'projects/demo-project/global/networks/app-net' was not found",
        )
        result = vpc.delete_network(vpc.DeleteNetwork(network="app-net"), CTX)
    assert result.status == Status.FAILED
    assert "was not found" in result.message


def test_delete_network_failure_when_dependents_remain():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "compute",
            "networks",
            "delete",
            returncode=1,
            stderr="The network resource is already being used by...",
        )
        result = vpc.delete_network(vpc.DeleteNetwork(network="app-net"), CTX)
    assert result.status == Status.FAILED


def test_delete_network_bad_name():
    with fake_runner(strict=True) as fr:
        result = vpc.delete_network(vpc.DeleteNetwork(network="--help"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_handlers_never_enable_apis():
    with fake_runner() as fr:
        vpc.create_network(vpc.CreateNetwork(network="app-net"), CTX)
        vpc.list_subnets(vpc.ListSubnets(), CTX)
        vpc.delete_network(vpc.DeleteNetwork(network="app-net"), CTX)
    joined = [" ".join(cmd) for cmd in fr.commands]
    assert all("services enable" not in line for line in joined)
    assert all(cmd[0] == "gcloud" for cmd in fr.commands)
