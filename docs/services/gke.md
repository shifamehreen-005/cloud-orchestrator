# GKE (`gke`)

Plugin: `orchestrator_core/services/gke.py`

All actions are `cost=paid`, `maturity=experimental`, and need explicit approval. Nothing here is `stable`. Autopilot clusters bill while they exist and are expensive to leave running.

Planner phrases this plugin is meant to match: **run a container cluster**, GKE, Kubernetes, Autopilot.

The worker enables `container.googleapis.com`. This plugin never enables APIs, never prints, and never returns secrets.

| Action | Params | Cost | Maturity | Destructive | Docs |
|---|---|---|---|---|---|
| `gke.create_autopilot_cluster` | `cluster`, `region` (default `ctx.region`), `release_channel` (default `regular`) | paid | experimental | no | [create-auto](https://cloud.google.com/sdk/gcloud/reference/container/clusters/create-auto) |
| `gke.helm_install` | `cluster`, `release` (separate from chart), `chart` (`oci://...` or repo chart), `repo_url` (required for repo charts), `namespace` (default `default`), `values_yaml`, `version`, `region` | paid | experimental | no | [helm upgrade](https://helm.sh/docs/helm/helm_upgrade/), [get-credentials](https://cloud.google.com/sdk/gcloud/reference/container/clusters/get-credentials) |
| `gke.scale_deployment` | `cluster`, `deployment`, `replicas` (0-10), `namespace`, `region` | paid | experimental | no | [kubectl scale](https://kubernetes.io/docs/reference/kubectl/generated/kubectl_scale/) |
| `gke.delete_cluster` | `cluster`, `region` | paid | experimental | **yes** | [clusters delete](https://cloud.google.com/sdk/gcloud/reference/container/clusters/delete) |

## Behavior

- Cluster names must match GKE rules: lowercase letter start, letters/digits/hyphens, at most 40 characters.
- Every `gcloud` command includes `--project=<ctx.project>` and `--quiet`. Reads use `--format=json`.
- `create_autopilot_cluster` describes first. An existing cluster in this project returns `exists_owned`.
- `create-auto`, `get-credentials`, Helm, and kubectl use a temporary `KUBECONFIG` passed through `env=`. `~/.kube/config` and gcloud defaults are left alone.
- Helm release name is never reused as the chart name. OCI charts use `chart=oci://...`. Repository charts need `repo_url=https://...` and pass `--repo`.
- If `helm` is missing, `gke.helm_install` returns `not_supported` with install steps from https://helm.sh/docs/intro/install/.
- If `kubectl` or `gke-gcloud-auth-plugin` is missing, Helm and scale return `not_supported` with `gcloud components install ...` steps.
- `scale_deployment` refuses replica counts above 10.
- `delete_cluster` is idempotent: a missing cluster returns `deleted`.

## Verify live

These checks need a billed project, `--include-paid`, and cleanup immediately after:

1. Create an Autopilot cluster in `us-central1`. Confirm it exists and that `~/.kube/config` was not rewritten.
2. Re-run create and confirm `exists_owned`.
3. Install a small Helm chart with a release name different from the chart. Repeat with an `oci://` chart if you have one.
4. Re-run the same Helm install and confirm `exists_owned`.
5. Scale a Deployment to 2, then to 2 again (`exists_owned`).
6. On a machine without Helm, confirm `not_supported` explains how to install Helm.
7. Delete the cluster. Confirm a second delete is still `deleted`.
8. Confirm a paid step is refused until the user approves it.
9. Confirm a name with uppercase letters or a leading `--` is rejected before `gcloud` runs.
