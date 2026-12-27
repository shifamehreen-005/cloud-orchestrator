# Architecture

Cloud Orchestrator plans and, when asked, builds a backend in the user's own Google Cloud project.

## Flow

```mermaid
flowchart TD
  user[User request] --> orchestrator[Orchestrator]
  orchestrator --> planner[Planner]
  planner --> registry[orchestrator_core registry]
  planner --> guard[Guard]
  guard --> worker[Worker]
  worker --> registry
  worker --> runner[gcloud / bq runner]
  runner --> project[User project]
```

## Shared contract

`orchestrator_core/` is frozen. It holds:

| Module | Role |
| --- | --- |
| `registry.py` | One list of actions. Planner, worker, and README read it. |
| `plan.py` | Plan schema and `plan_hash`. |
| `results.py` | Status values and secret redaction. |
| `runner.py` | Runs `gcloud` and `bq` as argument lists. No shell. |
| `validate.py` | Name rules. Names cannot start with `-`. |
| `testing.py` | Fake runner for offline tests. |
| `services/` | One plugin file per Google Cloud service. |

## Agents

| Piece | Job |
| --- | --- |
| Planner | Turns the request into a `Plan`. Asks when a needed value is missing. Does not invent passwords. |
| Guard | Read-only `PASS` / `WARN` / `BLOCK`. Does not enable APIs or create budgets. |
| Worker | Validates, checks approval, enables needed APIs on real creates, runs steps in order, redacts secrets, returns an honest summary. |

## Statuses

A run succeeds only when every step is `created`, `exists_owned`, `updated`, `deleted`, or `ok`. `failed`, `not_supported`, and `needs_approval` mean the run is not a success.

## Safety

- Argument lists only. No `shell=True`.
- `--project` on every cloud command.
- Approval for `PAID` or destructive steps.
- `ALLOWED_PROJECTS` and `NAME_PREFIX` from the environment.
- Per-turn `create_resources`. The same `plan_hash` is not executed twice as a new create.
- Secrets travel as secret values and are redacted from results.

## Auth

Local use is Application Default Credentials from the user's `gcloud` login. Bring-your-own-cloud means each person uses their project. This repo does not ship keys.

## Maturity

`offline_tested` means the offline tests passed. `stable` is reserved for actions that passed a live eval. `experimental` actions appear only when the user names that service.
