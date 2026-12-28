# Session state

Shared ADK session keys used by the planner and orchestrator. Guard and worker
keys are listed because those agents read or write the same session.

## Planner writes

| Key | Writer | When it resets |
| --- | --- | --- |
| `original_user_request` | Planner | First user message of the session. Not overwritten by later answers. Cleared only when the session ends. |
| `conversation` | Planner | Appended on every planning turn. Cleared only when the session ends. |
| `user_answers` | Planner | Appended when a later message is not the original request. Cleared only when the session ends. |
| `needs_clarification` | Planner | Set `true` when this turn asks a question. Set `false` when a full plan is stored. |
| `clarification_questions` | Planner | Replaced each turn. Empty when a plan is stored. |
| `current_plan` | Planner | Last proposed plan, including a plan waiting for answers or approval. Replaced each successful parse. Not used as the executable list while `needs_clarification` is true. |
| `planned_plan` | Planner | Executable plan for this turn. Cleared when the planner asks a question. |
| `planned_tool_calls` | Planner | Step list copied from `planned_plan` for guard and worker readers. Set to `[]` when a question is asked, so an old plan is never executed. |
| `planned_project_id` | Planner | Project on the stored plan. Unchanged on a question turn except that execution is blocked by `needs_clarification`. |
| `create_resources` | Planner | Decided again on every turn from that turn's wording. Never sticky. Forced `false` while a question is open. |
| `approved` | Planner | Step ids or action names the user explicitly approved. Replaced each planned turn. |
| `plan_hash` | Planner | Hash of the stored executable plan. Cleared indirectly when a question turn drops `planned_plan` consumers via empty `planned_tool_calls`. |
| `diagram_mermaid` | Planner | Mermaid text for the current plan. Empty on a question turn. |
| `reply_language` | Planner | `en` or `es` detected from the conversation. Updated every turn. |
| `planner_reply` | Planner | User-facing reply for this turn, with secrets redacted. Replaced every turn. |
| `skipped_actions` | Planner | Actions dropped because they were unknown, experimental and unnamed, or Firestore the user did not ask for. Replaced every planned turn. |
| `pending_delete_offers` | Planner | Notes that a previously created resource is no longer in the plan. The planner offers a delete step and does not delete. Replaced every planned turn. |

## Guard writes

| Key | Writer | When it resets |
| --- | --- | --- |
| `guard_status` | Guard | Written by `check_session_plan` after the guard reviews the current plan. The orchestrator reads it before the worker. A new planning turn clears it. |
| `plan_turn_id`, `plan_turn_result` | Planner | Written by `build_tool_plan`. The orchestrator runs the guard and worker only if this turn was planned. |
| `guard_message` | Guard | Same lifetime as `guard_status`. |

## Worker writes

| Key | Writer | When it resets |
| --- | --- | --- |
| `created_resources` | Worker | Appended by `execute_session_plan` when a step is created or already owned. The planner reads this on follow-ups. Cleared only when the session ends. |
| `worker_results` | Worker | Last run's per-step results. Replaced by the next worker run. |
| `worker_summary` | Worker | Last run summary. Replaced by the next worker run. |

## Orchestrator reads

The orchestrator reads `needs_clarification`, `planned_tool_calls`, `planned_plan`,
`create_resources`, and `guard_status`. It does not write session keys.

## ADK events

ADK 2 events add `node_info` and `output`. Readers ignore fields they do not use.
User-visible chat text comes from the orchestrator speak node. Helper agents run
in `single_turn` mode and do not supply the chat reply.

When `execute_session_plan` needs confirmation, ADK pauses with a function call
named `adk_request_confirmation`. A yes writes the pending paid or destructive
step ids into `approved`. A no leaves the plan unexecuted. `plan.approved` stays
the record of what the user approved.

## Rules

- A question turn returns the questions and never the old executable plan.
- `create_resources` is decided per turn. A previous `true` does not force the next turn to create.
- Secret values may sit in plan params for the worker. Replies, logs, and diagrams use redaction and must not repeat them.
- Planning never creates a `-dag-images` bucket. The diagram is Mermaid in session and in the reply.
