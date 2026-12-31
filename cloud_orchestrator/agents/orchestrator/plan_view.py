"""The plan on the session, described for the website in the same words as the chat."""

from __future__ import annotations

from typing import Any

from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator.blocked import blocked_code, blocked_words, warning_words
from cloud_orchestrator.agents.planner_agent import session as sess
from orchestrator_core import costs, plan_facts, secret_box
from orchestrator_core.messages import resource_from_step
from orchestrator_core.plain_words import purpose, step_note, type_name
from orchestrator_core.registry import get, secret_fields


def waiting_reasons(state: Any) -> list[str]:
    """What the guard said when this plan was shown."""
    return list((state.get(consent.WAITING) or {}).get("warnings") or [])


def no_plan() -> dict[str, Any]:
    return {
        "plan_steps": [], "cost_line": "", "notes": [], "warnings": [], "agree_text": "", "plan_id": "", "plan_hash": "", "blocked": None,
    }


def plan_view(state: Any) -> dict[str, Any]:
    """The plan and how to agree to it. All empty when no plan is on show. A yes must send plan_id and plan_hash back."""
    waiting = consent.waiting_plan(state)
    # After a question or a cancel, the last plan is no longer on show.
    plan = waiting or (None if state.get(sess.NEEDS_CLARIFICATION) else consent.session_plan(state))
    if plan is None:
        return no_plan()
    language = str(state.get(sess.REPLY_LANGUAGE) or "en")
    whys = (state[consent.WAITING]["whys"] if waiting else state.get(sess.STEP_WHYS)) or {}
    people = plan_facts.people_to_name(plan.steps, plan.project)
    steps = []
    for step in plan.steps:
        found = get(step.action)
        name = resource_from_step(step.model_dump())
        note = step_note(step.action, language)
        shortest = secret_box.MIN_LENGTH.get(step.action)
        why = purpose(step.action, language, whys.get(step.id, ""))
        steps.append(
            {
                "id": step.id,
                "label": type_name(step.action, language),
                "name": "" if name == step.action else name,
                "why": f"{why}. {note}" if note else why,
                "cost": costs.tier(step.action),
                "cost_text": costs.cost_text(step.action, language),
                "destructive": bool(found and found.destructive),
                "removes": costs.removes(step.action),
                "facts": plan_facts.facts(step.action, step.params, language, name),
                "approval": consent.approval_text(step, language),
                "grant": {"who": people[step.id], "text": plan_facts.grant_text(step, language)} if step.id in people else None,
                "secrets": [
                    {"field": field, "label": plan_facts.secret_label(field, language), **({"min_length": shortest} if shortest else {})}
                    for field in secret_fields(step.action)
                ],
            }
        )
    blocked = None
    status = str(state.get(sess.GUARD_STATUS) or "").upper()
    if waiting is None and status not in {"PASS", "WARN"}:
        message = str(state.get(sess.GUARD_MESSAGE) or "")
        reason, then = blocked_words(status, message, plan.project, language)
        blocked = {"code": blocked_code(status, message), "reason": reason, "next": then}
    return {
        "plan_steps": steps,
        "cost_line": costs.cost_line(plan.steps, language),
        "notes": list((state[consent.WAITING].get("notes") if waiting else state.get(sess.PLAN_NOTES)) or []),  # What is not in it.
        "warnings": warning_words(waiting_reasons(state), language) if waiting else [],
        "agree_text": consent.agree_text(plan.steps, language, plan.project) if waiting else "",
        "plan_id": state[consent.WAITING]["id"] if waiting else "",
        "plan_hash": state[consent.WAITING]["hash"] if waiting else "",
        "blocked": blocked,
    }
