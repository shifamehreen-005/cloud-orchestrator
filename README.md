# Cloud Orchestrator

Describe a backend in plain English. Cloud Orchestrator turns that request into a Google Cloud plan, checks the plan, and can create the resources in **your** project.

This is a bring-your-own-cloud tool. You clone it, sign in with your Google account, and point it at a project you control. It is not a public hosted service that runs on someone else's cloud.

**Last updated:** December 24, 2026

## What it is

You type a request such as "I need a place for files and a mailbox for events." The planner proposes an ordered plan. The guard checks that the plan is allowed. The worker runs only the steps that passed, using the Google Cloud CLI with your login.

Nothing in this README claims a live success rate. Maturity labels stay honest until a live eval in a real project promotes an action.

## Architecture

```mermaid
flowchart TD
  you[You, in plain English] --> orch[Orchestrator]
  orch --> planner[Planner]
  planner --> registry[Action registry]
  planner --> guard[Guard]
  guard --> worker[Worker]
  worker --> registry
  worker --> cloud[Your Google Cloud project]
```

The frozen contract lives in `orchestrator_core/`. Each Google Cloud service is a plugin under `orchestrator_core/services/`. The planner menu, the worker, and the table below all read that registry. More detail is in [docs/architecture.md](docs/architecture.md).

## 5-minute quickstart

You need Python 3.11+, the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install), and a Google Cloud project with billing on.

From the git repo root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
gcloud auth login
gcloud auth application-default login
./scripts/setup.sh --project YOUR_PROJECT_ID
adk web cloud_orchestrator/agents
```

`setup.sh` checks the tools and login, sets the project and quota project, writes `.env`, and asks before it enables any API. Full login notes are in [SETUP.md](SETUP.md).

Open the local ADK UI and describe what you want. Plan-only is the default until you ask it to create resources. Paid or destructive steps need explicit approval.

To remove a demo later:

```bash
./scripts/cleanup.sh --prefix demo
```

## Safety model

- Commands are argument lists. The worker does not build shell strings from chat text.
- Names are checked before any create or delete.
- `ALLOWED_PROJECTS` limits which projects this install may touch.
- `NAME_PREFIX` keeps demo resources findable and cleanable.
- `DRY_RUN=true` validates without creating.
- Paid or destructive actions need approval for that step.
- Secret values are not copied into results or logs.
- The guard is read-only. It does not enable APIs or create budgets.
- Local auth is Application Default Credentials. This setup does not create service-account key files.

## Maturity

| Label | Meaning |
| --- | --- |
| `stable` | Live-verified in a real Google Cloud project. |
| `offline_tested` | Offline tests pass. Not yet proven live. |
| `experimental` | Offered only when you name that service. Needs extra setup. |

Until a live eval says otherwise, treat every action as `offline_tested` or `experimental`. Do not read `offline_tested` as "works on Google Cloud."

## Services

This table is generated from the registry:

```bash
python scripts/gen_service_table.py --write
```

<!-- service-table:start -->
_No service plugins are registered in this checkout yet. After service PRs merge, run `python scripts/gen_service_table.py --write` to fill this table from the registry._
<!-- service-table:end -->

## Limits

- It runs against one Google Cloud project at a time, using your login.
- Plan-only does not create the backend. Creation is a separate, approved step.
- Experimental services such as GKE, Vertex training, Dataflow, Dataproc, and Cloud Deploy are out of the default path.
- Live pass rates: <!-- fill after live eval -->
- Live resource checks from the last eval: <!-- fill after live eval -->

## How it was tested

Offline tests use a fake Google Cloud CLI. They do not call Gemini or a real project.

Live numbers belong only in your own `evals/results/` files after you run the eval harness. This README leaves those figures blank on purpose: <!-- fill after live eval -->

## More

- [SETUP.md](SETUP.md) — install, login, billing, Gemini
- [docs/architecture.md](docs/architecture.md) — components and statuses
- [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) — short demo outline
- [docs/LIVE_TEST_CHECKLIST.md](docs/LIVE_TEST_CHECKLIST.md) — morning live checks
- [docs/deploy_own_cloud_run.md](docs/deploy_own_cloud_run.md) — optional Cloud Run + IAP in your project
- [CHANGELOG.md](CHANGELOG.md) — findings mapped to the overnight tasks
- [PLAN.md](PLAN.md) — the swarm plan
