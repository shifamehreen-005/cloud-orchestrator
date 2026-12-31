# ADK upgrade summary

## Versions

| Item | Value |
| --- | --- |
| Old pin | `google-adk==1.2.1` |
| New pin | `google-adk==2.17.1` (latest stable 2.x on PyPI on 2026-12-28) |
| `google-genai` | 1.19.0 → 2.34.0 |
| `google-cloud-aiplatform` | 1.96.0 → 2.3.0 (Google constraints for ADK 2.17.1; 1.96.0 requires `google-genai<2`) |
| Python | 3.11, installed with Google's `constraints-3.11.txt` for tag `v2.17.1` |
| Model | `gemini-3.5-flash-lite` remains a valid configured id. `MODEL` in `.env` still selects it. |

Nothing in this upgrade is labeled ready for production use. Offline tests do not prove Vertex, ADC, or a live Gemini tool loop.

## What changed and why

- The orchestrator root is an ADK `Workflow` named `orchestrator`. It runs the planner, then the guard and worker when the session says so, then one speak node. The speak node still builds Swarm 2 cards from `orchestrator_core/messages.py`.
- Planner, guard, and worker agents use `mode="single_turn"` so they finish a task without chatting as a second voice.
- Chat drivers (`orchestrator_core/server.py`, `evals/driver.py`, `scripts/live_smoke.py`) build a resumable `App` and keep only the orchestrator speak text as the user reply. They also answer an `adk_request_confirmation` pause with yes or no.
- `execute_session_plan` uses `FunctionTool(..., require_confirmation=...)` when a PAID or destructive step is not already in `approved`. A yes writes those step ids into `approved`. A no leaves the plan unexecuted. `plan.approved` stays the record.
- Session keys are unchanged. `docs/session_state.md` now describes ADK 2 event fields `node_info` and `output`, and the confirmation pause.
- Devlog callbacks still use `callback_context`, `tool`, `args`, `tool_context`, and `tool_response`. Those names were verified on the installed 2.17.1 package.
- Hardcoded Gemini model strings now go through `MODEL` / `cloud_orchestrator.models.resolve_model`. `resolve_model` loads the repo-root `.env` before it reads `MODEL`.
- `FAKE_LLM` is off unless the process sets it. `.env.example` does not mention `FAKE_LLM`. Pytest still sets `FAKE_LLM=1` so offline tests never call Gemini.
- `adk web cloud_orchestrator/agents` lists only `orchestrator`. The leftover `auth_agent`, `gke_worker_agent`, and `vertex_ai_agent` apps were removed. Planner and worker modules were renamed off `agent.py` so ADK does not treat them as separate apps.
- The local web UI shows Approve and Decline when an ADK confirmation pause is waiting. Approve sends `yes`. Decline sends `no`.
- Frozen files `orchestrator_core/registry.py`, `plan.py`, `results.py`, `runner.py`, `validate.py`, `testing.py`, and `events.py` were not edited.

## Workarounds removed

- The custom `BaseAgent` orchestrator that ran helpers and copied events with `content = None` so helper chat stayed hidden.
- The sequential helper chain that existed because ADK 1.2.1 `AgentTool` opened a detached session.
- Collecting every helper text part as the user reply in the web server, eval driver, and live smoke script.
- The `InMemoryRunner(agent=...)` call sites that cannot take a `Workflow` root.

`AgentTool` is exported in 2.17.1 and is still unused. Its nested session cannot resume a confirmation pause, and the helpers share one session.

## Tests

| Run | Count |
| --- | --- |
| Before, ADK 1.2.1 | 684 passed |
| After, ADK 2.17.1 | 700 passed |

These tests drive the real ADK runner (`InMemoryRunner` via `make_runner` and `run_chat_turn`) with the fake LLM. They live in `cloud_orchestrator/agents/orchestrator/tests/test_adk_conversations.py`:

- `test_dorm_flow_questions_then_yes_creates_eight`
- `test_also_add_a_subscription`
- `test_plan_only_then_create_it_now`
- `test_answers_spread_over_four_messages`
- `test_change_of_mind`
- `test_spanish_conversation`
- `test_vm_approval_declined_and_approved`
- `test_tool_confirmation_decline_and_approve`
- `test_shell_characters_in_a_name`
- `test_stranger_owned_bucket`
- `test_missing_password_asks_and_never_invents`

Also checked offline:

- `python -m pytest -q` → 700 passed
- `adk web cloud_orchestrator/agents` lists only `orchestrator`
- `python -m orchestrator_core.server`: `/health`, `/`, `/dag`, `/api/snapshot` returned 200; `/events` streamed planner events during a fake chat turn
- `python evals/run_live.py --dry` passed
- Confirmation pause: `tests/test_web_ui.py::test_confirmation_pause_exposes_approve_and_decline`

## What still uses a workaround

- Helper agents can still emit short tool-loop text into the raw ADK event stream. The local chat UI, eval driver, and conversation tests keep only the orchestrator speak node. `adk web` is a developer view and can still show helper events.
- The planner still asks for explicit approval wording before a PAID create. ADK tool confirmation is the second gate when the worker is reached with those steps still unapproved.
- Tool modules still avoid postponed annotations. Declaration tests passed on 2.17.1; the Vertex live path was not re-proven, so the workaround stays.
- `FAKE_LLM=1` must be set before the agent modules are imported, because each agent resolves its model at construction.
- Worker `global_instruction` still works on 2.17.1 and is deprecated by ADK.

## Live checks still required

These were not run. They need your Google login, project, and a real Gemini model.

1. Copy `.env.example` to `.env`, set `GOOGLE_CLOUD_PROJECT`, `ALLOWED_PROJECTS`, `NAME_PREFIX`, and leave `MODEL=gemini-3.5-flash-lite` unless you mean to change it. Leave `FAKE_LLM` unset.
2. `python scripts/live_smoke.py --model-only` — confirm the configured model answers on Vertex.
3. `adk web cloud_orchestrator/agents` — confirm the app list shows only `orchestrator`. Send the dorm prompt. Confirm one voice, questions for region, prefix, and password, and no helper agent names in the reply you would act on.
4. Answer, then say yes. Confirm the plan card, then a create only after yes. Confirm the dummy password never appears in the reply.
5. `python -m orchestrator_core.server` — send a plan-only prompt, then `create it now`. Confirm Progress, Diagram, Results, and `/events` update.
6. Ask for a VM. Confirm the local UI shows Approve and Decline. Decline, then in a new session Approve. Confirm nothing is created on decline, and that Approve records approval before the VM step runs. Delete the VM after.
7. Ask for a bucket name with shell characters. Confirm it is rejected and no create command runs.
8. Ask for a bucket name owned by another project. Confirm an honest error and a suggested new name.
9. Ask to store a password without giving one. Confirm it asks and does not invent a value.
10. Send the same dorm request in Spanish. Confirm the reply stays in Spanish.
11. `python evals/run_live.py --project YOUR_PROJECT --prefix eval-XXXX --runs 1` after the cheap scenarios. Paid VM and Cloud SQL cases need `--include-paid` and should be deleted after.
12. Confirm `MODEL` in `.env` is the model that actually ran.
