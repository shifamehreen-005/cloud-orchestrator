"""VPC service plugin: networks, subnets, firewall rules, Serverless VPC Access.

See docs/build-on-it.md. Handlers never enable APIs, never print,
and never open SSH to the world.
"""
from __future__ import annotations

import ipaddress
import json
import re
from typing import Any, Callable

from pydantic import BaseModel, Field

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import Check, compare, last, parsed

_ALLOW_TOKEN = re.compile(
    r"^(tcp|udp|icmp|esp|ah|sctp|[0-9]{1,3})(?::([0-9]{1,5})(?:-([0-9]{1,5}))?)?$"
)
_PORT_PROTOCOLS = {"tcp", "udp", "sctp"}
_MACHINE_TYPES = {"e2-micro", "f1-micro", "e2-standard-4"}
_CONNECTOR_NAME_SCORE_MAX = 20  # docs: name must be less than 21; hyphen counts as 2
_WORLD_RANGES = {"0.0.0.0/0", "::/0"}


class CreateNetwork(BaseModel):
    network: str
    subnet_mode: str = "custom"


class CreateSubnet(BaseModel):
    subnet: str
    network: str
    range: str
    region: str = ""


class ListSubnets(BaseModel):
    network: str = ""
    region: str = ""


class CreateFirewallRule(BaseModel):
    name: str
    network: str
    allow: list[str]
    source_ranges: list[str]
    direction: str = "INGRESS"
    target_tags: list[str] = Field(default_factory=list)


class CreateServerlessConnector(BaseModel):
    connector: str
    network: str
    range: str
    region: str = ""
    machine_type: str = "e2-micro"
    min_instances: int = 2
    max_instances: int = 3


class DeleteNetwork(BaseModel):
    network: str


class DeleteSubnet(BaseModel):
    subnet: str
    region: str = ""


class DeleteFirewallRule(BaseModel):
    name: str


class DeleteServerlessConnector(BaseModel):
    connector: str
    region: str = ""


def _fail(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, message[:500])


def _project(ctx: RunContext) -> str:
    return validate.check("project", ctx.project)


def _region(explicit: str, ctx: RunContext) -> str:
    value = explicit or ctx.region
    return validate.check("location", value)


def _already_exists(stderr: str) -> bool:
    text = (stderr or "").lower()
    return "already exists" in text


def _clip(text: str) -> str:
    return (text or "").strip()[:500]


def _check_cidr(value: str, *, ipv4_only: bool = False, prefix: int | None = None) -> str:
    if not isinstance(value, str) or not value:
        raise validate.ValidationError(f"invalid CIDR: {value!r}")
    try:
        net = ipaddress.ip_network(value, strict=True)
    except ValueError as exc:
        raise validate.ValidationError(f"invalid CIDR: {value!r}") from exc
    if ipv4_only and net.version != 4:
        raise validate.ValidationError(f"IPv4 CIDR required: {value!r}")
    if prefix is not None and net.prefixlen != prefix:
        raise validate.ValidationError(f"CIDR must be /{prefix}: {value!r}")
    return str(net)


def _is_world(cidr: str) -> bool:
    net = ipaddress.ip_network(cidr, strict=True)
    return net.prefixlen == 0 or str(net) in _WORLD_RANGES


def _check_allow_token(token: str) -> str:
    if not isinstance(token, str) or not _ALLOW_TOKEN.fullmatch(token):
        raise validate.ValidationError(f"invalid firewall allow rule: {token!r}")
    proto, start, end = _ALLOW_TOKEN.fullmatch(token).groups()
    if proto.isdigit():
        n = int(proto)
        if n < 0 or n > 255:
            raise validate.ValidationError(f"invalid firewall protocol: {token!r}")
        if start is not None:
            raise validate.ValidationError(f"ports are not valid for protocol number: {token!r}")
        return token
    if start is None:
        return token
    if proto not in _PORT_PROTOCOLS:
        raise validate.ValidationError(f"ports are only valid for tcp/udp/sctp: {token!r}")
    lo = int(start)
    hi = int(end) if end is not None else lo
    if not (0 <= lo <= 65535 and 0 <= hi <= 65535 and lo <= hi):
        raise validate.ValidationError(f"invalid firewall port range: {token!r}")
    return token


def _covers_ssh(token: str) -> bool:
    match = _ALLOW_TOKEN.fullmatch(token)
    if not match:
        return False
    proto, start, end = match.groups()
    if proto != "tcp":
        return False
    if start is None:
        return True
    lo = int(start)
    hi = int(end) if end is not None else lo
    return lo <= 22 <= hi


def _check_connector_name(name: str) -> str:
    validate.check("resource", name)
    score = sum(2 if ch == "-" else 1 for ch in name)
    if score > _CONNECTOR_NAME_SCORE_MAX:
        raise validate.ValidationError(
            f"connector name is too long (must be < 21; hyphens count as 2): {name!r}"
        )
    return name


def _check_tag(tag: str) -> str:
    return validate.check("resource", tag)


def _subnet_mode(now: dict[str, Any]) -> str | None:
    # An old "legacy" network has a range of its own and no subnets.
    if now.get("IPv4Range"):
        return "legacy"
    automatic = now.get("autoCreateSubnetworks")
    return None if automatic is None else "auto" if automatic else "custom"


def _firewall_checks(
    now: dict[str, Any], network: str, allows: list[str], sources: list[str], direction: str, tags: list[str]
) -> list[Check]:
    # Google leaves empty lists out, so a rule that shows its network shows everything it has.
    full = bool(now.get("network"))
    ports = [
        f"{rule.get('IPProtocol')}:{port}" if port else str(rule.get("IPProtocol"))
        for rule in now.get("allowed") or []
        for port in rule.get("ports") or [""]
    ]
    return [
        ("its network", last(now.get("network")), network),
        ("what it does", ("blocks" if now.get("denied") else "allows") if full else None, "allows"),
        ("its open port list", sorted(ports) if full else None, sorted(set(allows))),
        ("its allowed address list", sorted(now.get("sourceRanges") or []) if full else None, sorted(set(sources))),
        ("its direction", now.get("direction"), direction),
        ("its machine tag", (sorted(now.get("targetTags") or []) or "every machine") if full else None, sorted(set(tags)) or "every machine"),
        # A rule lets in its addresses and also these.
        ("its list of other sources", sorted([*(now.get("sourceTags") or []), *(now.get("sourceServiceAccounts") or [])]) if full else None, []),
        ("its state", ("off" if now.get("disabled") else "on") if full else None, "on"),
    ]


def _create_or_exists(
    action_name: str,
    resource: str,
    create_args: list[str],
    describe_args: list[str],
    checks: Callable[[dict[str, Any]], list[Check]],
) -> ActionResult:
    created = runner.run_gcloud(create_args)
    if created.ok:
        return ActionResult(action_name, Status.CREATED, resource)
    if _already_exists(created.stderr):
        described = runner.run_gcloud(describe_args)
        if described.ok:
            return compare(action_name, resource, checks(parsed(described.stdout)))
        return _fail(
            action_name,
            resource,
            "resource already exists but could not be described in this project: "
            + _clip(created.stderr),
        )
    return _fail(action_name, resource, _clip(created.stderr) or "gcloud create failed")


def _read_flags(ctx: RunContext) -> list[str]:
    return [f"--project={_project(ctx)}", "--quiet", "--format=json"]


def _write_flags(ctx: RunContext) -> list[str]:
    return [f"--project={_project(ctx)}", "--quiet"]


@action(
    "vpc.create_network",
    params=CreateNetwork,
    summary="Create a VPC network (custom subnet mode by default)",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("compute.googleapis.com",),
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/compute/networks/create",
        "https://cloud.google.com/vpc/docs/vpc",
    ),
)
def create_network(p: CreateNetwork, ctx: RunContext) -> ActionResult:
    action_name = "vpc.create_network"
    try:
        network = validate.check("resource", p.network)
        _project(ctx)
        mode = (p.subnet_mode or "custom").lower()
        if mode not in {"custom", "auto"}:
            raise validate.ValidationError(f"invalid subnet_mode: {p.subnet_mode!r}")
    except validate.ValidationError as exc:
        return _fail(action_name, getattr(p, "network", ""), str(exc))

    return _create_or_exists(
        action_name,
        network,
        [
            "compute",
            "networks",
            "create",
            network,
            f"--subnet-mode={mode}",
            *_write_flags(ctx),
        ],
        ["compute", "networks", "describe", network, *_read_flags(ctx)],
        lambda now: [("its subnet mode", _subnet_mode(now), mode)],
    )


@action(
    "vpc.create_subnet",
    params=CreateSubnet,
    summary="Create a subnet on a custom-mode VPC network",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("compute.googleapis.com",),
    docs=("https://cloud.google.com/sdk/gcloud/reference/compute/networks/subnets/create",),
)
def create_subnet(p: CreateSubnet, ctx: RunContext) -> ActionResult:
    action_name = "vpc.create_subnet"
    try:
        subnet = validate.check("resource", p.subnet)
        network = validate.check("resource", p.network)
        region = _region(p.region, ctx)
        cidr = _check_cidr(p.range, ipv4_only=True)
        _project(ctx)
    except validate.ValidationError as exc:
        return _fail(action_name, getattr(p, "subnet", ""), str(exc))

    return _create_or_exists(
        action_name,
        subnet,
        [
            "compute",
            "networks",
            "subnets",
            "create",
            subnet,
            f"--network={network}",
            f"--range={cidr}",
            f"--region={region}",
            *_write_flags(ctx),
        ],
        [
            "compute",
            "networks",
            "subnets",
            "describe",
            subnet,
            f"--region={region}",
            *_read_flags(ctx),
        ],
        lambda now: [
            ("its network", last(now.get("network")), network),
            ("its address range", now.get("ipCidrRange"), cidr),
        ],
    )


@action(
    "vpc.list_subnets",
    params=ListSubnets,
    summary="List VPC subnets, optionally filtered by network and region",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("compute.googleapis.com",),
    creates=False,
    docs=("https://cloud.google.com/sdk/gcloud/reference/compute/networks/subnets/list",),
)
def list_subnets(p: ListSubnets, ctx: RunContext) -> ActionResult:
    action_name = "vpc.list_subnets"
    resource = p.network or ctx.project
    try:
        _project(ctx)
        args = ["compute", "networks", "subnets", "list", *_read_flags(ctx)]
        if p.network:
            args.append(f"--network={validate.check('resource', p.network)}")
        if p.region:
            args.append(f"--regions={validate.check('location', p.region)}")
    except validate.ValidationError as exc:
        return _fail(action_name, resource, str(exc))

    listed = runner.run_gcloud(args)
    if not listed.ok:
        return _fail(action_name, resource, _clip(listed.stderr) or "gcloud list failed")
    raw = (listed.stdout or "").strip() or "[]"
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return _fail(action_name, resource, "gcloud list returned non-JSON output")
    if not isinstance(payload, list):
        return _fail(action_name, resource, "gcloud list returned unexpected JSON")
    return ActionResult(
        action_name,
        Status.OK,
        resource,
        f"{len(payload)} subnet(s)",
        details={"subnets": payload},
    )


def _normalize_direction(value: str) -> str:
    raw = (value or "INGRESS").upper()
    mapping = {"INGRESS": "INGRESS", "IN": "INGRESS", "EGRESS": "EGRESS", "OUT": "EGRESS"}
    if raw not in mapping:
        raise validate.ValidationError(f"invalid firewall direction: {value!r}")
    return mapping[raw]


@action(
    "vpc.create_firewall_rule",
    params=CreateFirewallRule,
    summary="Create a VPC firewall rule; SSH from 0.0.0.0/0 or ::/0 is refused",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("compute.googleapis.com",),
    docs=("https://cloud.google.com/sdk/gcloud/reference/compute/firewall-rules/create",),
)
def create_firewall_rule(p: CreateFirewallRule, ctx: RunContext) -> ActionResult:
    action_name = "vpc.create_firewall_rule"
    try:
        name = validate.check("resource", p.name)
        network = validate.check("resource", p.network)
        _project(ctx)
        if not p.allow:
            raise validate.ValidationError("allow list is required")
        if not p.source_ranges:
            raise validate.ValidationError(
                "source_ranges is required; refusing gcloud default of 0.0.0.0/0"
            )
        allows = [_check_allow_token(tok) for tok in p.allow]
        sources = [_check_cidr(src) for src in p.source_ranges]
        direction = _normalize_direction(p.direction)
        tags = [_check_tag(tag) for tag in p.target_tags]
        if any(_is_world(src) for src in sources) and any(_covers_ssh(tok) for tok in allows):
            raise validate.ValidationError(
                "refusing to open SSH (tcp/22) to 0.0.0.0/0 or ::/0"
            )
    except validate.ValidationError as exc:
        return _fail(action_name, getattr(p, "name", ""), str(exc))

    args = [
        "compute",
        "firewall-rules",
        "create",
        name,
        f"--network={network}",
        f"--allow={','.join(allows)}",
        f"--source-ranges={','.join(sources)}",
        f"--direction={direction}",
        *_write_flags(ctx),
    ]
    if tags:
        args.append(f"--target-tags={','.join(tags)}")

    return _create_or_exists(
        action_name,
        name,
        args,
        ["compute", "firewall-rules", "describe", name, *_read_flags(ctx)],
        lambda now: _firewall_checks(now, network, allows, sources, direction, tags),
    )


@action(
    "vpc.create_serverless_connector",
    params=CreateServerlessConnector,
    summary="Create a Serverless VPC Access connector (PAID; smallest e2-micro size)",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("vpcaccess.googleapis.com", "compute.googleapis.com"),
    docs=(
        "https://cloud.google.com/sdk/gcloud/reference/compute/networks/vpc-access/connectors/create",
        "https://cloud.google.com/vpc/docs/configure-serverless-vpc-access",
    ),
)
def create_serverless_connector(p: CreateServerlessConnector, ctx: RunContext) -> ActionResult:
    action_name = "vpc.create_serverless_connector"
    try:
        connector = _check_connector_name(p.connector)
        network = validate.check("resource", p.network)
        region = _region(p.region, ctx)
        cidr = _check_cidr(p.range, ipv4_only=True, prefix=28)
        _project(ctx)
        machine = p.machine_type or "e2-micro"
        if machine not in _MACHINE_TYPES:
            raise validate.ValidationError(f"invalid connector machine_type: {machine!r}")
        min_i = int(p.min_instances)
        max_i = int(p.max_instances)
        if not (2 <= min_i <= 9):
            raise validate.ValidationError("min_instances must be between 2 and 9")
        if not (3 <= max_i <= 10):
            raise validate.ValidationError("max_instances must be between 3 and 10")
        if max_i <= min_i:
            raise validate.ValidationError("max_instances must be greater than min_instances")
    except (validate.ValidationError, TypeError, ValueError) as exc:
        return _fail(action_name, getattr(p, "connector", ""), str(exc))

    return _create_or_exists(
        action_name,
        connector,
        [
            "compute",
            "networks",
            "vpc-access",
            "connectors",
            "create",
            connector,
            f"--region={region}",
            f"--network={network}",
            f"--range={cidr}",
            f"--machine-type={machine}",
            f"--min-instances={min_i}",
            f"--max-instances={max_i}",
            *_write_flags(ctx),
        ],
        [
            "compute",
            "networks",
            "vpc-access",
            "connectors",
            "describe",
            connector,
            f"--region={region}",
            *_read_flags(ctx),
        ],
        lambda now: [
            ("its network", last(now.get("network")), network),
            ("its address range", now.get("ipCidrRange"), cidr),
            ("its machine size", now.get("machineType"), machine),
            ("its lowest machine count", now.get("minInstances"), min_i),
            ("its highest machine count", now.get("maxInstances"), max_i),
        ],
    )


@action(
    "vpc.delete_network",
    params=DeleteNetwork,
    summary="Delete a VPC network (fails if subnets, routes, or other resources remain)",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("compute.googleapis.com",),
    creates=False,
    destructive=True,
    docs=("https://cloud.google.com/sdk/gcloud/reference/compute/networks/delete",),
)
def delete_network(p: DeleteNetwork, ctx: RunContext) -> ActionResult:
    action_name = "vpc.delete_network"
    try:
        network = validate.check("resource", p.network)
        _project(ctx)
    except validate.ValidationError as exc:
        return _fail(action_name, getattr(p, "network", ""), str(exc))

    deleted = runner.run_gcloud(
        ["compute", "networks", "delete", network, *_write_flags(ctx)]
    )
    if deleted.ok:
        return ActionResult(action_name, Status.DELETED, network)
    return _fail(action_name, network, _clip(deleted.stderr) or "gcloud delete failed")


def _delete_one(action_name: str, resource: str, args: list[str], ctx: RunContext) -> ActionResult:
    deleted = runner.run_gcloud([*args, *_write_flags(ctx)])
    if deleted.ok:
        return ActionResult(action_name, Status.DELETED, resource)
    text = (deleted.stderr or "").lower()
    if "not_found" in text or "was not found" in text:
        return ActionResult(action_name, Status.DELETED, resource, "already absent")
    return _fail(action_name, resource, _clip(deleted.stderr) or "gcloud delete failed")


@action(
    "vpc.delete_subnet",
    params=DeleteSubnet,
    summary="Delete one subnet (fails while something still uses it)",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("compute.googleapis.com",),
    creates=False,
    destructive=True,
    docs=("https://cloud.google.com/sdk/gcloud/reference/compute/networks/subnets/delete",),
)
def delete_subnet(p: DeleteSubnet, ctx: RunContext) -> ActionResult:
    action_name = "vpc.delete_subnet"
    try:
        subnet, region = validate.check("resource", p.subnet), _region(p.region, ctx)
        _project(ctx)
    except validate.ValidationError as exc:
        return _fail(action_name, p.subnet, str(exc))
    return _delete_one(
        action_name, subnet, ["compute", "networks", "subnets", "delete", subnet, f"--region={region}"], ctx
    )


@action(
    "vpc.delete_firewall_rule",
    params=DeleteFirewallRule,
    summary="Delete one VPC firewall rule",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("compute.googleapis.com",),
    creates=False,
    destructive=True,
    docs=("https://cloud.google.com/sdk/gcloud/reference/compute/firewall-rules/delete",),
)
def delete_firewall_rule(p: DeleteFirewallRule, ctx: RunContext) -> ActionResult:
    action_name = "vpc.delete_firewall_rule"
    try:
        name = validate.check("resource", p.name)
        _project(ctx)
    except validate.ValidationError as exc:
        return _fail(action_name, p.name, str(exc))
    return _delete_one(action_name, name, ["compute", "firewall-rules", "delete", name], ctx)


@action(
    "vpc.delete_serverless_connector",
    params=DeleteServerlessConnector,
    summary="Delete one Serverless VPC Access connector, which stops its cost",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=("vpcaccess.googleapis.com",),
    creates=False,
    destructive=True,
    docs=("https://cloud.google.com/sdk/gcloud/reference/compute/networks/vpc-access/connectors/delete",),
)
def delete_serverless_connector(p: DeleteServerlessConnector, ctx: RunContext) -> ActionResult:
    action_name = "vpc.delete_serverless_connector"
    try:
        connector, region = _check_connector_name(p.connector), _region(p.region, ctx)
        _project(ctx)
    except validate.ValidationError as exc:
        return _fail(action_name, p.connector, str(exc))
    return _delete_one(
        action_name,
        connector,
        ["compute", "networks", "vpc-access", "connectors", "delete", connector, f"--region={region}"],
        ctx,
    )
