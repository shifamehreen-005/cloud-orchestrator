"""Developer terminal logs for the Cloud Orchestrator event bus.

Subscribe to ``orchestrator_core.events``. Do not edit that frozen module.
ADK 1.2.1 callbacks in this file emit handoff and tool-call events; they
always return None so agent and tool runs are never skipped or rewritten.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime
from typing import Any, Callable, Iterable, Optional, TextIO

from orchestrator_core import events
from orchestrator_core.results import REDACTED, SECRET_KEYS, redact

logger = logging.getLogger("orchestrator_core.devlog")

STYLES = ("pretty", "plain", "json")
LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

AGENT_ALIASES = {
    "orchestrator": "orchestrator",
    "planner_agent": "planner",
    "planner": "planner",
    "guard_agent_v1": "guard",
    "guard_agent": "guard",
    "guard": "guard",
    "worker_hub_agent": "worker",
    "worker": "worker",
    "gcloud": "gcloud",
}

KIND_LEVEL = {
    "phase": logging.INFO,
    "question": logging.INFO,
    "plan": logging.INFO,
    "step_start": logging.INFO,
    "step_end": logging.INFO,
    "summary": logging.INFO,
    "info": logging.INFO,
    "error": logging.ERROR,
}

WARN_STATUSES = {"warn", "warning", "unknown", "needs_approval"}
FAIL_STATUSES = {"failed", "fail", "error", "block", "not_supported"}
OK_STATUSES = {"created", "exists_owned", "updated", "deleted", "ok", "pass", "passed"}

_ASSIGN_SECRET = re.compile(
    r"(?i)\b("
    + "|".join(re.escape(k) for k in sorted(SECRET_KEYS | {"passwd", "pwd"}))
    + r")\b(\s*[:=]\s*)([^\s\"',}]+)"
)
_BEARER = re.compile(r"(?i)\b(bearer\s+)(\S+)")

_PLAIN_MARK = {
    "phase": "*",
    "question": "?",
    "plan": "#",
    "step_start": ">",
    "step_end": "+",
    "summary": "=",
    "info": "-",
    "error": "!",
}

_PRETTY_MARK = {
    "phase": "•",
    "question": "?",
    "plan": "▣",
    "step_start": "▶",
    "step_end": "✅",
    "summary": "■",
    "info": "·",
    "error": "❌",
}

_lock = threading.RLock()
_logger: Optional["DevLogger"] = None
_unsubscribe: Optional[Callable[[], None]] = None
_attached_ids: set[int] = set()
_agent_starts: dict[str, float] = {}
_tool_starts: dict[str, float] = {}


def _dispatch(event: events.Event) -> None:
    get_logger().handle(event)


def log_style() -> str:
    raw = (os.getenv("LOG_STYLE") or "pretty").strip().lower()
    return raw if raw in STYLES else "pretty"


def log_level() -> int:
    raw = (os.getenv("LOG_LEVEL") or "INFO").strip().upper()
    if raw.isdigit():
        return int(raw)
    return LEVELS.get(raw, logging.INFO)


def _print_enabled() -> bool:
    flag = (os.getenv("DEVLOG") or "").strip().lower()
    if flag in {"0", "false", "no", "off"}:
        return False
    if flag in {"1", "true", "yes", "on"}:
        return True
    # Keep pytest output clean unless a test asks for the printer.
    if os.getenv("PYTEST_VERSION") and not flag:
        return False
    return True


def canonical_agent(name: str) -> str:
    key = (name or "").strip()
    return AGENT_ALIASES.get(key, key or "orchestrator")


def agent_emoji(name: str) -> str:
    return events.AGENTS.get(canonical_agent(name), "•")


def _collect_secret_values(obj: Any, found: list[str]) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower() in SECRET_KEYS:
                if hasattr(value, "get_secret_value"):
                    secret = value.get_secret_value()
                else:
                    secret = value
                if isinstance(secret, str) and secret and secret != REDACTED:
                    found.append(secret)
            else:
                _collect_secret_values(value, found)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_secret_values(item, found)
    elif hasattr(obj, "get_secret_value"):
        secret = obj.get_secret_value()
        if isinstance(secret, str) and secret:
            found.append(secret)


def scrub(obj: Any, extra_secrets: Iterable[str] = ()) -> Any:
    """Redact secret keys, SecretStr values, assignment patterns, and known secrets."""
    found: list[str] = [s for s in extra_secrets if s]
    _collect_secret_values(obj, found)
    cleaned = redact(obj, tuple(found))
    return _scrub_strings(cleaned, tuple(found))


def _scrub_strings(obj: Any, secrets: tuple[str, ...]) -> Any:
    if isinstance(obj, dict):
        return {k: _scrub_strings(v, secrets) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(_scrub_strings(v, secrets) for v in obj)
    if isinstance(obj, str):
        text = obj
        for secret in secrets:
            if secret:
                text = text.replace(secret, REDACTED)
        text = _ASSIGN_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
        text = _BEARER.sub(lambda m: f"{m.group(1)}{REDACTED}", text)
        return text
    if hasattr(obj, "get_secret_value"):
        return REDACTED
    return obj


def _safe_event_dict(event: events.Event) -> dict[str, Any]:
    payload = event.to_dict() if hasattr(event, "to_dict") else dict(event)
    cleaned = scrub(payload)
    if not isinstance(cleaned, dict):
        return {"kind": "info", "agent": "orchestrator", "message": str(cleaned)}
    cleaned["message"] = str(cleaned.get("message") or "")
    cleaned["agent"] = canonical_agent(str(cleaned.get("agent") or ""))
    cleaned["kind"] = str(cleaned.get("kind") or "info")
    data = cleaned.get("data")
    cleaned["data"] = data if isinstance(data, dict) else {}
    return cleaned


def event_level(payload: dict[str, Any]) -> int:
    kind = str(payload.get("kind") or "info")
    status = str(payload.get("status") or "").strip().lower()
    message = str(payload.get("message") or "").lower()
    if kind == "error" or status in FAIL_STATUSES or " block" in f" {message}":
        return logging.ERROR
    if status in WARN_STATUSES or "⚠" in str(payload.get("message") or "") or "unknown" in message:
        return logging.WARNING
    if kind == "info" and str(payload.get("data", {}).get("level") or "").upper() == "DEBUG":
        return logging.DEBUG
    return KIND_LEVEL.get(kind, logging.INFO)


def _clock(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%H:%M:%S")
    except (TypeError, ValueError, OSError, OverflowError):
        return datetime.now().strftime("%H:%M:%S")


def _duration_text(seconds: Optional[float]) -> str:
    if seconds is None:
        return ""
    if seconds < 0:
        seconds = 0.0
    return f"({seconds:.1f} s)"


def _status_mark(style: str, payload: dict[str, Any]) -> str:
    kind = payload.get("kind") or "info"
    status = str(payload.get("status") or "").strip().lower()
    if style == "plain":
        if kind == "step_end":
            if status in FAIL_STATUSES:
                return "x"
            if status in WARN_STATUSES:
                return "!"
            return "+"
        if event_level(payload) >= logging.WARNING and kind != "summary":
            return "!"
        return _PLAIN_MARK.get(kind, "-")
    if kind == "step_end":
        if status in FAIL_STATUSES:
            return "❌"
        if status in WARN_STATUSES:
            return "⚠️"
        return "✅"
    if event_level(payload) >= logging.WARNING and kind not in {"summary", "error"}:
        return "⚠️"
    if kind == "error":
        return "❌"
    return _PRETTY_MARK.get(kind, "·")


class DevLogger:
    """Format and print event-bus records. Tests pass a stream and force=True."""

    def __init__(
        self,
        stream: Optional[TextIO] = None,
        *,
        style: Optional[str] = None,
        level: Optional[int] = None,
        force: bool = False,
        use_rich: Optional[bool] = None,
    ) -> None:
        self.stream = stream or sys.stderr
        self.style = (style or log_style()).lower()
        if self.style not in STYLES:
            self.style = "pretty"
        self.level = log_level() if level is None else int(level)
        self.force = force
        self.use_rich = (self.style == "pretty") if use_rich is None else bool(use_rich)
        self.records: list[dict[str, Any]] = []
        self._starts: dict[str, float] = {}
        self._agent_starts: dict[str, float] = {}
        self._summary_printed = False
        self._console = None
        if self.use_rich and self.style == "pretty":
            try:
                from rich.console import Console

                self._console = Console(file=self.stream, highlight=False, soft_wrap=True)
            except Exception:
                self._console = None
                self.use_rich = False

    def handle(self, event: events.Event) -> None:
        payload = _safe_event_dict(event)
        self._note_timing(payload)
        self.records.append(payload)
        if not self.force and not _print_enabled():
            if payload.get("kind") == "summary":
                self.print_summary()
            return
        if event_level(payload) < self.level:
            return
        line = self.format_line(payload)
        self._write(line)
        if payload.get("kind") == "summary":
            self.print_summary()

    def _timing_key(self, payload: dict[str, Any]) -> str:
        step = str(payload.get("step_id") or "")
        action = str(payload.get("action") or "")
        agent = str(payload.get("agent") or "")
        if step or action:
            return f"step:{step}:{action}"
        return f"agent:{agent}"

    def _note_timing(self, payload: dict[str, Any]) -> None:
        kind = payload.get("kind")
        now = float(payload.get("ts") or time.time())
        data = payload.setdefault("data", {})
        if kind in {"step_start", "phase"} or (
            kind == "info" and str(data.get("tool_phase") or "") == "start"
        ):
            self._starts[self._timing_key(payload)] = now
            if kind == "phase" and str(data.get("handoff") or "") == "start":
                self._agent_starts[str(payload.get("agent") or "")] = now
        if kind in {"step_end"} or (
            kind == "info" and str(data.get("tool_phase") or "") == "end"
        ):
            started = self._starts.get(self._timing_key(payload))
            if started is not None and "duration_s" not in data:
                data["duration_s"] = max(0.0, now - started)
        if kind == "phase" and str(data.get("handoff") or "") == "end":
            agent = str(payload.get("agent") or "")
            started = self._agent_starts.get(agent)
            if started is not None and "duration_s" not in data:
                data["duration_s"] = max(0.0, now - started)

    def format_line(self, payload: dict[str, Any]) -> str:
        payload = scrub(payload)
        if self.style == "json":
            return json.dumps(payload, default=str, ensure_ascii=False)
        clock = _clock(payload.get("ts") or time.time())
        agent = str(payload.get("agent") or "orchestrator")
        message = self._message(payload)
        mark = _status_mark(self.style, payload)
        duration = payload.get("data", {}).get("duration_s")
        if duration is not None and _duration_text(duration) not in message:
            message = f"{message} {_duration_text(float(duration))}".strip()
        if self.style == "plain":
            return f"{clock} {agent:<12} | {mark} {message}".rstrip()
        emoji = agent_emoji(agent)
        return f"{clock} {emoji} {agent:<12} │ {mark} {message}".rstrip()

    def _message(self, payload: dict[str, Any]) -> str:
        message = str(payload.get("message") or "").strip()
        kind = payload.get("kind")
        action = str(payload.get("action") or "")
        step_id = str(payload.get("step_id") or "")
        status = str(payload.get("status") or "")
        data = payload.get("data") or {}
        resource = str(data.get("resource") or "")
        if message:
            return message
        if kind == "step_start":
            bits = [step_id, action, resource]
            return " ".join(b for b in bits if b) or "step start"
        if kind == "step_end":
            bits = [status, resource or action]
            return " ".join(b for b in bits if b) or "step end"
        if kind == "question":
            questions = data.get("questions") or []
            n = len(questions) if isinstance(questions, list) else 0
            return f"asking ({n} questions)" if n else "asking a question"
        return kind or "info"

    def _write(self, line: str) -> None:
        # Payloads are scrubbed before formatting. Scrubbing a JSON line again
        # would let assignment patterns eat closing quotes.
        text = line if isinstance(line, str) else str(line)
        with _lock:
            if self._console is not None and self.style == "pretty":
                self._console.print(text)
            else:
                self.stream.write(text + "\n")
                self.stream.flush()

    def summary_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for payload in self.records:
            data = payload.get("data") or {}
            duration = data.get("duration_s")
            rows.append(
                {
                    "time": _clock(payload.get("ts") or 0),
                    "agent": payload.get("agent") or "",
                    "kind": payload.get("kind") or "",
                    "step": payload.get("step_id") or "",
                    "action": payload.get("action") or "",
                    "status": payload.get("status") or "",
                    "duration_s": "" if duration is None else f"{float(duration):.1f}",
                    "message": payload.get("message") or "",
                }
            )
        return rows

    def print_summary(self) -> None:
        if self._summary_printed:
            return
        if not self.records:
            return
        if not self.force and not _print_enabled():
            self._summary_printed = True
            return
        if self.level > logging.INFO:
            self._summary_printed = True
            return
        self._summary_printed = True
        rows = self.summary_rows()
        title = "run summary" if self.style != "plain" else "run summary"
        if self.style == "json":
            self._write(json.dumps({"kind": "summary_table", "rows": scrub(rows)}, default=str))
            return
        if self._console is not None and self.style == "pretty":
            try:
                from rich.table import Table

                table = Table(title=title, show_header=True, header_style="bold")
                for col in ("time", "agent", "kind", "step", "action", "status", "duration_s", "message"):
                    table.add_column(col)
                for row in rows:
                    table.add_row(*[str(scrub(row[col])) for col in ("time", "agent", "kind", "step", "action", "status", "duration_s", "message")])
                with _lock:
                    self._console.print(table)
                return
            except Exception:
                pass
        header = f"{'time':<8}  {'agent':<12}  {'kind':<10}  {'step':<6}  {'status':<12}  {'s':>5}  message"
        self._write(header)
        self._write("-" * len(header))
        for row in rows:
            self._write(
                f"{row['time']:<8}  {row['agent']:<12}  {row['kind']:<10}  {row['step']:<6}  "
                f"{row['status']:<12}  {str(row['duration_s']):>5}  {row['message']}"
            )

    def reset(self) -> None:
        self.records.clear()
        self._starts.clear()
        self._agent_starts.clear()
        self._summary_printed = False


def get_logger() -> DevLogger:
    global _logger
    if _logger is None:
        _logger = DevLogger()
    return _logger


def install(
    *,
    stream: Optional[TextIO] = None,
    style: Optional[str] = None,
    level: Optional[int] = None,
    force: bool = False,
) -> DevLogger:
    """Subscribe the terminal logger to the event bus. Idempotent."""
    global _logger, _unsubscribe
    with _lock:
        if stream is not None or style is not None or level is not None or force or _logger is None:
            _logger = DevLogger(stream=stream, style=style, level=level, force=force)
        if _unsubscribe is None:
            _unsubscribe = events.subscribe(_dispatch)
        return _logger


def uninstall() -> None:
    """Drop the subscription. Tests use this to isolate cases."""
    global _logger, _unsubscribe
    with _lock:
        if _unsubscribe is not None:
            try:
                _unsubscribe()
            except Exception:
                pass
            _unsubscribe = None
        if _logger is not None:
            _logger.reset()
        _agent_starts.clear()
        _tool_starts.clear()
        _attached_ids.clear()


def _emit(kind: str, agent: str, message: str, **kw: Any) -> None:
    try:
        events.emit(kind, canonical_agent(agent), str(scrub(message)), **scrub(kw))
    except Exception:
        logger.debug("devlog emit failed", exc_info=True)


def _agent_name(ctx: Any) -> str:
    return str(getattr(ctx, "agent_name", None) or getattr(getattr(ctx, "agent", None), "name", "") or "orchestrator")


def before_agent(*, callback_context: Any) -> None:
    """ADK 1.2.1 before_agent_callback. Parameter must be named callback_context."""
    try:
        name = _agent_name(callback_context)
        _agent_starts[canonical_agent(name)] = time.time()
        _emit(
            "phase",
            name,
            f"start {canonical_agent(name)}",
            data={"handoff": "start", "adk_agent": name},
        )
    except Exception:
        logger.debug("before_agent log failed", exc_info=True)
    return None


def after_agent(*, callback_context: Any) -> None:
    """ADK 1.2.1 after_agent_callback. Parameter must be named callback_context."""
    try:
        name = _agent_name(callback_context)
        started = _agent_starts.get(canonical_agent(name))
        duration = None if started is None else max(0.0, time.time() - started)
        data: dict[str, Any] = {"handoff": "end", "adk_agent": name}
        if duration is not None:
            data["duration_s"] = duration
        _emit("phase", name, f"end {canonical_agent(name)}", data=data)
        if canonical_agent(name) == "orchestrator":
            _emit("summary", name, "run finished", data={"handoff": "summary"})
            get_logger().print_summary()
    except Exception:
        logger.debug("after_agent log failed", exc_info=True)
    return None


def _tool_name(tool: Any) -> str:
    return str(getattr(tool, "name", None) or getattr(tool, "__name__", None) or "tool")


def _tool_key(agent: str, tool: str) -> str:
    return f"{canonical_agent(agent)}:{tool}"


def before_tool(*, tool: Any, args: dict[str, Any], tool_context: Any) -> None:
    """ADK 1.2.1 before_tool_callback. Must use keywords tool, args, tool_context."""
    try:
        agent = _agent_name(tool_context)
        name = _tool_name(tool)
        _tool_starts[_tool_key(agent, name)] = time.time()
        safe_args = scrub(args or {})
        arg_keys = sorted(safe_args) if isinstance(safe_args, dict) else []
        _emit(
            "info",
            agent,
            f"tool {name}",
            action=name,
            data={"tool_phase": "start", "arg_keys": arg_keys, "level": "DEBUG"},
        )
        if canonical_agent(agent) == "worker":
            _emit_worker_starts(tool_context, name)
    except Exception:
        logger.debug("before_tool log failed", exc_info=True)
    return None


def after_tool(*, tool: Any, args: dict[str, Any], tool_context: Any, tool_response: Any) -> None:
    """ADK 1.2.1 after_tool_callback. Returning None keeps the real tool result."""
    try:
        agent = _agent_name(tool_context)
        name = _tool_name(tool)
        started = _tool_starts.get(_tool_key(agent, name))
        duration = None if started is None else max(0.0, time.time() - started)
        safe_response = scrub(tool_response)
        data: dict[str, Any] = {"tool_phase": "end", "level": "DEBUG"}
        if duration is not None:
            data["duration_s"] = duration
        _emit("info", agent, f"tool {name} done", action=name, data=data)
        _emit_tool_details(agent, name, safe_response, duration)
    except Exception:
        logger.debug("after_tool log failed", exc_info=True)
    return None


def _state_get(tool_context: Any, key: str) -> Any:
    state = getattr(tool_context, "state", None)
    getter = getattr(state, "get", None)
    if callable(getter):
        try:
            return getter(key)
        except Exception:
            return None
    return None


def _emit_worker_starts(tool_context: Any, tool_name: str) -> None:
    plan = _state_get(tool_context, "planned_plan")
    steps = []
    if isinstance(plan, dict):
        steps = list(plan.get("steps") or [])
    emitted = False
    for step in steps:
        if not isinstance(step, dict):
            continue
        action = str(step.get("action") or "")
        step_id = str(step.get("id") or "")
        params = scrub(step.get("params") or {})
        resource = ""
        if isinstance(params, dict):
            for key in ("bucket", "topic", "name", "instance", "secret", "dataset", "database"):
                if params.get(key):
                    resource = str(params.get(key))
                    break
        message = " ".join(part for part in (step_id, action, resource) if part) or tool_name
        _emit("step_start", "worker", message, step_id=step_id, action=action, data={"resource": resource})
        emitted = True
    if not emitted:
        _emit("step_start", "worker", tool_name, action=tool_name, data={"tool_phase": "start"})


def _emit_tool_details(agent: str, tool_name: str, response: Any, duration: Optional[float]) -> None:
    if not isinstance(response, dict):
        return
    questions = response.get("questions") or []
    if response.get("needs_clarification") and isinstance(questions, list) and questions:
        preview = "; ".join(str(q) for q in questions[:3])
        _emit(
            "question",
            "planner",
            f"asking for details ({len(questions)} questions)",
            data={"questions": [str(scrub(q)) for q in questions], "preview": preview},
        )
        return
    plan = response.get("plan") if isinstance(response.get("plan"), dict) else None
    steps = response.get("steps")
    if plan is None and isinstance(steps, list):
        plan = {"steps": steps}
    if isinstance(plan, dict) and plan.get("steps"):
        n = len(plan.get("steps") or [])
        _emit("plan", "planner", f"plan ready ({n} steps)", data={"steps": n})
    status = str(response.get("status") or response.get("guard_status") or "")
    if status:
        reasons = response.get("reasons") or []
        reason_text = "; ".join(str(r) for r in reasons[:3]) if isinstance(reasons, list) else str(reasons)
        kind = "error" if status.upper() == "BLOCK" else "info"
        mark = "quota" if "quota" in reason_text.lower() else "guard"
        message = f"{status} {mark}"
        if reason_text:
            message = f"{message}: {reason_text}"
        _emit(kind, "guard" if canonical_agent(agent) == "guard" else agent, message, status=status.lower(), data={"tool": tool_name})
    results = response.get("results")
    if isinstance(results, list):
        for item in results:
            if not isinstance(item, dict):
                continue
            step_status = str(item.get("status") or "")
            resource = str(item.get("resource") or "")
            action = str(item.get("action") or "")
            message = f"{step_status} {resource}".strip()
            data = {"resource": resource}
            if duration is not None:
                data["duration_s"] = duration
            _emit(
                "step_end",
                "gcloud",
                message,
                action=action,
                status=step_status,
                data=data,
            )
        counts = response.get("counts")
        if isinstance(counts, dict):
            _emit(
                "summary",
                "worker",
                "worker finished",
                status="ok" if response.get("success") else "failed",
                data={"counts": counts, "success": bool(response.get("success"))},
            )


def _chain(existing: Any, callback: Callable[..., Any]) -> Any:
    if not existing:
        return callback
    if isinstance(existing, list):
        if callback in existing:
            return existing
        return [*existing, callback]
    if existing is callback:
        return existing
    return [existing, callback]


def attach(agent: Any) -> Any:
    """Install bus logging and ADK callbacks on one agent. Safe to call twice."""
    install()
    if agent is None:
        return None
    ident = id(agent)
    if ident in _attached_ids:
        return agent
    try:
        agent.before_agent_callback = _chain(getattr(agent, "before_agent_callback", None), before_agent)
        agent.after_agent_callback = _chain(getattr(agent, "after_agent_callback", None), after_agent)
        if hasattr(agent, "before_tool_callback"):
            agent.before_tool_callback = _chain(getattr(agent, "before_tool_callback", None), before_tool)
        if hasattr(agent, "after_tool_callback"):
            agent.after_tool_callback = _chain(getattr(agent, "after_tool_callback", None), after_tool)
        _attached_ids.add(ident)
    except Exception:
        logger.debug("devlog attach failed", exc_info=True)
    return agent
