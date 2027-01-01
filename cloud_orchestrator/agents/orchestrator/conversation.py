"""Single-voice conversation: format one user reply and run offline turns.

The live ADK orchestrator calls ``reply_from_state`` after the helper agents
finish. Tests call ``run_turn`` with scripted planner replies and a fake
runner. Helper agents never contribute chat text.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable, Optional

from orchestrator_core import notes as result_notes
from orchestrator_core import plain_errors, secrecy, secret_box, terminal
from orchestrator_core.built import outcome
from orchestrator_core.events import emit
from orchestrator_core.messages import (
    check_it_card,
    error_card,
    plan_card,
    progress_line,
    question_card,
    results_card,
    sanitize_user_text,
)
from orchestrator_core.plan import Plan
from orchestrator_core.results import redact

from cloud_orchestrator.agents import consent
from cloud_orchestrator.agents.orchestrator.blocked import blocked_words, told_once, warning_words
from cloud_orchestrator.agents.planner_agent import replies
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.planner_agent.planner import plan_turn

CompleteFn = Callable[[str], str]


def _get(state: Any, key: str, default: Any = None) -> Any:
    if state is None:
        return default
    getter = getattr(state, "get", None)
    if callable(getter):
        return getter(key, default)
    return default


def _set(state: Any, key: str, value: Any) -> None:
    if state is None:
        return
    state[key] = value


def _secrets_from_state(state: Any) -> tuple[str, ...]:
    """Secrets to hide in the reply: the ones typed in a box this turn, and any the model wrote into the plan."""
    plan = _get(state, sess.CURRENT_PLAN) or _get(state, sess.PLANNED_PLAN) or {}
    return (*secret_box.known(), *secrecy.collect(plan))


def emit_phase(message: str, **data: Any) -> None:
    emit("phase", "orchestrator", message, data=data)


def emit_question(questions: list[str]) -> None:
    emit(
        "question",
        "orchestrator",
        f"asking {len(questions)} question(s)",
        data={"questions": list(questions)},
    )


def emit_plan(plan: Any) -> None:
    payload = plan if isinstance(plan, dict) else {}
    emit(
        "plan",
        "orchestrator",
        "plan ready",
        data={"plan": payload},
    )


def emit_summary(message: str, **data: Any) -> None:
    emit("summary", "orchestrator", message, data=data)


def emit_error(message: str) -> None:
    emit("error", "orchestrator", message)


def _really_ran(summary: Any) -> bool:
    return isinstance(summary, dict) and summary.get("executed") is True and not summary.get("dry_run")


def chat_note(state: Any) -> str:
    """One fixed line when something in the last message was hidden, else ""."""
    why = _get(state, sess.HID_SOMETHING)
    if not why:
        return ""
    return replies.hid_a_word() if why == "word" else replies.not_in_the_chat()


def reply_from_state(state: Any, latest: str = "", *, diagram: bool = False) -> str:
    """Build the one user-visible Markdown reply from session state. `diagram` is for a screen that draws Mermaid."""
    parts = [chat_note(state), _not_again(_reply(state), state), _diagram(state) if diagram else ""]
    return "\n\n".join(part for part in parts if part)


_LAST = "last_reply"  # Session key.
_LONG = 120
SAME_ANSWER = "My answer above still stands, sorry. I can help with something else: tell me what you want to build or remove."
SAME_WAITING = "That's the same as just above. Your plan is still waiting for your yes."


def _not_again(reply: str, state: Any) -> str:
    """A long answer that was just given is not given again. Plans, questions, results and how to say yes always are."""
    secrets = _secrets_from_state(state)
    only_words = reply == sanitize_user_text(str(_get(state, sess.PLANNER_REPLY) or ""), secrets)
    if only_words and len(reply) > _LONG and reply == _get(state, _LAST):
        plan = consent.waiting_plan(state)
        return sanitize_user_text(f"{SAME_WAITING} {consent.how_to_agree(plan.steps, plan.project)}", secrets) if plan else SAME_ANSWER
    _set(state, _LAST, reply)
    return reply


def _diagram(state: Any) -> str:
    """The plan as a Mermaid block, or "" when this turn did not show a plan."""
    drawn = _get(state, sess.DIAGRAM_MERMAID)
    if not drawn or _get(state, sess.NEEDS_CLARIFICATION) or _get(state, sess.CREATE_RESOURCES):
        return ""
    return f"```mermaid\n{str(drawn).strip()}\n```"


def _reply(state: Any) -> str:
    secrets = _secrets_from_state(state)
    notes = [str(note) for note in _get(state, sess.PLAN_NOTES) or []]

    if _get(state, sess.NEEDS_CLARIFICATION):
        questions = list(_get(state, sess.CLARIFICATION_QUESTIONS) or [])
        if not questions:
            reply = str(_get(state, sess.PLANNER_REPLY) or "")
            if reply:
                return sanitize_user_text(reply, secrets)
            return sanitize_user_text(
                error_card("I need a bit more information before I can plan this."),
                secrets,
            )
        # The planner already left out what was asked or said before. See planner_agent/memory.py.
        emit_question(questions)
        text = "\n\n".join([question_card(questions), *notes])
        return sanitize_user_text(text, secrets)

    plan = _get(state, sess.PLANNED_PLAN) or _get(state, sess.CURRENT_PLAN)
    if (not isinstance(plan, dict) or not plan.get("steps")) and _get(state, sess.PLANNED_TOOL_CALLS):
        plan = {
            "project": _get(state, sess.PLANNED_PROJECT_ID) or "",
            "region": "",
            "steps": list(_get(state, sess.PLANNED_TOOL_CALLS) or []),
            "create_resources": _get(state, sess.CREATE_RESOURCES) is True,
        }
    create = _get(state, sess.CREATE_RESOURCES) is True
    if (not isinstance(plan, dict) or not plan.get("steps")) and not create:
        reply = str(_get(state, sess.PLANNER_REPLY) or "")
        if reply:
            return sanitize_user_text(reply, secrets)
        return sanitize_user_text(
            error_card("I could not build a plan from that message."),
            secrets,
        )
    if not isinstance(plan, dict):
        plan = {}

    offers = list(_get(state, sess.PENDING_DELETE_OFFERS) or [])
    emit_plan(redact(plan, secrets))

    worker_summary = _get(state, sess.WORKER_SUMMARY)
    worker_results = list(_get(state, sess.WORKER_RESULTS) or [])
    guard_status = str(_get(state, sess.GUARD_STATUS) or "").upper()

    if guard_status not in {"PASS", "WARN"}:
        message = str(_get(state, sess.GUARD_MESSAGE) or "") if guard_status == "BLOCK" else ""
        why, then = blocked_words(guard_status, message, str(plan.get("project") or ""))
        emit_error(message or "the project check did not run")
        if create:
            text = error_card(f"{why} Nothing was created.", then)
        else:
            text = plan_card(plan, offers=offers, notes=notes)
            text += "\n\n" + error_card(why, then)
        return sanitize_user_text(text, secrets)

    if create and worker_results and isinstance(worker_summary, dict) and worker_summary.get("dry_run"):
        emit_summary("practice run", success=True)
        text = (
            "This was a practice run because `DRY_RUN` is on. Nothing was created. "
            "Turn it off in your settings to build for real."
        )
        return sanitize_user_text("\n\n".join([text, *notes]), secrets)

    if create and worker_results:
        success = True
        if isinstance(worker_summary, dict):
            success = bool(worker_summary.get("success"))
        total = len(worker_results)
        built = sum(
            1
            for item in worker_results
            if str(item.get("status") or "") in {"created", "exists_owned", "updated", "deleted", "ok"}
        )
        unsaved = any(outcome(item) == "not_saved" for item in worker_results)
        progress = progress_line("running" if not success else "not_saved" if unsaved else "done", built, total)
        card = results_card(
            worker_results,
            plan=plan,
            success=success,
        )
        text = "\n\n".join([progress, card, *notes])
        emit_summary("results ready" if success else "run finished with problems", success=success)
        if not success:
            failed = [
                item
                for item in worker_results
                if str(item.get("status") or "") in {"failed", "not_supported", "needs_approval"}
            ]
            if failed:
                first = failed[0]
                text += "\n\n" + error_card(
                    result_notes.note(first, str(plan.get("project") or "")) or str(first.get("status") or "A step did not finish."),
                    "Tell me how you want to fix that step, then ask me to try again.",
                )
        elif _really_ran(worker_summary):
            check = check_it_card(worker_results, plan)
            text = "\n\n".join(part for part in (text, check) if part)
        return sanitize_user_text(text, secrets)

    if create and not worker_results:
        error = str(worker_summary.get("error") or "") if isinstance(worker_summary, dict) else ""
        error = plain_errors.explain(error, str(plan.get("project") or ""))[0] if error else ""
        emit_error("a yes was given but nothing ran")
        return sanitize_user_text(error_card(f"Nothing was created. {error}".strip()), secrets)

    warnings = told_once(list(_get(state, "guard_reasons") or []), state)
    card = plan_card(
        plan,
        agree=consent.how_to_agree(Plan.model_validate(plan).steps, str(plan.get("project") or "")),
        offers=offers,
        notes=notes,
        warnings=warning_words(warnings),
    )
    consent.offer(state, warnings)
    terminal.before_build(Plan.model_validate(plan).steps)
    emit_summary("plan shown")
    return sanitize_user_text(card, secrets)


def run_turn(
    user_text: str,
    state: Optional[dict[str, Any]] = None,
    complete_fn: Optional[CompleteFn] = None,
    *,
    run_helpers: bool = True,
    secrets: Optional[secret_box.Typed] = None,
) -> str:
    """Plan one turn offline, optionally check and build, then speak once."""
    with secret_box.holding(secrets):
        return _run_turn(user_text, {} if state is None else state, complete_fn, run_helpers)


def _run_turn(user_text: str, state: dict[str, Any], complete_fn: Optional[CompleteFn], run_helpers: bool) -> str:
    user_text = secrecy.hide_typed(user_text, state)
    emit_phase("Planning")
    result = plan_turn(user_text, state=state, complete_fn=complete_fn)

    if result.needs_clarification:
        return reply_from_state(state, user_text)

    if not run_helpers:
        return reply_from_state(state, user_text)

    # The same tools the live agents run, so offline tests cover the real path.
    from cloud_orchestrator.agents.guard_agent.guard import check_session_plan
    from cloud_orchestrator.agents.orchestrator.flow import should_run_worker, stages_after_planner
    from cloud_orchestrator.agents.worker_hub_agent.hub import execute_session_plan

    tools = SimpleNamespace(state=state)
    if "guard" in stages_after_planner(state):
        emit_phase("Checking")
        check_session_plan(tools)

    if should_run_worker(state):
        emit_phase("Building")
        execute_session_plan(tools)

    return reply_from_state(state, user_text)
