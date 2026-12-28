"""Orchestrator stage decisions. No cloud calls."""

from cloud_orchestrator.agents.orchestrator.flow import should_run_worker, stages_after_planner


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


def test_create_runs_worker_unless_guard_blocks():
    state = {
        "needs_clarification": False,
        "planned_tool_calls": [{"id": "s1", "action": "pubsub.create_topic"}],
        "create_resources": True,
        "guard_status": "PASS",
    }
    assert should_run_worker(state) is True
    state["guard_status"] = "BLOCK"
    assert should_run_worker(state) is False
