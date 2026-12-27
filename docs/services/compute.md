# Compute Engine (`compute`)

Plugin: `orchestrator_core/services/compute.py`

All actions are `cost=paid` and need explicit approval. Maturity is `offline_tested` until a live eval promotes them. Default machine type is `e2-micro`. Boot image is `--image-family=debian-12 --image-project=debian-cloud`. Create never passes `--tags`, so HTTP/HTTPS firewall tags stay off unless a later, explicit firewall action adds them.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `compute.create_vm` | `instance`, `zone`, `machine_type` (default `e2-micro`) | paid | offline_tested | https://cloud.google.com/sdk/gcloud/reference/compute/instances/create |
| `compute.start_vm` | `instance`, `zone` | paid | offline_tested | https://cloud.google.com/sdk/gcloud/reference/compute/instances/start |
| `compute.stop_vm` | `instance`, `zone` | paid | offline_tested | https://cloud.google.com/sdk/gcloud/reference/compute/instances/stop |
| `compute.get_external_ip` | `instance`, `zone` | paid | offline_tested | https://cloud.google.com/sdk/gcloud/reference/compute/instances/describe |
| `compute.snapshot_disk` | `instance`, `zone`, `snapshot` | paid | offline_tested | https://cloud.google.com/sdk/gcloud/reference/compute/disks/snapshot |
| `compute.delete_vm` | `instance`, `zone` | paid, destructive | offline_tested | https://cloud.google.com/sdk/gcloud/reference/compute/instances/delete |

## Behavior

- Names are checked before any `gcloud` call. Instance, disk, snapshot, and machine-type names use the frozen `resource` rule. Zones must look like `us-central1-a`.
- Commands always include `--project=<ctx.project>` and `--quiet`. Reads use `--format=json`.
- `create_vm` describes first. An existing VM in this project returns `exists_owned` and does not create a second VM.
- `start_vm` / `stop_vm` describe first. Already `RUNNING` or `TERMINATED` returns `exists_owned`.
- `snapshot_disk` describes the snapshot first, then the VM, then snapshots the boot disk.
- `delete_vm` is idempotent: a missing VM returns `deleted`.
- `get_external_ip` returns the IP in `details.external_ip`. A VM with no external IP returns `ok` and an empty IP.
- The plugin never enables APIs, never prints, and never returns secrets.

## Verify live

These checks need a billed project, `--include-paid`, and cleanup immediately after:

1. Create an `e2-micro` Debian 12 VM with no network tags. Confirm the instance exists and that no `http-server` / `https-server` tags were applied.
2. Re-run create and confirm `exists_owned`.
3. Read the external IP and match it to `gcloud compute instances describe`.
4. Stop, then start, the VM. Re-running each should return `exists_owned`.
5. Snapshot the boot disk. Re-run snapshot and confirm `exists_owned`.
6. Delete the VM and the snapshot. Confirm neither remains, and that a second delete is still `deleted`.
7. Confirm a paid step is refused until the user approves it.
8. Confirm a name with a space or a leading `--` is rejected before `gcloud` runs.
