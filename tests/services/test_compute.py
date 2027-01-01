"""Offline tests for the Compute Engine service plugin."""
from __future__ import annotations

import json

from orchestrator_core import runner
from orchestrator_core.registry import Cost, Maturity, RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.runner import RunResult
from orchestrator_core.services import compute
from orchestrator_core.testing import fake_runner

PROJECT = "demo-proj-1"
ZONE = "us-central1-a"
INSTANCE = "web-1"
SNAPSHOT = "web-1-snap"
CTX = RunContext(project=PROJECT, region="us-central1")

DESCRIBE_VM = ("gcloud", "compute", "instances", "describe", INSTANCE)
CREATE_VM = ("gcloud", "compute", "instances", "create", INSTANCE)
START_VM = ("gcloud", "compute", "instances", "start", INSTANCE)
STOP_VM = ("gcloud", "compute", "instances", "stop", INSTANCE)
DELETE_VM = ("gcloud", "compute", "instances", "delete", INSTANCE)
DESCRIBE_SNAP = ("gcloud", "compute", "snapshots", "describe", SNAPSHOT)
SNAP_DISK = ("gcloud", "compute", "disks", "snapshot")

NOT_FOUND = (
    "ERROR: (gcloud.compute.instances.describe) Could not fetch resource:\n"
    f" - The resource 'projects/{PROJECT}/zones/{ZONE}/instances/{INSTANCE}' was not found"
)
SNAP_NOT_FOUND = (
    "ERROR: (gcloud.compute.snapshots.describe) Could not fetch resource:\n"
    f" - The resource 'projects/{PROJECT}/global/snapshots/{SNAPSHOT}' was not found"
)
ALREADY_EXISTS = (
    "ERROR: (gcloud.compute.instances.create) Could not fetch resource:\n"
    f" - The resource 'projects/{PROJECT}/zones/{ZONE}/instances/{INSTANCE}' already exists"
)
SNAP_ALREADY_EXISTS = (
    "ERROR: (gcloud.compute.disks.snapshot) Could not fetch resource:\n"
    f" - The resource 'projects/{PROJECT}/global/snapshots/{SNAPSHOT}' already exists"
)


def _vm_json(*, status: str = "RUNNING", nat_ip: str = "203.0.113.10", disk: str = INSTANCE) -> str:
    payload = {
        "name": INSTANCE,
        "status": status,
        "disks": [
            {
                "boot": True,
                "deviceName": disk,
                "source": (
                    f"https://www.googleapis.com/compute/v1/projects/{PROJECT}"
                    f"/zones/{ZONE}/disks/{disk}"
                ),
            }
        ],
        "networkInterfaces": [{"accessConfigs": [{"natIP": nat_ip, "type": "ONE_TO_ONE_NAT"}]} if nat_ip else {}],
    }
    return json.dumps(payload)


def _snap_json() -> str:
    return json.dumps({"name": SNAPSHOT, "status": "READY"})


def _ref() -> compute.InstanceRef:
    return compute.InstanceRef(instance=INSTANCE, zone=ZONE)


def test_actions_are_registered_paid_and_need_approval():
    names = [
        "compute.create_vm",
        "compute.start_vm",
        "compute.stop_vm",
        "compute.get_external_ip",
        "compute.snapshot_disk",
        "compute.delete_vm",
    ]
    for name in names:
        spec = get(name)
        assert spec is not None
        assert spec.cost == Cost.PAID
        assert spec.maturity == Maturity.OFFLINE_TESTED
        assert spec.needs_approval is True
        assert spec.apis == ("compute.googleapis.com",)
        assert spec.docs
    assert get("compute.delete_vm").destructive is True


# --- create_vm ---


def test_create_vm_success_command_and_defaults():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, returncode=1, stderr=NOT_FOUND)
        result = compute.create_vm(
            compute.CreateVm(instance=INSTANCE, zone=ZONE),
            CTX,
        )
    assert result.status == Status.CREATED
    assert result.resource == INSTANCE
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "instances",
            "describe",
            INSTANCE,
            f"--project={PROJECT}",
            f"--zone={ZONE}",
            "--format=json",
            "--quiet",
        ],
        [
            "gcloud",
            "compute",
            "instances",
            "create",
            INSTANCE,
            f"--project={PROJECT}",
            f"--zone={ZONE}",
            "--machine-type=e2-micro",
            "--image-family=debian-12",
            "--image-project=debian-cloud",
            "--no-address",
            "--quiet",
        ],
    ]
    create_cmd = fr.commands[1]
    assert not any(part.startswith("--tags") for part in create_cmd)


def test_create_vm_already_exists():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=_vm_json(nat_ip=""))
        result = compute.create_vm(compute.CreateVm(instance=INSTANCE, zone=ZONE), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "instances",
            "describe",
            INSTANCE,
            f"--project={PROJECT}",
            f"--zone={ZONE}",
            "--format=json",
            "--quiet",
        ]
    ]


def test_create_vm_already_exists_race_after_create():
    calls = {"n": 0}

    with fake_runner() as fr:

        def describe_then_exist(args, stdin, timeout, env):
            fr.calls.append({"args": list(args), "stdin": stdin, "env": dict(env) if env else None})
            if list(args[: len(DESCRIBE_VM)]) == list(DESCRIBE_VM):
                calls["n"] += 1
                if calls["n"] == 1:
                    return RunResult(list(args), 1, "", NOT_FOUND)
                return RunResult(list(args), 0, _vm_json(nat_ip=""), "")
            if list(args[: len(CREATE_VM)]) == list(CREATE_VM):
                return RunResult(list(args), 1, "", ALREADY_EXISTS)
            return RunResult(list(args), 0, "", "")

        runner.set_backend(describe_then_exist)
        result = compute.create_vm(compute.CreateVm(instance=INSTANCE, zone=ZONE), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert [c[3] for c in fr.commands] == ["describe", "create", "describe"]


def test_create_vm_failure():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, returncode=1, stderr=NOT_FOUND)
        fr.on(*CREATE_VM, returncode=1, stderr="ERROR: quota exceeded")
        result = compute.create_vm(compute.CreateVm(instance=INSTANCE, zone=ZONE), CTX)
    assert result.status == Status.FAILED
    assert "quota exceeded" in result.message
    assert any(cmd[:5] == list(CREATE_VM) for cmd in fr.commands)


def test_create_vm_bad_name_rejected():
    with fake_runner() as fr:
        result = compute.create_vm(
            compute.CreateVm(instance="BAD_NAME", zone=ZONE),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_vm_bad_zone_rejected():
    with fake_runner() as fr:
        result = compute.create_vm(
            compute.CreateVm(instance=INSTANCE, zone="us-central1"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_vm_refuses_bigger_sizes_before_any_cloud_call():
    for size in ("e2-small", "n2-standard-32", "E2-MICRO", ""):
        with fake_runner(strict=True) as fr:
            result = compute.create_vm(
                compute.CreateVm(instance=INSTANCE, zone=ZONE, machine_type=size),
                CTX,
            )
        assert result.status == Status.FAILED, size
        assert fr.commands == []


# --- start_vm ---


def test_start_vm_success():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=_vm_json(status="TERMINATED"))
        result = compute.start_vm(_ref(), CTX)
    assert result.status == Status.UPDATED
    assert fr.commands[-1] == [
        "gcloud",
        "compute",
        "instances",
        "start",
        INSTANCE,
        f"--project={PROJECT}",
        f"--zone={ZONE}",
        "--quiet",
    ]


def test_start_vm_already_running():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=_vm_json(status="RUNNING"))
        result = compute.start_vm(_ref(), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "instances",
            "describe",
            INSTANCE,
            f"--project={PROJECT}",
            f"--zone={ZONE}",
            "--format=json",
            "--quiet",
        ]
    ]


def test_start_vm_failure():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=_vm_json(status="TERMINATED"))
        fr.on(*START_VM, returncode=1, stderr="ERROR: start failed")
        result = compute.start_vm(_ref(), CTX)
    assert result.status == Status.FAILED
    assert "start failed" in result.message


def test_start_vm_bad_name_rejected():
    with fake_runner() as fr:
        result = compute.start_vm(compute.InstanceRef(instance="--evil", zone=ZONE), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- stop_vm ---


def test_stop_vm_success():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=_vm_json(status="RUNNING"))
        result = compute.stop_vm(_ref(), CTX)
    assert result.status == Status.UPDATED
    assert fr.commands[-1] == [
        "gcloud",
        "compute",
        "instances",
        "stop",
        INSTANCE,
        f"--project={PROJECT}",
        f"--zone={ZONE}",
        "--quiet",
    ]


def test_stop_vm_already_stopped():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=_vm_json(status="TERMINATED"))
        result = compute.stop_vm(_ref(), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert not any(cmd[:4] == list(STOP_VM) for cmd in fr.commands)


def test_stop_vm_failure():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=_vm_json(status="RUNNING"))
        fr.on(*STOP_VM, returncode=1, stderr="ERROR: stop failed")
        result = compute.stop_vm(_ref(), CTX)
    assert result.status == Status.FAILED
    assert "stop failed" in result.message


def test_stop_vm_bad_name_rejected():
    with fake_runner() as fr:
        result = compute.stop_vm(compute.InstanceRef(instance="Web_1", zone=ZONE), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- get_external_ip ---


def test_get_external_ip_success():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=_vm_json(nat_ip="203.0.113.10"))
        result = compute.get_external_ip(_ref(), CTX)
    assert result.status == Status.OK
    assert result.details["external_ip"] == "203.0.113.10"
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "instances",
            "describe",
            INSTANCE,
            f"--project={PROJECT}",
            f"--zone={ZONE}",
            "--format=json",
            "--quiet",
        ]
    ]


def test_get_external_ip_reread_is_ok():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=_vm_json())
        first = compute.get_external_ip(_ref(), CTX)
        second = compute.get_external_ip(_ref(), CTX)
    assert first.status == Status.OK
    assert second.status == Status.OK
    assert first.details["external_ip"] == second.details["external_ip"]


def test_get_external_ip_failure():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, returncode=1, stderr=NOT_FOUND)
        result = compute.get_external_ip(_ref(), CTX)
    assert result.status == Status.FAILED
    assert "was not found" in result.message


def test_get_external_ip_bad_name_rejected():
    with fake_runner() as fr:
        result = compute.get_external_ip(compute.InstanceRef(instance="1bad", zone=ZONE), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_get_external_ip_missing_address_is_honest():
    payload = json.loads(_vm_json())
    payload["networkInterfaces"] = [{"accessConfigs": []}]
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, stdout=json.dumps(payload))
        result = compute.get_external_ip(_ref(), CTX)
    assert result.status == Status.OK
    assert result.details["external_ip"] == ""
    assert "no external IP" in result.message


# --- snapshot_disk ---


def test_snapshot_disk_success():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_SNAP, returncode=1, stderr=SNAP_NOT_FOUND)
        fr.on(*DESCRIBE_VM, stdout=_vm_json(disk="web-1-boot"))
        result = compute.snapshot_disk(
            compute.SnapshotDisk(instance=INSTANCE, zone=ZONE, snapshot=SNAPSHOT),
            CTX,
        )
    assert result.status == Status.CREATED
    assert result.details["disk"] == "web-1-boot"
    assert fr.commands[-1] == [
        "gcloud",
        "compute",
        "disks",
        "snapshot",
        "web-1-boot",
        f"--project={PROJECT}",
        f"--zone={ZONE}",
        f"--snapshot-names={SNAPSHOT}",
        "--quiet",
    ]


def test_snapshot_disk_already_exists():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_SNAP, stdout=_snap_json())
        result = compute.snapshot_disk(
            compute.SnapshotDisk(instance=INSTANCE, zone=ZONE, snapshot=SNAPSHOT),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "snapshots",
            "describe",
            SNAPSHOT,
            f"--project={PROJECT}",
            "--format=json",
            "--quiet",
        ]
    ]


def test_snapshot_disk_already_exists_race():
    calls = {"snap": 0}

    with fake_runner() as fr:

        def sequenced(args, stdin, timeout, env):
            fr.calls.append({"args": list(args), "stdin": stdin, "env": dict(env) if env else None})
            if list(args[: len(DESCRIBE_SNAP)]) == list(DESCRIBE_SNAP):
                calls["snap"] += 1
                if calls["snap"] == 1:
                    return RunResult(list(args), 1, "", SNAP_NOT_FOUND)
                return RunResult(list(args), 0, _snap_json(), "")
            if list(args[: len(DESCRIBE_VM)]) == list(DESCRIBE_VM):
                return RunResult(list(args), 0, _vm_json(), "")
            if list(args[: len(SNAP_DISK)]) == list(SNAP_DISK):
                return RunResult(list(args), 1, "", SNAP_ALREADY_EXISTS)
            return RunResult(list(args), 0, "", "")

        runner.set_backend(sequenced)
        result = compute.snapshot_disk(
            compute.SnapshotDisk(instance=INSTANCE, zone=ZONE, snapshot=SNAPSHOT),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED


def test_snapshot_disk_failure():
    with fake_runner() as fr:
        fr.on(*DESCRIBE_SNAP, returncode=1, stderr=SNAP_NOT_FOUND)
        fr.on(*DESCRIBE_VM, stdout=_vm_json())
        fr.on(*SNAP_DISK, returncode=1, stderr="ERROR: snapshot quota")
        result = compute.snapshot_disk(
            compute.SnapshotDisk(instance=INSTANCE, zone=ZONE, snapshot=SNAPSHOT),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "snapshot quota" in result.message


def test_snapshot_disk_bad_name_rejected():
    with fake_runner() as fr:
        result = compute.snapshot_disk(
            compute.SnapshotDisk(instance=INSTANCE, zone=ZONE, snapshot="BadSnap"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- delete_vm ---


def test_delete_vm_success():
    with fake_runner() as fr:
        result = compute.delete_vm(_ref(), CTX)
    assert result.status == Status.DELETED
    assert fr.commands == [
        [
            "gcloud",
            "compute",
            "instances",
            "delete",
            INSTANCE,
            f"--project={PROJECT}",
            f"--zone={ZONE}",
            "--quiet",
        ]
    ]


def test_delete_vm_already_absent():
    with fake_runner() as fr:
        fr.on(*DELETE_VM, returncode=1, stderr=NOT_FOUND.replace("describe", "delete"))
        result = compute.delete_vm(_ref(), CTX)
    assert result.status == Status.DELETED
    assert "already absent" in result.message


def test_delete_vm_failure():
    with fake_runner() as fr:
        fr.on(*DELETE_VM, returncode=1, stderr="ERROR: permission denied")
        result = compute.delete_vm(_ref(), CTX)
    assert result.status == Status.FAILED
    assert "permission denied" in result.message


def test_delete_vm_bad_name_rejected():
    with fake_runner() as fr:
        result = compute.delete_vm(compute.InstanceRef(instance="web 1", zone=ZONE), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_invalid_project_rejected_before_gcloud():
    with fake_runner() as fr:
        result = compute.delete_vm(_ref(), RunContext(project="NOPE"))
    assert result.status == Status.FAILED
    assert fr.commands == []


# --- public address ---


def _create(there: str = "", **params):
    with fake_runner() as fr:
        fr.on(*DESCRIBE_VM, **({"stdout": there} if there else {"returncode": 1, "stderr": NOT_FOUND}))
        result = compute.create_vm(compute.CreateVm(instance=INSTANCE, zone=ZONE, **params), CTX)
    return result, fr.commands


def test_a_new_vm_has_no_public_address_and_says_how_to_connect():
    result, commands = _create()
    assert "--no-address" in commands[1]
    assert "no public address" in result.message
    assert f"gcloud compute ssh {INSTANCE} --zone={ZONE} --project={PROJECT} --tunnel-through-iap" in result.message


def test_a_vm_gets_a_public_address_only_when_the_plan_asks():
    result, commands = _create(public=True)
    assert "--no-address" not in commands[1]
    assert "public address" in result.message and "--tunnel-through-iap" not in result.message


def test_an_existing_vm_without_the_public_address_in_the_plan_is_different():
    result, commands = _create(_vm_json(nat_ip=""), public=True)
    assert result.status == Status.FAILED and len(commands) == 1


def test_an_existing_vm_that_is_off_says_so():
    result, _commands = _create(_vm_json(nat_ip="", status="TERMINATED"))
    assert result.status == Status.EXISTS_OWNED and "turned off" in result.message
