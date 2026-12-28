# Architecture

Cloud Orchestrator plans and, when asked, builds a backend in the user's own Google Cloud project.

## Flow

```mermaid
flowchart TD
  user[User request] --> orchestrator[Orchestrator workflow]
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
| Orchestrator | ADK `Workflow`. Runs planner, then guard and worker when needed, then speaks once with the Swarm 2 cards. |
| Planner | Turns the request into a `Plan`. Asks when a needed value is missing. Does not invent passwords. Runs in `single_turn` mode. |
| Guard | Read-only `PASS` / `WARN` / `BLOCK`. Does not enable APIs or create budgets. Runs in `single_turn` mode. |
| Worker | Validates, checks approval, enables needed APIs on real creates, runs steps in order, redacts secrets, returns an honest summary. Paid or destructive steps can pause for ADK tool confirmation. |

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

## Prompts

The chat instructions are in the agent files, not in a separate prompt document:

- Planner: `cloud_orchestrator/agents/planner_agent/agent.py` and the JSON prompt in `planner.py`
- Guard: `cloud_orchestrator/agents/guard_agent/guard.py`
- Worker: `cloud_orchestrator/agents/worker_hub_agent/agent.py`

A live user sentence is understood by Gemini using those instructions. Offline tests do not call Gemini; they use scripted replies. See [TESTING.md](TESTING.md).

## Leftover agents

`adk web` may also list `gke_worker_agent` and `vertex_ai_agent`. Those folders are old experimental agents. They are not part of the registry-backed planner, guard, and worker path.

## Maturity

`offline_tested` means the offline tests passed. `stable` is reserved for actions that passed a live eval. `experimental` actions appear only when the user names that service.
