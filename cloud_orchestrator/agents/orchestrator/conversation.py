"""Single-voice conversation: format one user reply and run offline turns.

The live ADK orchestrator calls ``reply_from_state`` after the helper agents
finish. Tests call ``run_turn`` with scripted planner replies and a fake
runner. Helper agents never contribute chat text.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from orchestrator_core.events import emit
from orchestrator_core.messages import (
    check_it_card,
    conversation_blob,
    error_card,
    plan_card,
    progress_lines,
    question_card,
    results_card,
    sanitize_user_text,
    select_questions,
)
from orchestrator_core.results import SECRET_KEYS, redact

from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.planner_agent.planner import detect_language, plan_turn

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


def _language(state: Any, user_text: str = "") -> str:
    stored = str(_get(state, sess.REPLY_LANGUAGE) or "")
    if stored in {"en", "es"}:
        return stored
    blob = " ".join([user_text, conversation_blob(state)])
    return detect_language(blob)


def _secrets_from_state(state: Any) -> tuple[str, ...]:
    found: list[str] = []
    blob = conversation_blob(state)
    plan = _get(state, sess.CURRENT_PLAN) or _get(state, sess.PLANNED_PLAN) or {}
    if isinstance(plan, dict):
        for step in plan.get("steps") or []:
            params = (step or {}).get("params") or {}
            for key, value in params.items():
                lowered = str(key).lower()
                if lowered.endswith(("_id", "_name")):
                    continue  # secret_id is the secret's name, which the user should see.
                if lowered in SECRET_KEYS or any(token in lowered for token in ("password", "secret", "token", "api_key")):
                    if isinstance(value, str) and value:
                        found.append(value)
    # Values the user typed after a password label.
    import re

    for match in re.finditer(
        r"(?:password|passwd|secret|contraseña)\s*[:=]?\s*(\S+)",
        blob,
        flags=re.I,
    ):
        value = match.group(1).strip(".,;")
        if value and value.lower() not in {"safely", "safe"}:
            found.append(value)
    uniq: list[str] = []
    for item in found:
        if item and item not in uniq and item != "***":
            uniq.append(item)
    uniq.sort(key=len, reverse=True)
    return tuple(uniq)


def _user_text(state: Any, latest: str = "") -> str:
    original = str(_get(state, sess.ORIGINAL_USER_REQUEST) or "")
    return original or latest or conversation_blob(state)


def emit_phase(message: str, **data: Any) -> None:
    emit("phase", "orchestrator", message, data=data)


def emit_question(questions: list[str], language: str) -> None:
    emit(
        "question",
        "orchestrator",
        f"asking {len(questions)} question(s)",
        data={"questions": list(questions), "language": language},
    )


def emit_plan(plan: Any, language: str) -> None:
    payload = plan if isinstance(plan, dict) else {}
    emit(
        "plan",
        "orchestrator",
        "plan ready",
        data={"plan": payload, "language": language},
    )


def emit_summary(message: str, **data: Any) -> None:
    emit("summary", "orchestrator", message, data=data)


def emit_error(message: str) -> None:
    emit("error", "orchestrator", message)


def _really_ran(summary: Any) -> bool:
    return isinstance(summary, dict) and summary.get("executed") is True and not summary.get("dry_run")


def reply_from_state(state: Any, latest: str = "") -> str:
    """Build the one user-visible Markdown reply from session state."""
    language = _language(state, latest)
    secrets = _secrets_from_state(state)
    user_text = _user_text(state, latest)
    conversation = conversation_blob(state) or latest
    notes = [str(note) for note in _get(state, sess.PLAN_NOTES) or []]
    whys = _get(state, sess.STEP_WHYS) or {}

    if _get(state, sess.NEEDS_CLARIFICATION):
        questions = list(_get(state, sess.CLARIFICATION_QUESTIONS) or [])
        if not questions:
            reply = str(_get(state, sess.PLANNER_REPLY) or "")
            if reply:
                return sanitize_user_text(reply, secrets)
            return sanitize_user_text(
                error_card(
                    "I need a bit more information before I can plan this."
                    if language != "es"
                    else "Necesito un poco más de información antes de planificar esto.",
                    language=language,
                ),
                secrets,
            )
        chosen = select_questions(questions, conversation)
        emit_question(chosen, language)
        text = "\n\n".join([question_card(chosen, language, conversation), *notes])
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
            error_card(
                "I could not build a plan from that message."
                if language != "es"
                else "No pude armar un plan con ese mensaje.",
                language=language,
            ),
            secrets,
        )
    if not isinstance(plan, dict):
        plan = {}

    mermaid = str(_get(state, sess.DIAGRAM_MERMAID) or "")
    offers = list(_get(state, sess.PENDING_DELETE_OFFERS) or [])
    emit_plan(redact(plan, secrets), language)

    worker_summary = _get(state, sess.WORKER_SUMMARY)
    worker_results = list(_get(state, sess.WORKER_RESULTS) or [])
    guard_status = str(_get(state, sess.GUARD_STATUS) or "").upper()

    if create and guard_status == "BLOCK":
        reason = str(_get(state, sess.GUARD_MESSAGE) or "The project check did not pass.")
        emit_error(reason)
        return sanitize_user_text(
            error_card(
                reason,
                "Fix the project, billing, or allow-list issue, then ask me to build it again."
                if language != "es"
                else "Corrige el proyecto, la facturación o la lista permitida, y pide construirlo otra vez.",
                language,
            ),
            secrets,
        )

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
        progress = progress_lines(
            language=language,
            planning="done",
            checking="done" if guard_status in {"PASS", "WARN"} else "pending",
            building="done" if success else "running",
            built=built,
            total=total,
        )
        card = results_card(
            worker_results,
            plan=plan,
            language=language,
            user_text=user_text,
            success=success,
            whys=whys,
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
                    str(first.get("message") or first.get("status") or "A step did not finish."),
                    "Tell me how you want to fix that step, then ask me to try again."
                    if language != "es"
                    else "Dime cómo quieres corregir ese paso y pide intentarlo de nuevo.",
                    language,
                )
        elif _really_ran(worker_summary):
            check = check_it_card(worker_results, plan, language)
            text = "\n\n".join(part for part in (text, check) if part)
        return sanitize_user_text(text, secrets)

    if create and not worker_results:
        status = guard_status or "not checked"
        emit_error(f"create requested but nothing ran ({status})")
        if guard_status in {"PASS", "WARN"}:
            message = (
                "Nothing was created. The paid or destructive step was not approved."
                if language != "es"
                else "No se creó nada. El paso de pago o destructivo no fue aprobado."
            )
        else:
            message = (
                "Nothing was created. The project check did not clear this plan."
                if language != "es"
                else "No se creó nada. La revisión del proyecto no aprobó este plan."
            )
        return sanitize_user_text(error_card(message, language=language), secrets)

    card = plan_card(
        plan,
        language=language,
        mermaid=mermaid,
        user_text=user_text,
        create_resources=False,
        offers=offers,
        whys=whys,
        notes=notes,
    )
    progress = progress_lines(
        language=language,
        planning="done",
        checking="done" if guard_status in {"PASS", "WARN"} else "skipped",
        building="skipped",
    )
    emit_summary("plan shown")
    return sanitize_user_text(f"{progress}\n\n{card}", secrets)


def run_turn(
    user_text: str,
    state: Optional[dict[str, Any]] = None,
    complete_fn: Optional[CompleteFn] = None,
    *,
    run_helpers: bool = True,
) -> str:
    """Plan one turn offline, optionally check and build, then speak once."""
    if state is None:
        state = {}
    language = detect_language(
        " ".join([user_text, str(state.get(sess.ORIGINAL_USER_REQUEST) or "")])
    )
    emit_phase("Planning", language=language)
    result = plan_turn(user_text, state=state, complete_fn=complete_fn)
    language = result.language or language

    if result.needs_clarification:
        return reply_from_state(state, user_text)

    if not run_helpers:
        return reply_from_state(state, user_text)

    from cloud_orchestrator.agents.guard_agent.tools.check import check_plan
    from cloud_orchestrator.agents.orchestrator.flow import should_run_worker, stages_after_planner
    from cloud_orchestrator.agents.orchestrator_gate import guard_cleared
    from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan

    if "guard" in stages_after_planner(state):
        emit_phase("Checking", language=language)
        report = check_plan(state.get(sess.PLANNED_PLAN) or {})
        state[sess.GUARD_STATUS] = report.get("status")
        state[sess.GUARD_PLAN_HASH] = state.get(sess.PLAN_HASH)
        reasons = report.get("reasons") or []
        state[sess.GUARD_MESSAGE] = "; ".join(str(item) for item in reasons)

    if should_run_worker(state) and guard_cleared(state):
        emit_phase("Building", language=language)
        plan = state.get(sess.PLANNED_PLAN) or {}
        approved = list(state.get(sess.APPROVED) or plan.get("approved") or [])
        summary = execute_plan(plan, approved=approved, dry_run=False)
        state[sess.WORKER_RESULTS] = list(summary.get("results") or [])
        state[sess.WORKER_SUMMARY] = summary
        created = list(state.get(sess.CREATED_RESOURCES) or [])
        for item in state[sess.WORKER_RESULTS]:
            if str(item.get("status") or "") in {"created", "exists_owned", "updated", "ok"}:
                row = {
                    "action": item.get("action"),
                    "resource": item.get("resource"),
                    "status": item.get("status"),
                }
                if row not in created:
                    created.append(row)
        state[sess.CREATED_RESOURCES] = created

    return reply_from_state(state, user_text)
