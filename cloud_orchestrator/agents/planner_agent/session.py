"""Session keys owned or read by the planner. See docs/how-it-works.md."""

from __future__ import annotations

# Planner writes these on every planning turn.
ORIGINAL_USER_REQUEST = "original_user_request"
CONVERSATION = "conversation"
USER_ANSWERS = "user_answers"
NEEDS_CLARIFICATION = "needs_clarification"
CLARIFICATION_QUESTIONS = "clarification_questions"
CURRENT_PLAN = "current_plan"
PLANNED_PLAN = "planned_plan"
PLANNED_TOOL_CALLS = "planned_tool_calls"
PLANNED_PROJECT_ID = "planned_project_id"
CREATE_RESOURCES = "create_resources"
APPROVED = "approved"
PLAN_HASH = "plan_hash"
DIAGRAM_MERMAID = "diagram_mermaid"
PLANNER_REPLY = "planner_reply"
SKIPPED_ACTIONS = "skipped_actions"
PENDING_DELETE_OFFERS = "pending_delete_offers"
PLAN_NOTES = "plan_notes"  # Pieces that code left out, and how to add them.

HID_SOMETHING = "hid_something"  # "given" when a password in the last message was thrown away, "word" when a word was, to be safe.

# The memory of the session. Only "start over" empties it. See memory.py.
ASKED = "asked_questions"  # Every question that went out, how often, and what the user then said.
EARLIER = "said_earlier"  # What the user said before they cancelled a plan. It can't let anyone in or open anything.
PLAN_THAT_RAN = "plan_that_ran"  # The hash of the last plan that was built, so its steps do not count as waiting.
FAILED_STEPS = "failed_steps"  # What the last build could not finish.

# Written by the worker (or a test double). Planner only reads them.
CREATED_RESOURCES = "created_resources"
WORKER_RESULTS = "worker_results"
WORKER_SUMMARY = "worker_summary"

# Written by the guard. Planner and orchestrator read them.
GUARD_STATUS = "guard_status"
GUARD_MESSAGE = "guard_message"
GUARD_PLAN_HASH = "guard_plan_hash"

# Written by build_tool_plan: which user turn was planned, and its result.
PLAN_TURN_ID = "plan_turn_id"
PLAN_TURN_RESULT = "plan_turn_result"

PLANNER_KEYS = (
    ORIGINAL_USER_REQUEST,
    CONVERSATION,
    USER_ANSWERS,
    NEEDS_CLARIFICATION,
    CLARIFICATION_QUESTIONS,
    CURRENT_PLAN,
    PLANNED_PLAN,
    PLANNED_TOOL_CALLS,
    PLANNED_PROJECT_ID,
    CREATE_RESOURCES,
    APPROVED,
    PLAN_HASH,
    DIAGRAM_MERMAID,
    PLANNER_REPLY,
    SKIPPED_ACTIONS,
    PENDING_DELETE_OFFERS,
    PLAN_NOTES,
)
