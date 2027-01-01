"""Offline tests for developer terminal logs. Fake events only; no cloud or Gemini."""

from __future__ import annotations

import inspect
import io
import json
import logging
from types import SimpleNamespace

import pytest

from orchestrator_core import devlog, events
from orchestrator_core.testing import fake_runner
from orchestrator_core.results import REDACTED

PASSWORD = "DummyPass-123"


@pytest.fixture(autouse=True)
def _isolate_devlog():
    devlog.uninstall()
    yield
    devlog.uninstall()


def _logger(style="pretty", level=logging.INFO) -> tuple[devlog.DevLogger, io.StringIO]:
    stream = io.StringIO()
    logger = devlog.DevLogger(stream=stream, style=style, level=level, force=True, use_rich=False)
    return logger, stream


def _event(**kw) -> events.Event:
    payload = {
        "kind": "info",
        "agent": "planner",
        "message": "hello",
        "ts": 1_735_286_531.0,  # local clock depends on TZ; tests match formatted output loosely
    }
    payload.update(kw)
    return events.Event(**payload)


def test_pretty_line_matches_developer_shape():
    logger, stream = _logger("pretty")
    logger.handle(
        _event(
            kind="question",
            agent="planner_agent",
            message="asking for region and password (2 questions)",
        )
    )
    line = stream.getvalue().strip().splitlines()[0]
    assert "🧠" in line
    assert "planner" in line
    assert "│" in line
    assert "asking for region and password (2 questions)" in line
    assert line[:8].count(":") == 2


def test_example_worker_and_gcloud_and_guard_lines():
    logger, stream = _logger("pretty")
    start_ts = 1_700_000_000.0
    logger.handle(
        _event(
            kind="step_start",
            agent="worker",
            message="s3 storage.create_bucket demo-photos",
            step_id="s3",
            action="storage.create_bucket",
            ts=start_ts,
        )
    )
    logger.handle(
        _event(
            kind="step_end",
            agent="gcloud",
            message="created demo-photos",
            step_id="s3",
            action="storage.create_bucket",
            status="created",
            ts=start_ts + 1.8,
        )
    )
    logger.handle(
        _event(
            kind="info",
            agent="guard",
            message="quota check unknown for pubsub",
            status="unknown",
            ts=start_ts + 2.0,
        )
    )
    text = stream.getvalue()
    assert "🔧" in text and "worker" in text and "▶" in text
    assert "storage.create_bucket demo-photos" in text
    assert "☁️" in text and "gcloud" in text and "✅" in text
    assert "created demo-photos" in text
    assert "(1.8 s)" in text
    assert "🛡️" in text and "guard" in text
    assert "quota check unknown for pubsub" in text
    assert "⚠️" in text


def test_plain_style_has_no_emojis():
    logger, stream = _logger("plain")
    logger.handle(_event(kind="question", agent="planner", message="asking for region"))
    text = stream.getvalue()
    assert "planner" in text
    assert "|" in text
    for emoji in events.AGENTS.values():
        assert emoji not in text
    assert "🧠" not in text
    assert "▶" not in text
    assert "│" not in text


def test_json_style_is_one_object_per_line_and_redacted():
    logger, stream = _logger("json")
    logger.handle(
        _event(
            kind="info",
            agent="planner",
            message=f"password={PASSWORD}",
            data={"password": PASSWORD, "region": "us-central1"},
        )
    )
    line = stream.getvalue().strip().splitlines()[0]
    payload = json.loads(line)
    blob = json.dumps(payload)
    assert PASSWORD not in blob
    assert payload["data"]["password"] == REDACTED
    assert payload["data"]["region"] == "us-central1"
    assert REDACTED in payload["message"]


def test_log_level_hides_info_when_warning(monkeypatch):
    logger, stream = _logger("plain", level=logging.WARNING)
    logger.handle(_event(kind="info", agent="planner", message="quiet line"))
    logger.handle(_event(kind="error", agent="worker", message="step failed", status="failed"))
    text = stream.getvalue()
    assert "quiet line" not in text
    assert "step failed" in text


def test_secrets_never_printed_from_bus_or_raw_event():
    logger, stream = _logger("pretty")
    events.subscribe(logger.handle)
    events.emit(
        "info",
        "planner",
        f"user said password={PASSWORD} token=abc.def for demo-photos",
        data={"password": PASSWORD, "nested": {"secret_value": PASSWORD}, "bucket": "demo-photos"},

    )
    # Direct handle covers a raw Event that skipped emit's key redaction.
    logger.handle(
        events.Event(
            kind="info",
            agent="worker",
            message=f"creating with password {PASSWORD}",
            data={"password": PASSWORD, "api_key": "live-key-999"},
        )
    )
    text = stream.getvalue()
    assert PASSWORD not in text
    assert "live-key-999" not in text
    assert "abc.def" not in text
    assert REDACTED in text
    assert "demo-photos" in text


def test_subscribe_prints_fake_events():
    logger, stream = _logger("plain")
    unsub = events.subscribe(logger.handle)
    try:
        events.emit("phase", "orchestrator", "start orchestrator")
        events.emit("question", "planner", "asking for region and password (2 questions)")
    finally:
        unsub()
    text = stream.getvalue()
    assert "orchestrator" in text
    assert "asking for region and password (2 questions)" in text


def test_summary_table_after_summary_event():
    logger, stream = _logger("plain")
    logger.handle(_event(kind="step_end", agent="gcloud", message="created demo-photos", status="created", step_id="s1"))
    logger.handle(_event(kind="summary", agent="orchestrator", message="run finished"))
    text = stream.getvalue()
    assert "run summary" in text or "time" in text
    assert "created demo-photos" in text
    assert "gcloud" in text


def test_callbacks_return_none_and_emit_handoff_and_tool_events():
    seen: list[events.Event] = []
    unsub = events.subscribe(seen.append)
    ctx = SimpleNamespace(agent_name="planner_agent")
    tool = SimpleNamespace(name="build_tool_plan")
    tool_ctx = SimpleNamespace(agent_name="planner_agent", state={})
    try:
        assert devlog.before_agent(callback_context=ctx) is None
        assert (
            devlog.before_tool(tool=tool, args={"prompt": f"password={PASSWORD}"}, tool_context=tool_ctx)
            is None
        )
        assert (
            devlog.after_tool(
                tool=tool,
                args={"prompt": f"password={PASSWORD}"},
                tool_context=tool_ctx,
                tool_response={
                    "needs_clarification": True,
                    "questions": ["Which region?", "Which password?"],
                    "password": PASSWORD,
                },
            )
            is None
        )
        assert devlog.after_agent(callback_context=ctx) is None
    finally:
        unsub()
    kinds = [ev.kind for ev in seen]
    assert "phase" in kinds
    assert "question" in kinds
    blob = json.dumps([ev.to_dict() for ev in seen], default=str)
    assert PASSWORD not in blob
    question = next(ev for ev in seen if ev.kind == "question")
    assert "2 questions" in question.message


def test_the_worker_says_each_piece_as_it_happens(monkeypatch):
    from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan

    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("NAME_PREFIX", raising=False)
    plan = {
        "project": "demo-project",
        "region": "us-central1",
        "create_resources": True,
        "steps": [
            {"id": "s3", "action": "storage.create_bucket", "params": {"bucket": "demo-photos"}},
            {"id": "s4", "action": "secret_manager.create_secret", "params": {"secret_id": "demo-login"}},
        ],
    }
    seen: list[events.Event] = []
    unsub = events.subscribe(seen.append)
    try:
        with fake_runner():
            execute_plan(plan, typed={"s4": {"value": PASSWORD}})
            execute_plan(plan, dry_run=True)
    finally:
        unsub()
    assert PASSWORD not in json.dumps([ev.to_dict() for ev in seen], default=str)
    assert seen[0].message == "Turning on the Google services you need"
    seen = [ev for ev in seen if ev.kind != "info"]
    said = [(ev.kind, ev.step_id) for ev in seen]
    assert said == [
        ("step_start", "s3"), ("step_end", "s3"), ("step_start", "s4"), ("step_end", "s4"),
        ("step_end", "s3"), ("step_end", "s4"),  # The practice run starts nothing.
    ]
    assert seen[0].message == "s3 storage.create_bucket demo-photos"
    assert seen[1].agent == "gcloud" and seen[1].message == f"{seen[1].status} demo-photos"


def test_a_new_agent_is_heard_even_where_an_old_one_was_in_memory():
    """Python gives the place of a chat that ended to a new one."""
    for _ in range(200):
        agent = SimpleNamespace(before_agent_callback=None, after_agent_callback=None)
        devlog.attach(agent)
        assert agent.before_agent_callback is devlog.before_agent and agent.after_agent_callback is devlog.after_agent
        devlog.attach(agent)
        assert agent.before_agent_callback is devlog.before_agent
        del agent


def test_attach_keeps_planner_before_model_callback():
    from cloud_orchestrator.agents.planner_agent.llm_agent import make_planner_agent, require_planning

    agent = make_planner_agent()
    assert agent.before_model_callback is require_planning
    assert agent.before_agent_callback is devlog.before_agent
    assert agent.after_agent_callback is devlog.after_agent
    assert agent.before_tool_callback is devlog.before_tool
    assert agent.after_tool_callback is devlog.after_tool


def test_adk_callback_names_and_keywords():
    from google.adk.agents.base_agent import BaseAgent
    from google.adk.agents.llm_agent import LlmAgent
    import google.adk

    version = getattr(google.adk, "__version__", "")
    assert version == "2.17.1"
    for name in ("before_agent_callback", "after_agent_callback"):
        assert name in BaseAgent.model_fields
    for name in (
        "before_agent_callback",
        "after_agent_callback",
        "before_tool_callback",
        "after_tool_callback",
        "before_model_callback",
        "after_model_callback",
    ):
        assert name in LlmAgent.model_fields

    agent_sig = inspect.signature(devlog.before_agent)
    assert "callback_context" in agent_sig.parameters
    assert agent_sig.parameters["callback_context"].kind is inspect.Parameter.KEYWORD_ONLY

    before_tool_sig = inspect.signature(devlog.before_tool)
    for name in ("tool", "args", "tool_context"):
        assert name in before_tool_sig.parameters
    after_tool_sig = inspect.signature(devlog.after_tool)
    for name in ("tool", "args", "tool_context", "tool_response"):
        assert name in after_tool_sig.parameters

    # ADK 2.17.1 still invokes agent callbacks with callback_context=.
    handle_src = inspect.getsource(BaseAgent._handle_before_agent_callback)
    agent_src = inspect.getsource(BaseAgent._handle_agent_callbacks)
    run_src = inspect.getsource(__import__("google.adk.agents.base_agent", fromlist=["_run_callbacks"])._run_callbacks)
    assert "callback_context=callback_context" in agent_src
    assert "BEFORE_AGENT" in handle_src
    assert "callback_context" in run_src


def test_log_style_and_level_from_env(monkeypatch):
    monkeypatch.setenv("LOG_STYLE", "plain")
    monkeypatch.setenv("LOG_LEVEL", "ERROR")
    assert devlog.log_style() == "plain"
    assert devlog.log_level() == logging.ERROR
    monkeypatch.setenv("LOG_STYLE", "nope")
    assert devlog.log_style() == "pretty"
