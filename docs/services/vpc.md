# VPC

Offline-tested plugin: `orchestrator_core/services/vpc.py`.

Networks, subnets, and firewall rules are free. A Serverless VPC Access connector is **PAID** and needs explicit approval. SSH is never opened to `0.0.0.0/0` or `::/0`.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `vpc.create_network` | `network`, `subnet_mode` (`custom` default, or `auto`) | free | offline_tested | [gcloud compute networks create](https://cloud.google.com/sdk/gcloud/reference/compute/networks/create) |
| `vpc.create_subnet` | `subnet`, `network`, `range` (IPv4 CIDR), `region` (defaults to run region) | free | offline_tested | [gcloud compute networks subnets create](https://cloud.google.com/sdk/gcloud/reference/compute/networks/subnets/create) |
| `vpc.list_subnets` | optional `network`, optional `region` | free | offline_tested | [gcloud compute networks subnets list](https://cloud.google.com/sdk/gcloud/reference/compute/networks/subnets/list) |
| `vpc.create_firewall_rule` | `name`, `network`, `allow` (list), `source_ranges` (required list), `direction` (default `INGRESS`), optional `target_tags` | free | offline_tested | [gcloud compute firewall-rules create](https://cloud.google.com/sdk/gcloud/reference/compute/firewall-rules/create) |
| `vpc.create_serverless_connector` | `connector`, `network`, `range` (`/28`), `region`, `machine_type` (default `e2-micro`), `min_instances` (default 2), `max_instances` (default 3) | paid | offline_tested | [gcloud compute networks vpc-access connectors create](https://cloud.google.com/sdk/gcloud/reference/compute/networks/vpc-access/connectors/create) |
| `vpc.delete_network` | `network` | free | offline_tested | [gcloud compute networks delete](https://cloud.google.com/sdk/gcloud/reference/compute/networks/delete) |

Creates are idempotent: if gcloud reports that the resource already exists and `describe` succeeds in this project, the handler returns `exists_owned`.

## What to verify live

Do this only in your own project, with billing alerts on. Do not create real resources from an agent sandbox.

1. `vpc.create_network` with a prefixed custom-mode name; confirm the network exists and has no auto subnets.
2. `vpc.create_subnet` in one region; re-run and confirm `exists_owned`.
3. `vpc.list_subnets` filtered by that network; confirm the subnet appears.
4. `vpc.create_firewall_rule` allowing `tcp:443` from a private CIDR; confirm `--source-ranges` is not `0.0.0.0/0`.
5. Confirm a request for `tcp:22` from `0.0.0.0/0` is refused and no firewall rule is created.
6. `vpc.create_serverless_connector` only after approval (`--include-paid` in the live eval). Confirm it uses `e2-micro`, min 2 / max 3, and a `/28`. Delete the connector and its `aet-` subnet immediately after the test.
7. `vpc.delete_network` after dependents are gone; confirm the network is absent. Deleting a network that still has subnets must fail honestly.
8. Required APIs, enabled by the worker and not by this plugin: `compute.googleapis.com`, and `vpcaccess.googleapis.com` for the connector.
