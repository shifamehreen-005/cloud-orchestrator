# Planner, guard, and worker

This note replaces the old planner-guard write-up. That older text described functions that no longer exist, including `check_quota_before_planning`.

## Current flow

1. The user writes a request in plain English.
2. The planner turns it into a `Plan`. If a needed fact is missing, it asks and does not reuse an old plan.
3. The guard checks the plan and returns `PASS`, `WARN`, or `BLOCK`. The guard is read-only.
4. The worker runs the plan only when this turn asked to create resources and the guard did not `BLOCK`.

The ADK entry point is `cloud_orchestrator.agents.orchestrator.agent.root_agent`. Start it from the repo root:

```bash
adk web cloud_orchestrator/agents
```

## What each piece reads

- Planner menu: `orchestrator_core.registry`
- Guard checks: login, project, billing, `ALLOWED_PROJECTS`, `NAME_PREFIX`, paid steps, and mapped Compute quotas
- Worker dispatch: the same registry, through `execute_plan`

Session keys are listed in [docs/session_state.md](../docs/session_state.md). Setup is in [SETUP.md](../SETUP.md).

## System prompts

The chat instructions live in code:

- Planner: `cloud_orchestrator/agents/planner_agent/llm_agent.py` and `planner.py`
- Guard: `cloud_orchestrator/agents/guard_agent/guard.py`
- Worker: `cloud_orchestrator/agents/worker_hub_agent/hub.py`

Offline tests do not call Gemini. Live English understanding still needs a real model and a signed-in project.
