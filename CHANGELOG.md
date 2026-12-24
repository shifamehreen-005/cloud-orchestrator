# Changelog

This file maps the findings from the project test report (summarized in [PLAN.md](PLAN.md) section 1.1 and the swarm tasks) to the task that owns the fix. Offline work does not promote any action to `stable`.

## Unreleased

### Test-report findings

| Finding | Fix owner |
| --- | --- |
| Three lists drifted apart: catalog, planner allow-list, and worker. Missing actions were skipped while the run still reported success. | **P** builds the planner menu from the registry. **W** dispatches from the same registry and treats unknown actions as `not_supported`. **D** generates the README table from the registry. **H** keeps the package importable so those readers share one install. |
| Shell commands built from f-strings, so chat text could inject commands. | **W** runs plans through `orchestrator_core.runner` with argument lists. **S1–S17** plugins must pass `--project` and `--quiet` and must not use `shell=True`. |
| Sticky session flags (`already_ran`, `create_resources`) made follow-ups do nothing. | **P** decides `create_resources` per turn and handles follow-up plans. **W** uses `plan_hash` so the same plan is not blindly re-created. |
| Secrets copied into results and logs. | **W** redacts results. **S5** sends secret values only on stdin and never returns the value. **P** must not invent passwords. |
| A 409 on bucket create was treated as "the bucket is yours," even when another project owned the name. | **S1** lists buckets in the caller's project and returns `failed` when the name is owned elsewhere. |

### Other report and design gaps

| Finding | Fix owner |
| --- | --- |
| Guard enabled APIs and could create budgets. | **G** |
| Guard crashed instead of blocking when login or permission was missing. | **G** |
| Quota checks were not tied to real metrics. | **G** |
| Planner used `literal_eval`, regex fallbacks, and a broken example. | **P** |
| Completeness check added services the user did not ask for. | **P** |
| Clarifying questions could return an old plan. | **P** |
| Plan-only runs created a diagram bucket. | **P** |
| Worker summary counted skipped steps as success. | **W** |
| Old tests imported functions that no longer exist. | **H** |
| Service-account key files in local setup. | **D** documents ADC and `scripts/setup.sh`. Live code owners must stop requiring key files. |
| No honest maturity labels or live eval harness. | **E** runs live evals. **D** documents labels and leaves live numbers blank. |
| No prefix cleanup across services. | **D** (`scripts/cleanup.sh`). **E** also cleans up after live evals. |

### Docs and setup in this change

- README, SETUP, `.env.example`, architecture, demo script, live checklist, and optional Cloud Run + IAP guide
- `scripts/setup.sh`, `scripts/cleanup.sh`, `scripts/gen_service_table.py`

### Integration fixes

These broke only after the task branches were combined, or on Windows.

| What broke | Fix |
| --- | --- |
| Planner tests registered stub actions that collided with the real plugins. | Planner tests use the real action names and parameter names. |
| Guard tests unregistered real plugin actions, and later tests could not find them. | Those tests leave registry plugins in place. |
| The hygiene test still expected an empty registry. | It now expects registered services, none labeled `stable`. |
| The README table test treated the letters `old` inside `offline_tested` as leftover placeholder text. | It checks for the old placeholder line only. |
| Windows pytest failed because `setup.sh` had no Unix execute bit. | The execute-bit check is skipped on Windows. |
| ADK could not import old helpers such as `open_dag_page`. | The app root is the orchestrator, and the broken imports were removed. |

Details are in [docs/TESTING.md](docs/TESTING.md). No action was promoted to `stable`.
