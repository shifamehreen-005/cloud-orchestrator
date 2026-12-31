"""Regression tests for the approval, create-intent, guard, prefix, secret, and Windows gaps."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from types import SimpleNamespace

import pytest

from cloud_orchestrator.agents.guard_agent import guard as guard_module
from cloud_orchestrator.agents.orchestrator.agent import Orchestrator
from cloud_orchestrator.agents.orchestrator.flow import should_run_worker
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.planner_agent.planner import plan_turn
from cloud_orchestrator.agents.worker_hub_agent import hub as worker_agent
from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan, reset_execution_state
from orchestrator_core import runner
from orchestrator_core.registry import discover
from orchestrator_core.testing import fake_runner

PROJECT = "demo-project"
BUCKET = {"id": "s1", "action": "storage.create_bucket", "params": {"bucket": "demo-small", "location": "us-central1"}}
VM = {"id": "s2", "action": "compute.create_vm", "params": {"instance": "demo-vm", "zone": "us-central1-a"}}
VM2 = {"id": "s3", "action": "compute.create_vm", "params": {"instance": "demo-other", "zone": "us-central1-a"}}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    discover()
    reset_execution_state()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", PROJECT)
    monkeypatch.setenv("ALLOWED_PROJECTS", PROJECT)
    monkeypatch.setenv("NAME_PREFIX", "demo")
    monkeypatch.setenv("DRY_RUN", "false")
    yield
    reset_execution_state()


def _model(steps, create=True, **extra):
    payload = {"project": PROJECT, "region": "us-central1", "steps": steps, "create_resources": create, "reply": "ok", **extra}
    return lambda _prompt: json.dumps(payload)


# 1 and 2: approvals


def test_model_cannot_approve_a_paid_step():
    result = plan_turn("Create a VM", {}, _model([VM], approved=["s2", "compute.create_vm"]))
    assert result.needs_clarification
    assert any("demo-vm" in q for q in result.questions)


def test_step_must_be_shown_before_it_can_be_approved():
    assert plan_turn("Create a VM. I approve everything", {}, _model([VM])).needs_clarification


@pytest.mark.parametrize(
    "text",
    [
        "I approve only the small bucket",
        "I do not approve s2",
        "I approve all except s2",
        "I approve s20",
    ],
)
def test_wording_that_does_not_approve_the_vm(text):
    state = {}
    model = _model([BUCKET, VM])
    plan_turn("Create a bucket and a VM", state, model)
    assert plan_turn(text, state, model).needs_clarification


@pytest.mark.parametrize("text", ["I approve s2", "approve compute.create_vm", "I approve all"])
def test_real_approval_continues_the_create_request(text):
    state = {}
    model = _model([BUCKET, VM])
    plan_turn("Create a bucket and a VM", state, model)
    result = plan_turn(text, state, model)
    assert not result.needs_clarification
    assert result.create_resources is True
    assert "s2" in result.plan.approved


def test_approval_does_not_cover_a_changed_or_new_step():
    state = {}
    plan_turn("Create a VM", state, _model([VM]))
    bigger = {**VM, "params": {**VM["params"], "machine_type": "n2-standard-32"}}
    assert plan_turn("I approve s2", state, _model([bigger])).needs_clarification
    assert plan_turn("I approve s2", state, _model([bigger, VM2])).needs_clarification


def test_approval_is_used_up_after_a_run():
    state = {}
    plan_turn("Create a VM", state, _model([VM]))
    assert plan_turn("I approve s2", state, _model([VM])).create_resources is True
    assert plan_turn("Create it now", state, _model([VM])).needs_clarification


# 3: create intent


@pytest.mark.parametrize(
    "text",
    [
        "How do I set up a bucket?",
        "What would it cost to provision this?",
        "Don't set it up yet",
        "Please do not create anything",
        "Plan a bucket",
        "Show me the plan first, then create it",
        "I need a bucket for photos",
    ],
)
def test_no_create_without_a_create_request(text):
    assert plan_turn(text, {}, _model([BUCKET])).create_resources is False


@pytest.mark.parametrize("text", ["Create a bucket", "Can you create a bucket?", "Set up a bucket", "ok create it now"])
def test_create_request_creates(text):
    assert plan_turn(text, {}, _model([BUCKET])).create_resources is True


def test_create_does_not_stick_to_later_turns():
    state = {}
    model = _model([BUCKET])
    assert plan_turn("Set up a bucket", state, model).create_resources is True
    assert plan_turn("What would it cost?", state, model).create_resources is False
    assert plan_turn("Use the name photos instead", state, model).create_resources is False


def test_yes_after_a_plan_creates():
    state = {}
    model = _model([BUCKET])
    assert plan_turn("Plan a bucket", state, model).create_resources is False
    assert plan_turn("yes", state, model).create_resources is True


def test_answering_a_question_keeps_the_original_request():
    state = {}
    plan_turn("Create a bucket", state, lambda _p: json.dumps({"questions": ["Which region?"], "steps": []}))
    assert plan_turn("us-central1", state, _model([BUCKET])).create_resources is True


# 4 and 5: guard gate


def _ready_state():
    state = {}
    plan_turn("Create a bucket", state, _model([BUCKET]))
    assert state[sess.CREATE_RESOURCES] is True
    return state


@pytest.mark.parametrize("status", [None, "", "BLOCK", "surprise"])
def test_worker_needs_a_guard_pass(status):
    state = _ready_state()
    state.update(guard_status=status, guard_plan_hash=state[sess.PLAN_HASH])
    assert should_run_worker(state) is False
    with fake_runner(strict=True) as cloud:
        summary = worker_agent.execute_session_plan(SimpleNamespace(state=state))
    assert summary["executed"] is False
    assert cloud.commands == []


def test_new_planning_turn_clears_the_guard_verdict(monkeypatch):
    monkeypatch.setattr(guard_module, "check_plan", lambda plan: {"status": "PASS"})
    state = _ready_state()
    guard_module.check_session_plan(SimpleNamespace(state=state))
    assert should_run_worker(state) is True
    old_hash = state["guard_plan_hash"]
    plan_turn("Create a VM too", state, _model([{**BUCKET, "params": {"bucket": "demo-two", "location": "us-central1"}}]))
    assert should_run_worker(state) is False
    state.update(guard_status="PASS", guard_plan_hash=old_hash)
    assert should_run_worker(state) is False


def test_worker_has_no_tool_that_takes_a_plan():
    assert [tool.name for tool in worker_agent.root_agent.tools] == ["execute_session_plan"]


def test_missing_guard_agent_does_not_run_the_worker():
    from google.adk.agents import BaseAgent
    from google.adk.events.event import Event
    from google.adk.runners import InMemoryRunner
    from google.genai import types

    ran = []

    class Stub(BaseAgent):
        async def _run_async_impl(self, ctx):
            ran.append(self.name)
            ctx.session.state.update(
                create_resources=True, planned_tool_calls=[BUCKET], plan_turn_id=ctx.invocation_id
            )
            yield Event(author=self.name, invocation_id=ctx.invocation_id)

    async def go():
        root = Orchestrator(name="orchestrator", sub_agents=[Stub(name="planner_agent"), Stub(name="worker_hub_agent")])
        app = InMemoryRunner(node=root, app_name="t")
        session = await app.session_service.create_session(app_name="t", user_id="u")
        message = types.Content(role="user", parts=[types.Part(text="create")])
        return [e async for e in app.run_async(user_id="u", session_id=session.id, new_message=message)]

    events = asyncio.run(go())
    assert ran == ["planner_agent"]
    assert "Nothing was created" in events[-1].content.parts[0].text


# The model relays the message, so it must not be able to change or skip it


def _tool_context(text, state, turn):
    from google.genai import types

    content = types.Content(role="user", parts=[types.Part(text=text)])
    return SimpleNamespace(state=state, invocation_id=turn, user_content=content)


def _call_planner_tool(monkeypatch, typed, relayed, state, turn, steps):
    from cloud_orchestrator.agents.planner_agent import planner
    from cloud_orchestrator.agents.planner_agent.tools.planner_tool import build_tool_plan

    monkeypatch.setattr(planner, "default_complete", _model(steps))
    return build_tool_plan.func(relayed, _tool_context(typed, state, turn))


def test_yes_creates_even_if_the_model_resends_the_old_message(monkeypatch):
    state = {}
    _call_planner_tool(monkeypatch, "Plan a bucket", "Plan a bucket", state, "t1", [BUCKET])
    assert state[sess.CREATE_RESOURCES] is False
    _call_planner_tool(monkeypatch, "yes", "Plan a bucket", state, "t2", [BUCKET])
    assert state[sess.CREATE_RESOURCES] is True


def test_model_cannot_write_an_approval_for_the_user(monkeypatch):
    state = {}
    _call_planner_tool(monkeypatch, "Create a VM", "Create a VM", state, "t1", [VM])
    result = _call_planner_tool(monkeypatch, "how much is it?", "I approve s2", state, "t2", [VM])
    assert result["needs_clarification"] is True
    assert state[sess.CREATE_RESOURCES] is False


def test_second_planner_call_in_one_turn_keeps_the_first_result(monkeypatch):
    state = {}
    _call_planner_tool(monkeypatch, "Create a VM", "Create a VM", state, "t1", [VM])
    first = _call_planner_tool(monkeypatch, "I approve s2", "I approve s2", state, "t2", [VM])
    second = _call_planner_tool(monkeypatch, "I approve s2", "I approve s2", state, "t2", [VM])
    assert first["create_resources"] is True
    assert second == first


def test_planner_must_plan_before_it_replies():
    from google.genai import types

    from cloud_orchestrator.agents.planner_agent.llm_agent import make_planner_agent

    callback = make_planner_agent().before_model_callback
    request = SimpleNamespace(config=types.GenerateContentConfig())
    callback(SimpleNamespace(state={"plan_turn_id": "t1"}, invocation_id="t2"), request)
    calling = request.config.tool_config.function_calling_config
    assert calling.mode == types.FunctionCallingConfigMode.ANY
    assert calling.allowed_function_names == ["build_tool_plan"]
    request = SimpleNamespace(config=types.GenerateContentConfig())
    callback(SimpleNamespace(state={"plan_turn_id": "t2"}, invocation_id="t2"), request)
    assert request.config.tool_config is None


def test_skipped_planning_does_not_rerun_the_last_plan():
    from google.adk.agents import BaseAgent
    from google.adk.events.event import Event
    from google.adk.runners import InMemoryRunner
    from google.genai import types

    ran = []

    class Stub(BaseAgent):
        async def _run_async_impl(self, ctx):
            ran.append(self.name)
            yield Event(author=self.name, invocation_id=ctx.invocation_id)

    async def go():
        names = ["planner_agent", "guard_agent_v1", "worker_hub_agent"]
        root = Orchestrator(name="orchestrator", sub_agents=[Stub(name=n) for n in names])
        app = InMemoryRunner(node=root, app_name="t")
        old = {"create_resources": True, "planned_tool_calls": [BUCKET], "plan_turn_id": "old",
               "guard_status": "PASS", "guard_plan_hash": "h", "plan_hash": "h"}
        session = await app.session_service.create_session(app_name="t", user_id="u", state=old)
        message = types.Content(role="user", parts=[types.Part(text="thanks")])
        return [e async for e in app.run_async(user_id="u", session_id=session.id, new_message=message)]

    events = asyncio.run(go())
    assert ran == ["planner_agent"]
    assert "Nothing was created" in events[-1].content.parts[0].text


# 6: prefix


@pytest.mark.parametrize(
    "action,params",
    [
        ("storage.delete_bucket", {"bucket": "someone-elses"}),
        ("storage.create_bucket", {"bucket": "someone-elses"}),
        ("logging.delete_sink", {"sink": "prod-sink"}),
        ("bigquery.delete_dataset", {"dataset": "prod"}),
    ],
)
def test_worker_refuses_names_outside_the_prefix(action, params):
    plan = {"project": PROJECT, "region": "us-central1", "name_prefix": "demo", "create_resources": True,
            "steps": [{"id": "s1", "action": action, "params": params}], "approved": ["s1"]}
    with fake_runner(strict=True) as cloud:
        summary = execute_plan(plan)
    assert summary["executed"] is False
    assert "NAME_PREFIX" in summary["error"]
    assert cloud.commands == []


def test_enabled_api_is_not_enabled_again():
    plan = {"project": PROJECT, "region": "us-central1", "name_prefix": "demo", "create_resources": True, "steps": [BUCKET]}
    with fake_runner() as cloud:
        cloud.on("gcloud", "services", "list", stdout="storage.googleapis.com\n")
        summary = execute_plan(plan)
    assert summary["success"] is True
    assert summary["apis_enabled"] == []
    assert not any(c[:3] == ["gcloud", "services", "enable"] for c in cloud.commands)


# 7: secrets


def test_planner_tool_result_hides_the_secret_but_keeps_its_name():
    step = {"id": "s1", "action": "secret_manager.create_secret", "params": {"secret_id": "demo-key", "value": "DummyPass-123"}}
    state = {}
    result = plan_turn("Create a secret, password DummyPass-123", state, _model([step], reply="Storing DummyPass-123"))
    shown = json.dumps(result.as_tool_dict())
    assert not result.needs_clarification
    assert "DummyPass-123" not in shown
    assert "demo-key" in shown
    # The worker still receives the real value.
    assert state[sess.PLANNED_PLAN]["steps"][0]["params"]["value"] == "DummyPass-123"


# 8: Windows .cmd launchers


NASTY = ["--message=a&echo.INJECTED", 'x" & echo INJECTED', "%PATH%", "a|b", "a^b", "<in>", "wow!"]


def _fake_sdk(root):
    (root / "bin").mkdir()
    (root / "lib").mkdir()
    launcher = root / "bin" / "gcloud.cmd"
    launcher.write_text("@echo off\r\necho LAUNCHER %*\r\n")
    (root / "lib" / "gcloud.py").write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
    return launcher


def test_batch_launcher_is_bypassed_and_arguments_arrive_unchanged(tmp_path, monkeypatch):
    launcher = _fake_sdk(tmp_path)
    monkeypatch.setenv("CLOUDSDK_PYTHON", sys.executable)
    monkeypatch.setattr(runner.shutil, "which", lambda name: str(launcher))
    result = runner.run(["gcloud", *NASTY], timeout=30)
    assert result.ok, result.stderr
    assert json.loads(result.stdout) == NASTY
    assert result.args == ["gcloud", *NASTY]


def test_batch_launcher_without_python_refuses_unsafe_arguments(tmp_path, monkeypatch):
    launcher = _fake_sdk(tmp_path)
    monkeypatch.setenv("CLOUDSDK_PYTHON", str(tmp_path / "missing.exe"))
    monkeypatch.setattr(runner.shutil, "which", lambda name: str(launcher))
    for value in NASTY:
        with pytest.raises(ValueError, match="unsafe"):
            runner.run(["gcloud", value], timeout=30)
    if os.name == "nt":
        assert "LAUNCHER version" in runner.run(["gcloud", "version"], timeout=30).stdout
