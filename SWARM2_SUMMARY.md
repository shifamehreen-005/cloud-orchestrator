# Swarm 2 summary

Lead integration of Swarm 2 onto `swarm2/base`. Nothing here is labeled `stable`. Offline tests do not prove a live Google Cloud create.

PR `swarm2/base` → `main` stays open and unmerged: https://github.com/shifamehreen-005/cloud-orchestrator/pull/21

## What's done

### B0
- Created `swarm2/base` from `main`.
- Merged Swarm 1 branches (`swarm/h`, `swarm/s*`, `swarm/w`, `swarm/g`, `swarm/p`, `swarm/d`, `swarm/e`, `swarm/integrate`).
- Added frozen `orchestrator_core/events.py` with secret redaction on emit.

### Parallel tasks (merged into `swarm2/base`)
| Task | Branch | PR | Result |
| --- | --- | --- | --- |
| U4 terminal logs | `swarm2/u4` | [#22](https://github.com/shifamehreen-005/cloud-orchestrator/pull/22) | `devlog.py`, `LOG_STYLE=pretty\|plain\|json`, ADK callbacks, secret tests |
| U3 DAG | `swarm2/u3` | [#23](https://github.com/shifamehreen-005/cloud-orchestrator/pull/23) | `dag.py`, cycle detection, Mermaid, Cytoscape `web/dag/` |
| U1 conversation UX | `swarm2/u1` | [#24](https://github.com/shifamehreen-005/cloud-orchestrator/pull/24) | Single-voice orchestrator, Markdown cards, max 3 questions, Spanish templates |
| X1 GKE + Vertex | `swarm2/x1` | [#25](https://github.com/shifamehreen-005/cloud-orchestrator/pull/25) | Experimental PAID plugins |
| X2 Dataflow, Dataproc, Cloud Deploy | `swarm2/x2` | [#26](https://github.com/shifamehreen-005/cloud-orchestrator/pull/26) | Experimental PAID plugins; `cloud_deploy.create_pipeline` is `NOT_SUPPORTED` |
| U2 web app | `swarm2/u2` | [#27](https://github.com/shifamehreen-005/cloud-orchestrator/pull/27) | `python -m orchestrator_core.server`, SSE `/events`, Progress / Diagram / Results / Cleanup |
| U5 docs | `swarm2/u5` | [#28](https://github.com/shifamehreen-005/cloud-orchestrator/pull/28) | README, `docs/USER_GUIDE.md`, demo script, changelog |

### Integrator wiring after the merges
- Resolved the U1/U4 conflict in `orchestrator/agent.py`: helpers stay silent, the orchestrator speaks once, and `devlog.attach()` still wraps the root agent.
- Planner diagrams now call `orchestrator_core.dag.mermaid()` when that module is present.
- Planner aliases cover GKE, Vertex, Dataflow, Dataproc, Cloud Deploy, plus phrases such as "train a model", "serve predictions", and "container cluster".
- Guard fallback maps include `cloud_deploy`.
- The web server installs the terminal logger on startup.
- README services table regenerated from the registry, including the experimental paid actions.

### Checks on the merged tree
- `python -m pytest -q`: **684 passed**. Offline only. No real Gemini or Google Cloud calls.
- `adk web cloud_orchestrator/agents --host 127.0.0.1 --port 8000` started and redirected to `/dev-ui/`.
- `python -m orchestrator_core.server` started. Default port 8080 was already held by an earlier U2-only process, so the merged app was probed on `http://127.0.0.1:8081`: `/health` reported `dag: true`, `/`, `/dag`, `/dag-ui/`, and `/api/snapshot` returned 200.

## What's missing

- No action is `stable`. Promotion waits for a live eval in a real project.
- Live eval numbers are still `<!-- fill after live eval -->`. No invented pass rates.
- Screenshot placeholders in the README, user guide, and demo script are empty on purpose. No fake images.
- No Playwright smoke test. `docs/ui.md` lists manual browser checks.
- ADK 1.2.1 `AgentTool` opens a detached session, so U1 kept the sequential orchestrator and suppressed helper chat text instead of switching to `AgentTool`.
- Cloud Deploy cannot create a pipeline (`NOT_SUPPORTED`). Custom Dataflow templates and local Dataproc `.py` drivers are also `NOT_SUPPORTED`.
- Cleanup does not invent or delete Cloud Deploy pipelines created by hand.
- Helm, kubectl, and a live cluster were not exercised here.
- `google-cloud-aiplatform` is already in `requirements.txt` for Vertex. Live Vertex calls still need a real project, APIs, and quota.

## What needs a live test

Run these only in a project you own, with billing on, `ALLOWED_PROJECTS` set, and `NAME_PREFIX=demo`. Prefer plan-only first. Clean up with `./scripts/cleanup.sh --prefix demo`.

1. **Dorm flow in the web app.** Start `python -m orchestrator_core.server`, open the UI, send the dorm lost-and-found prompt, answer at most three questions, confirm the Plan card and Diagram, reply yes, then check Progress, Results console links, and Cleanup.
2. **Split-screen logs.** Watch the server terminal for emoji-tagged planner / guard / worker / gcloud lines. Confirm a dummy password never appears.
3. **`adk web`.** Chat through the `orchestrator` agent and confirm one voice, no helper chatter, no raw JSON.
4. **Safety.** Shell characters in a name are rejected. A bucket owned by another project returns an honest error. A VM or other PAID step waits for approval.
5. **Follow-up.** "Also add a subscription" updates the plan, results, and diagram.
6. **Spanish.** A Spanish request gets Spanish cards when the templates apply.
7. **Default live eval.** Use the harness without `--include-paid`. Record numbers only from `evals/results/`.
8. **Paid Tier 3, separate from the default eval.** With `--include-paid` only: GKE Autopilot create/delete, Vertex train/deploy/batch/delete, Dataflow Flex template launch/cancel, Dataproc Serverless submit, Cloud Deploy list/promote/rollback on an existing pipeline. Confirm create-pipeline stays `NOT_SUPPORTED`. Delete leftovers immediately.
9. **Screenshots.** Capture the empty state, a finished run, the live diagram, and the split-screen terminal. Replace the placeholders with those real images.
10. **Docs table.** After any registry change, run `python scripts/gen_service_table.py --write`.
