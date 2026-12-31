"""Compute Engine actions. The only VM size is e2-micro; firewall stays closed."""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from pydantic import BaseModel, Field

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import Check, compare, last
from orchestrator_core.validate import ValidationError

API = ("compute.googleapis.com",)
IMAGE_FAMILY = "debian-12"
IMAGE_PROJECT = "debian-cloud"
DEFAULT_MACHINE_TYPE = "e2-micro"
# Cost limit: bigger sizes are refused even when the step is approved.
ALLOWED_MACHINE_TYPES = frozenset({DEFAULT_MACHINE_TYPE})

# Zone names look like us-central1-a. Frozen validate.py has no zone kind.
_ZONE_RE = re.compile(r"[a-z]+-[a-z0-9]+-[a-z]")

DOCS_CREATE = "https://cloud.google.com/sdk/gcloud/reference/compute/instances/create"
DOCS_START = "https://cloud.google.com/sdk/gcloud/reference/compute/instances/start"
DOCS_STOP = "https://cloud.google.com/sdk/gcloud/reference/compute/instances/stop"
DOCS_DESCRIBE = "https://cloud.google.com/sdk/gcloud/reference/compute/instances/describe"
DOCS_DELETE = "https://cloud.google.com/sdk/gcloud/reference/compute/instances/delete"
DOCS_SNAPSHOT = "https://cloud.google.com/sdk/gcloud/reference/compute/disks/snapshot"
DOCS_CONNECT = "https://cloud.google.com/compute/docs/connect/ssh-using-iap"
DOCS_SNAP_DESCRIBE = "https://cloud.google.com/sdk/gcloud/reference/compute/snapshots/describe"


class CreateVm(BaseModel):
    instance: str
    zone: str
    machine_type: str = DEFAULT_MACHINE_TYPE
    public: bool = Field(False, description="Give it a public internet address. Only when the user asks.")


class InstanceRef(BaseModel):
    instance: str
    zone: str


class SnapshotDisk(BaseModel):
    instance: str
    zone: str
    snapshot: str = Field(..., description="Name for the boot-disk snapshot")


def _clip(text: str) -> str:
    return (text or "").strip()[:500]


def _err(result: runner.RunResult) -> str:
    return _clip(result.stderr or result.stdout)


def _already_exists(text: str) -> bool:
    lowered = text.lower()
    return "already exists" in lowered or "alreadyexists" in lowered.replace("_", "")


def _not_found(text: str) -> bool:
    lowered = text.lower()
    return "was not found" in lowered or "not found" in lowered or "not_found" in lowered


def _fail(action_name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(action_name, Status.FAILED, resource, _clip(message))


def _check_project(ctx: RunContext) -> str:
    return validate.check("project", ctx.project)


def _check_zone(zone: str) -> str:
    validate.check("location", zone)
    if not _ZONE_RE.fullmatch(zone):
        raise ValidationError(f"invalid zone name: {zone!r}")
    return zone


def _check_instance(name: str) -> str:
    return validate.check("resource", name)


def _parse_object(stdout: str) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(stdout or "")
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _describe_instance(project: str, zone: str, instance: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "compute",
            "instances",
            "describe",
            instance,
            f"--project={project}",
            f"--zone={zone}",
            "--format=json",
            "--quiet",
        ]
    )


def _describe_snapshot(project: str, snapshot: str) -> runner.RunResult:
    return runner.run_gcloud(
        [
            "compute",
            "snapshots",
            "describe",
            snapshot,
            f"--project={project}",
            "--format=json",
            "--quiet",
        ]
    )


def _external_ip(info: dict[str, Any]) -> str:
    for nic in info.get("networkInterfaces") or []:
        if not isinstance(nic, dict):
            continue
        for access in nic.get("accessConfigs") or []:
            if isinstance(access, dict) and access.get("natIP"):
                return str(access["natIP"])
    return ""


def _boot_disk_name(info: dict[str, Any]) -> str:
    disks = info.get("disks") or []
    chosen: Optional[dict[str, Any]] = None
    for disk in disks:
        if isinstance(disk, dict) and disk.get("boot"):
            chosen = disk
            break
    if chosen is None and disks and isinstance(disks[0], dict):
        chosen = disks[0]
    if not chosen:
        return ""
    source = str(chosen.get("source") or "")
    name = source.rstrip("/").split("/")[-1] if source else str(chosen.get("deviceName") or "")
    return name


def _has_public_address(info: dict[str, Any]) -> Optional[bool]:
    """A VM that is off keeps its access config, so look at that and not at the address."""
    nics = info.get("networkInterfaces")
    if not isinstance(nics, list):
        return None
    return any(nic.get("accessConfigs") or nic.get("ipv6AccessConfigs") for nic in nics if isinstance(nic, dict))


def _network_of(info: dict[str, Any]) -> Optional[str]:
    names = sorted({last(nic.get("network")) or "" for nic in info.get("networkInterfaces") or [] if isinstance(nic, dict)} - {""})
    return ", ".join(names) or None


def _disk_image(info: dict[str, Any]) -> Optional[str]:
    """The system on the boot disk. A VM shows it as a license, such as debian-12-bookworm."""
    disks = [d for d in info.get("disks") or [] if isinstance(d, dict)]
    boot = next((d for d in disks if d.get("boot")), disks[0] if disks else {})
    found = [last(name) or "" for name in boot.get("licenses") or []]
    if any(re.fullmatch(rf"{IMAGE_FAMILY}(?:-.*)?", name) for name in found):
        return IMAGE_FAMILY
    return ", ".join(found) or None


def _how_to_connect(instance: str, zone: str, project: str, public: bool) -> str:
    ssh = f"gcloud compute ssh {instance} --zone={zone} --project={project}"
    if public:
        return f"It has a public address. Connect with: {ssh}"
    return (
        f"It has no public address. Connect with: {ssh} --tunnel-through-iap. "
        "That needs port 22 open to 35.235.240.0/20, which the default network already allows. "
        "It can't reach the internet by itself."
    )


def _existing_vm(action_name: str, p: CreateVm, project: str, info: dict[str, Any]) -> ActionResult:
    checks: list[Check] = [
        ("its size", last(info.get("machineType")), p.machine_type),
        ("its public address", _has_public_address(info), p.public),
        ("its network", _network_of(info), "default"),
        ("its disk image", _disk_image(info), IMAGE_FAMILY),
        ("its machine tag list", sorted((info.get("tags") or {}).get("items") or []), []),  # Firewall rules can open ports for a tag.
    ]
    off = " It is turned off." if info.get("status") in {"TERMINATED", "STOPPED", "SUSPENDED"} else ""
    how = _how_to_connect(p.instance, p.zone, project, p.public)
    return compare(action_name, p.instance, checks, f"VM '{p.instance}' already exists in zone '{p.zone}'.{off} {how}")


def _existing_snapshot(action_name: str, p: SnapshotDisk, project: str, stdout: str) -> ActionResult:
    info = _parse_object(stdout) or {}
    now, wanted = str(info.get("sourceDisk") or ""), ""
    if now:
        vm = _describe_instance(project, p.zone, p.instance)
        wanted = _boot_disk_name(_parse_object(vm.stdout) or {}) if vm.ok else ""
    disk = "/".join(now.split("/")[-3::2])  # .../zones/ZONE/disks/DISK
    taken = str(info.get("creationTimestamp") or "")
    message = f"Snapshot '{p.snapshot}' already exists{f', taken {taken}' if taken else ''}. No new copy was made."
    return compare(
        action_name, p.snapshot, [("its disk", disk if wanted else None, f"{p.zone}/{wanted}")], message
    )


@action(
    "compute.create_vm",
    params=CreateVm,
    summary="Create a Compute Engine VM (e2-micro only, Debian 12, no public address unless public=true)",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=API,
    creates=True,
    docs=(DOCS_CREATE, DOCS_DESCRIBE, DOCS_CONNECT),
)
def create_vm(p: CreateVm, ctx: RunContext) -> ActionResult:
    action_name = "compute.create_vm"
    try:
        project = _check_project(ctx)
        instance = _check_instance(p.instance)
        zone = _check_zone(p.zone)
        machine_type = validate.check("resource", p.machine_type)
        if machine_type not in ALLOWED_MACHINE_TYPES:
            raise ValidationError(
                f"VM size {machine_type!r} is not allowed. To limit cost, only "
                f"{', '.join(sorted(ALLOWED_MACHINE_TYPES))} can be created."
            )
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "instance", ""), str(exc))

    described = _describe_instance(project, zone, instance)
    if described.ok:
        info = _parse_object(described.stdout)
        if info is None:
            return _fail(action_name, instance, "describe returned invalid JSON")
        return _existing_vm(action_name, p, project, info)
    if not _not_found(_err(described)):
        return _fail(action_name, instance, _err(described))

    created = runner.run_gcloud(
        [
            "compute",
            "instances",
            "create",
            instance,
            f"--project={project}",
            f"--zone={zone}",
            f"--machine-type={machine_type}",
            f"--image-family={IMAGE_FAMILY}",
            f"--image-project={IMAGE_PROJECT}",
            *([] if p.public else ["--no-address"]),
            "--quiet",
        ]
    )
    if created.ok:
        return ActionResult(
            action_name,
            Status.CREATED,
            instance,
            f"VM '{instance}' created in zone '{zone}' as {machine_type}. {_how_to_connect(instance, zone, project, p.public)}",
            {"machine_type": machine_type, "image_family": IMAGE_FAMILY, "firewall_tags": []},
        )
    err = _err(created)
    if _already_exists(err):
        again = _describe_instance(project, zone, instance)
        info = _parse_object(again.stdout) if again.ok else None
        if info is not None:
            return _existing_vm(action_name, p, project, info)
        return _fail(action_name, instance, err or _err(again))
    return _fail(action_name, instance, err)


def _mutate_power(
    action_name: str,
    verb: str,
    desired_status: str,
    p: InstanceRef,
    ctx: RunContext,
) -> ActionResult:
    try:
        project = _check_project(ctx)
        instance = _check_instance(p.instance)
        zone = _check_zone(p.zone)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "instance", ""), str(exc))

    described = _describe_instance(project, zone, instance)
    if not described.ok:
        return _fail(action_name, instance, _err(described) or f"VM '{instance}' was not found")
    info = _parse_object(described.stdout)
    if info is None:
        return _fail(action_name, instance, "describe returned invalid JSON")
    current = str(info.get("status") or "").upper()
    if current == desired_status:
        return ActionResult(
            action_name,
            Status.EXISTS_OWNED,
            instance,
            f"VM '{instance}' is already {desired_status.lower()}",
            {"status": current},
        )

    mutated = runner.run_gcloud(
        [
            "compute",
            "instances",
            verb,
            instance,
            f"--project={project}",
            f"--zone={zone}",
            "--quiet",
        ]
    )
    if mutated.ok:
        return ActionResult(
            action_name,
            Status.UPDATED,
            instance,
            f"VM '{instance}' {verb} requested in zone '{zone}'",
        )
    return _fail(action_name, instance, _err(mutated))


@action(
    "compute.start_vm",
    params=InstanceRef,
    summary="Start a stopped Compute Engine VM",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=API,
    creates=False,
    docs=(DOCS_START, DOCS_DESCRIBE),
)
def start_vm(p: InstanceRef, ctx: RunContext) -> ActionResult:
    return _mutate_power("compute.start_vm", "start", "RUNNING", p, ctx)


@action(
    "compute.stop_vm",
    params=InstanceRef,
    summary="Stop a running Compute Engine VM",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=API,
    creates=False,
    docs=(DOCS_STOP, DOCS_DESCRIBE),
)
def stop_vm(p: InstanceRef, ctx: RunContext) -> ActionResult:
    return _mutate_power("compute.stop_vm", "stop", "TERMINATED", p, ctx)


@action(
    "compute.get_external_ip",
    params=InstanceRef,
    summary="Read a VM external IP from instances describe",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=API,
    creates=False,
    docs=(DOCS_DESCRIBE,),
)
def get_external_ip(p: InstanceRef, ctx: RunContext) -> ActionResult:
    action_name = "compute.get_external_ip"
    try:
        project = _check_project(ctx)
        instance = _check_instance(p.instance)
        zone = _check_zone(p.zone)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "instance", ""), str(exc))

    described = _describe_instance(project, zone, instance)
    if not described.ok:
        return _fail(action_name, instance, _err(described))
    info = _parse_object(described.stdout)
    if info is None:
        return _fail(action_name, instance, "describe returned invalid JSON")
    ip = _external_ip(info)
    if not ip:
        return ActionResult(
            action_name,
            Status.OK,
            instance,
            f"VM '{instance}' has no external IP",
            {"external_ip": ""},
        )
    return ActionResult(
        action_name,
        Status.OK,
        instance,
        f"VM '{instance}' external IP is {ip}",
        {"external_ip": ip},
    )


@action(
    "compute.snapshot_disk",
    params=SnapshotDisk,
    summary="Snapshot a VM boot disk",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=API,
    creates=True,
    docs=(DOCS_DESCRIBE, DOCS_SNAPSHOT, DOCS_SNAP_DESCRIBE),
)
def snapshot_disk(p: SnapshotDisk, ctx: RunContext) -> ActionResult:
    action_name = "compute.snapshot_disk"
    try:
        project = _check_project(ctx)
        instance = _check_instance(p.instance)
        zone = _check_zone(p.zone)
        snapshot = _check_instance(p.snapshot)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "snapshot", ""), str(exc))

    existing = _describe_snapshot(project, snapshot)
    if existing.ok:
        if _parse_object(existing.stdout) is None:
            return _fail(action_name, snapshot, "snapshot describe returned invalid JSON")
        return _existing_snapshot(action_name, p, project, existing.stdout)
    if not _not_found(_err(existing)):
        return _fail(action_name, snapshot, _err(existing))

    described = _describe_instance(project, zone, instance)
    if not described.ok:
        return _fail(action_name, snapshot, _err(described))
    info = _parse_object(described.stdout)
    if info is None:
        return _fail(action_name, snapshot, "describe returned invalid JSON")
    disk = _boot_disk_name(info)
    try:
        disk = validate.check("resource", disk)
    except ValidationError:
        return _fail(action_name, snapshot, f"could not read boot disk name for VM '{instance}'")

    created = runner.run_gcloud(
        [
            "compute",
            "disks",
            "snapshot",
            disk,
            f"--project={project}",
            f"--zone={zone}",
            f"--snapshot-names={snapshot}",
            "--quiet",
        ]
    )
    if created.ok:
        return ActionResult(
            action_name,
            Status.CREATED,
            snapshot,
            f"Snapshot '{snapshot}' created from disk '{disk}'",
            {"disk": disk, "instance": instance},
        )
    err = _err(created)
    if _already_exists(err):
        again = _describe_snapshot(project, snapshot)
        if again.ok:
            return _existing_snapshot(action_name, p, project, again.stdout)
        return _fail(action_name, snapshot, err or _err(again))
    return _fail(action_name, snapshot, err)


@action(
    "compute.delete_vm",
    params=InstanceRef,
    summary="Delete a Compute Engine VM",
    cost=Cost.PAID,
    maturity=Maturity.OFFLINE_TESTED,
    apis=API,
    creates=False,
    destructive=True,
    docs=(DOCS_DELETE,),
)
def delete_vm(p: InstanceRef, ctx: RunContext) -> ActionResult:
    action_name = "compute.delete_vm"
    try:
        project = _check_project(ctx)
        instance = _check_instance(p.instance)
        zone = _check_zone(p.zone)
    except ValidationError as exc:
        return _fail(action_name, getattr(p, "instance", ""), str(exc))

    deleted = runner.run_gcloud(
        [
            "compute",
            "instances",
            "delete",
            instance,
            f"--project={project}",
            f"--zone={zone}",
            "--quiet",
        ]
    )
    if deleted.ok:
        return ActionResult(action_name, Status.DELETED, instance, f"VM '{instance}' deleted")
    err = _err(deleted)
    if _not_found(err):
        return ActionResult(
            action_name,
            Status.DELETED,
            instance,
            f"VM '{instance}' was already absent",
        )
    return _fail(action_name, instance, err)
