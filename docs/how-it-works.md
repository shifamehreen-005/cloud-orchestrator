# How it works

```mermaid
flowchart TD
  you[You] --> orch[Orchestrator]
  orch --> planner[Planner]
  planner -->|question| you
  planner --> guard[Guard]
  guard -->|plan| you
  you -->|yes| guard
  guard -->|you said yes, no block| worker[Worker]
  worker --> project[Your Google Cloud project]
  registry[Action registry] -.-> planner
  registry -.-> worker
  orch -->|one reply| you
```

## The parts

- **Orchestrator:** an ADK `Workflow`. It runs the others and is the only voice in chat.
- **Planner:** the only part that asks Gemini. It turns your words into a plan. It asks when something is missing. It never sees or invents a password: you type that in a box on the plan.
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
- Nothing is built until you say yes to the plan you were shown. A first message never builds.
- Code decides what counts as a yes, not the AI. The whole rule is in `consent.py`.
- A plain `yes` builds that exact plan, without asking the AI again. "Yes, but..." makes a new plan.
- Paid steps need `yes, I accept the cost`. Deletes and public access need `I approve` and the step.
- One yes builds once. A blocked plan says why and can't be agreed to.
- `DRY_RUN=true` creates nothing.
- Only worker results can say something was built.
- A password goes with your yes, straight to the one command that needs it. One typed in the chat is thrown away.
- To give someone access, your yes must name them: "yes, I approve sam@example.com".
- Secrets are redacted from replies, results and logs.

A run succeeds only if every step is `created`, `exists_owned`, `updated`, `deleted` or `ok`.

## Main files

| File | What it holds |
| --- | --- |
| `cloud_orchestrator/agents/orchestrator/agent.py` | The workflow |
| `cloud_orchestrator/agents/consent.py` | The rule for what counts as a yes |
| `cloud_orchestrator/agents/planner_agent/` | Planner, prompt, action menu, session keys |
| `cloud_orchestrator/agents/guard_agent/` | Guard and its checks |
| `cloud_orchestrator/agents/worker_hub_agent/` | Worker |
| `orchestrator_core/registry.py` | The one list of actions |
| `orchestrator_core/services/` | One file per Google Cloud service |
| `orchestrator_core/runner.py` | Runs `gcloud` and `bq` |
| `orchestrator_core/server.py`, `web/` | Local web page |
