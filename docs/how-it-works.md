# How it works

```mermaid
flowchart TD
  you[You] --> orch[Orchestrator]
  orch --> planner[Planner]
  planner -->|question| you
  planner --> guard[Guard]
  guard -->|you asked to create, no block| worker[Worker]
  worker --> project[Your Google Cloud project]
  registry[Action registry] -.-> planner
  registry -.-> worker
  orch -->|one reply| you
```

## The parts

- **Orchestrator:** an ADK `Workflow`. It runs the others and is the only voice in chat.
- **Planner:** turns your words into a plan. It asks when something is missing. It never invents passwords.
- **Guard:** answers `PASS`, `WARN` or `BLOCK`. It checks login, project, billing, allowed projects, name prefix, paid steps and some Compute quotas. It changes nothing.
- **Worker:** validates, checks approval, enables needed APIs, runs steps in order and reports.

## Why they are separate

- Only the worker can create or delete.
- The guard can stop a plan before the worker sees it.
- Planning can happen without touching your resources.
- Each part can be tested alone.

## Safety model

- Commands are argument lists. No shell.
- Names are checked first, so chat text cannot become a flag.
- `ALLOWED_PROJECTS` limits projects. `NAME_PREFIX` limits names.
- A plan is only a plan until you ask to create. `DRY_RUN=true` creates nothing.
- Paid or destructive steps wait for your approval.
- The same plan is not run twice.
- Secrets are redacted from replies, results and logs.

A run succeeds only if every step is `created`, `exists_owned`, `updated`, `deleted` or `ok`.

## Main files

| File | What it holds |
| --- | --- |
| `cloud_orchestrator/agents/orchestrator/agent.py` | The workflow |
| `cloud_orchestrator/agents/planner_agent/` | Planner, prompt, action menu, session keys |
| `cloud_orchestrator/agents/guard_agent/` | Guard and its checks |
| `cloud_orchestrator/agents/worker_hub_agent/` | Worker |
| `orchestrator_core/registry.py` | The one list of actions |
| `orchestrator_core/services/` | One file per Google Cloud service |
| `orchestrator_core/runner.py` | Runs `gcloud` and `bq` |
| `orchestrator_core/server.py`, `web/` | Local web page |
