# ADK upgrade notes (written before code changes)

Research date: 2026-12-28. Installed for inspection: `google-adk==2.17.1` on Python 3.11.18 with Google's `constraints-3.11.txt` from tag `v2.17.1`.

## Versions

| Item | Value |
| --- | --- |
| Current pin | `google-adk==1.2.1` (`requirements.txt`) |
| Latest stable 2.x on PyPI | **2.17.1** (uploaded 2026-12-17). PyPI also lists 1.40.0 the next day; this upgrade targets 2.x as requested. |
| Python | ADK 2.17.1 requires `>=3.11`. CI already uses 3.11. |
| Constraints | https://raw.githubusercontent.com/google/adk-python/v2.17.1/constraints-3.11.txt |
| Migration notes | https://adk.dev/2.0/adk-python/ and ADK Python 2.0 GA notes (agent API, event model, session schema). |
| Changelog | https://github.com/google/adk-python/blob/v2.17.1/CHANGELOG.md |

Baseline on this tree with ADK 1.2.1: `python -m pytest -q` → **684 passed**.

Nothing in this file labels an action `stable`.

## Dependency pins that must move

ADK 2.17.1 requires newer packages than the current pins. Leaving the old pins makes `pip install -r requirements.txt` fail.

| Package | Current pin | ADK 2.17.1 / constraints-3.11 |
| --- | --- | --- |
| `google-adk` | 1.2.1 | 2.17.1 |
| `google-genai` | 1.19.0 | `>=2.34,<4` (constraints: 2.34.0) |
| `pydantic` | 2.11.5 | `>=2.12` (constraints: 2.12.5) |
| `pydantic_core` | 2.33.2 | 2.41.5 |
| `fastapi` | 0.115.6 | `>=0.133` (constraints: 0.139.2) |
| `starlette` | 0.41.3 | `>=1.3.1` (constraints: 1.3.1) |
| `uvicorn` | 0.34.0 | `>=0.34` (constraints: 0.51.0) |
| `google-auth` | 2.40.3 | `>=2.47` (constraints: 2.56.0) |
| `requests` | 2.31.0 | `>=2.32.4` (constraints: 2.34.2) |
| `cryptography` | 42.0.5 | `>=42` (constraints: 49.0.0) |

`pyproject.toml` currently lists only `pydantic>=2.11`. It should pin `google-adk==2.17.1` as well.

## Breaking changes that affect this repo

Verified against the installed 2.17.1 package, not only the docs.

### 1. Event schema: `node_info` and `output`

ADK 2.0 adds `Event.node_info` and `Event.output`. Readers that assume a 1.x event shape, or that serialize events with a closed schema, must ignore extra fields.

This repo does **not** implement a custom `BaseSessionService`. It uses in-memory sessions. The readers that walk ADK events are:

- `orchestrator_core/server.py` (`AdkChatBackend.send` reads `event.content.parts[].text` and `event.author`)
- `evals/driver.py` (`AdkChatDriver._send`, same fields)
- `scripts/live_smoke.py` (same)
- `tests/test_safety_gates.py` (constructs `Event(...)` and reads the last event text)
- `cloud_orchestrator/agents/orchestrator/agent.py` (constructs `Event` and copies events to hide helper text)

Our own session **keys** (`planned_plan`, `create_resources`, `approved`, …) stay. `docs/session_state.md` must mention the new ADK event fields.

### 2. `BaseAgent` is a `BaseNode`; `_run_async_impl` still runs

The 2.0 migration page says custom `_run_async_impl` overrides are bypassed. In **installed 2.17.1**, `BaseAgent.run_async` still calls `_run_with_lifecycle(..., self._run_async_impl)`. Custom agents still work.

The current orchestrator is a custom `BaseAgent` that runs planner, guard, and worker and suppresses helper chat text:

- `cloud_orchestrator/agents/orchestrator/agent.py`

That pattern is the Swarm 2 workaround. ADK 2's replacement is a `Workflow` graph. `SequentialAgent` still exists but is deprecated: constructing one warns that it will be removed in favor of `Workflow`.

`InMemoryRunner` now takes `agent=` (`BaseAgent`) **or** `node=` (`BaseNode`). `Workflow` is a `BaseNode`, not a `BaseAgent`. `adk web` loads `root_agent` as a `BaseNode`, so a `Workflow` root is valid. Call sites that pass `agent=` must switch to `node=` when the root is a workflow:

- `orchestrator_core/server.py`
- `evals/driver.py`
- `scripts/live_smoke.py`
- `tests/test_safety_gates.py`

### 3. AgentTool still uses a detached session

`google.adk.tools.AgentTool` is exported from `google.adk.tools` in 2.17.1 (it was not in 1.2.1). The implementation still:

- creates a nested `InMemorySessionService`
- copies parent state in, then forwards `state_delta` back
- **cannot resume** a nested HITL pause (`adk_request_confirmation`) because the nested session is discarded

The planner, guard, and worker share one session (`planned_plan`, `guard_status`, `created_resources`). AgentTool is the wrong tool for that, and it cannot host PAID-step confirmation. The 2.17.1 docstring says direct `AgentTool` use is discouraged in favor of `mode='single_turn'` sub-agents.

`cloud_orchestrator/agents/orchestrator/tests/test_conversation_ux.py` currently asserts that `google.adk.tools.AgentTool` is **not** exported. That assertion must change.

### 4. LlmAgent `mode='single_turn'`

Installed `LlmAgent.mode` accepts `'chat' | 'task' | 'single_turn'`. Docs: default is `chat` as a sub-agent and `single_turn` as a workflow node. Single-turn agents complete a task without chatting with the user. That is the clean way to keep helper agents silent.

Files that construct helper `Agent`s:

- `cloud_orchestrator/agents/planner_agent/agent.py`
- `cloud_orchestrator/agents/guard_agent/guard.py`
- `cloud_orchestrator/agents/worker_hub_agent/agent.py`

A workflow node that is an `LlmAgent` in `chat` mode is only allowed directly after `START`. Helpers after the first node must be `single_turn` or functions.

### 5. Callback parameter names stayed; types and tests did not

Installed callback pipeline still invokes:

- agent callbacks with keyword `callback_context=`
- tool callbacks with keywords `tool=`, `args=`, `tool_context=`, `tool_response=`
- model callbacks with `callback_context=` and `llm_request=`

`CallbackContext` and `ToolContext` are aliases of `Context`. Keyword-only names in our callbacks still bind.

What **does** break:

- `tests/test_devlog.py` asserts `google.adk.__version__ == "1.2.1"` and inspects 1.2.1 private handler source (`_BaseAgent__handle_before_agent_callback`). The 2.17.1 handler is `_handle_before_agent_callback` and still passes `callback_context=callback_context`.
- Comments in `orchestrator_core/devlog.py` say "ADK 1.2.1".

`require_planning` in `cloud_orchestrator/agents/planner_agent/agent.py` uses `callback_context` and `llm_request`. Those names still match.

### 6. Tool confirmation (human in the loop) is present

Installed APIs:

- `FunctionTool(func, require_confirmation=True)` or a callable
- `Context.request_confirmation(hint=..., payload=...)`
- pause event: function call named `adk_request_confirmation`
- resume: function response with the same id and a `ToolConfirmation` payload (`confirmed`: true/false)
- `App.resumability_config` / `ResumabilityConfig(is_resumable=True)` so a pause can resume

PAID and destructive steps today are gated only by `plan.approved` and the worker returning `needs_approval`. The upgrade should add ADK confirmation on `execute_session_plan` when those steps are not already approved, and keep `plan.approved` as the record.

Files:

- `cloud_orchestrator/agents/worker_hub_agent/agent.py`
- `orchestrator_core/server.py` and `evals/driver.py` (must be able to answer a confirmation pause)
- `web/app.js` if the local UI needs a confirm path
- `docs/session_state.md`

`orchestrator_core/plan.py` stays frozen. `approved` already exists on `Plan`.

### 7. Custom BaseAgent event mutation

The current orchestrator copies helper events and sets `content = None` so the user never sees helper text. That is the 1.2.1 workaround. A Workflow whose helper nodes are `single_turn`, plus one speak function that yields the orchestrator reply, removes the need to strip content.

`tests/test_safety_gates.py` builds stub `BaseAgent`s with `_run_async_impl` and an `Orchestrator(...)`. Those tests must follow the new root type.

### 8. Model name and `.env`

Configured model: `gemini-3.5-flash-lite`. Google's Gemini platform page (updated 2026-12-25) lists that id as GA, retirement 2027-07-21 or later. ADK 2.17.1 `LlmAgent.DEFAULT_MODEL` is `gemini-3.5-flash`. The configured name remains valid. Keep it configurable as `MODEL` in `.env`.

Hardcoded model strings that ignore `MODEL`:

- `cloud_orchestrator/agents/auth_agent.py`
- `cloud_orchestrator/agents/gke_worker_agent/agent.py`
- `cloud_orchestrator/agents/vertex_ai_agent/agent.py`
- `cloud_orchestrator/agent.py`

Already reading `MODEL`: planner, guard, worker, `scripts/live_smoke.py`, `scripts/setup_cloud.py`. `.env.example` already has `MODEL=gemini-3.5-flash-lite`.

Planner JSON still goes through `google.genai.Client().models.generate_content` in `planner.default_complete`. That API exists on `google-genai` 2.34.0. Offline tests must not call it.

### 9. Tool declaration helper

`test_tool_declarations.py` calls `tool._get_declaration()`. That private method still exists on ADK tools in 2.17.1.

### 10. Docs and comments that name 1.2.1

- `docs/ui.md`
- `docs/session_state.md`
- `orchestrator_core/server.py` module docstring and `/health` fallback `"1.2.1"`
- `evals/driver.py`
- `SWARM2_SUMMARY.md` (historical; leave unless a short upgrade pointer is needed)
- `cloud_orchestrator/agents/worker_hub_agent/agent.py` and `planner_tool.py` comments about ADK 1.2.1 annotation bugs. Re-check on 2.17.1; keep the no-future-annotations workaround unless inspection shows it is gone.

### 11. Frozen files

Do not edit unless a change is unavoidable:

- `orchestrator_core/registry.py`, `plan.py`, `results.py`, `runner.py`, `validate.py`, `testing.py`, `events.py`

`orchestrator_core/messages.py` stays; the orchestrator still builds Swarm 2 cards from session state.

### 12. What this repo does **not** need

- No custom session DB schema migration (`adk migrate session`).
- No `_run_async_impl` removal: 2.17.1 still calls it. The orchestrator still moves off that custom agent because Workflow is the supported sequential pattern.
- No `shell=True` anywhere. Keep it that way.

## Planned code shape (decisions)

1. Root is a `Workflow` named `orchestrator`: planner → route → optional guard → route → optional worker → speak. Only the speak node yields user-visible text. Cards still come from `orchestrator_core/messages.py` via `reply_from_state`.
2. Helper agents use `mode='single_turn'` so they do not chat with the user.
3. AgentTool is not used: detached session, and HITL cannot resume inside it.
4. `execute_session_plan` uses `FunctionTool(..., require_confirmation=...)` when the plan has PAID or destructive steps that are not already in `approved`. A confirmed pause writes those step ids into `approved`. A decline leaves the plan unexecuted.
5. Fake `BaseLlm` drives the real ADK runner in tests and when `FAKE_LLM=1` (for `adk web` and the local server smoke checks). Planner JSON is scripted through the same fake path so `default_complete` never calls Gemini in those runs.
6. Frozen `orchestrator_core` contract files stay unchanged.

## Live checks this upgrade cannot prove

Offline tests and a fake LLM do not prove Vertex, ADC, or a real Gemini tool-calling loop. Those stay on the live checklist in `UPGRADE_SUMMARY.md`.
