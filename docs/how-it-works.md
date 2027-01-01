# How it works

```mermaid
flowchart TD
  words[Your words] --> planner["Planner (AI)"]
  planner -->|a question| words
  planner --> guard["Safety check (code + Google)"]
  guard --> yes["The plan drawn as a graph, and your yes"]
  yes --> worker["Builder (gcloud)"]
  worker --> cloud[Your Google Cloud]
  cloud --> remove[Remove what was built]
  classDef ai fill:#fde047,stroke:#a16207,color:#111827
  classDef code fill:#93c5fd,stroke:#1d4ed8,color:#111827
  class planner ai
  class guard,yes,worker,remove code
```

Yellow is AI. Blue is ordinary code.

## Where your key goes

This is about the website, where you bring your own Gemini key and Google Cloud code.

- The page keeps them only in the open tab. It does not put them in storage, a cookie or the address.
- Closing or reloading the tab forgets them. So does 30 minutes without use.
- They go to the server with each request.
- The server uses them for that request only and does not save them. The Google Cloud code is handed only to the Google calls made for you.
- On your own computer the page does not ask for them. It uses your own Google login and your `.env`.

## Why the agents are separate

The part that makes the plan cannot approve it or build it.

- **Planner:** the only part that asks Gemini. It turns your words into a plan, or asks when something is missing. It cannot build anything.
- **Guard** (the safety check): ordinary code that answers `PASS`, `WARN` or `BLOCK`. It checks login, project, billing, allowed projects, name prefix, paid steps and some Compute limits. It changes nothing.
- **Worker** (the builder): runs the steps in order, mostly with `gcloud`, and reports. It is the only part that creates or deletes, and it needs a checked plan and your yes.

An orchestrator, a fixed workflow in ADK, runs the three and is the only voice in the chat. Each part can be tested alone.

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
- A password goes with your yes, straight to the one command that needs it. One typed in the chat is thrown away when the code notices it.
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
| `orchestrator_core/server.py`, `web/` | The web page and its server |
