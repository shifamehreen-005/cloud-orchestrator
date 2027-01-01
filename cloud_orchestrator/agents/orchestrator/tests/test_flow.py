"""Orchestrator stage decisions. No cloud calls."""

from cloud_orchestrator.agents.orchestrator.flow import should_run_worker, stages_after_planner
from orchestrator_core.plan import Plan


def test_question_stops_before_guard():
    state = {"needs_clarification": True, "planned_tool_calls": [{"id": "s1"}]}
    assert stages_after_planner(state) == []
    assert should_run_worker(state) is False


def test_plan_only_runs_guard_not_worker():
    state = {
        "needs_clarification": False,
        "planned_tool_calls": [{"id": "s1", "action": "pubsub.create_topic"}],
        "create_resources": False,
        "guard_status": "PASS",
    }
    assert stages_after_planner(state) == ["guard"]
    assert should_run_worker(state) is False


def test_create_runs_worker_only_after_a_yes_and_unless_guard_blocks():
    plan = {"project": "demo-project", "steps": [{"id": "s1", "action": "pubsub.create_topic"}]}
    plan_hash = Plan.model_validate(plan).plan_hash()
    state = {
        "needs_clarification": False,
        "planned_plan": plan,
        "planned_tool_calls": plan["steps"],
        "create_resources": True,
        "plan_hash": plan_hash,
        "guard_status": "PASS",
        "guard_plan_hash": plan_hash,
    }
    assert should_run_worker(state) is False
    state["agreed_plan_hash"] = plan_hash
    assert should_run_worker(state) is True
    state["guard_status"] = "BLOCK"
    assert should_run_worker(state) is False
