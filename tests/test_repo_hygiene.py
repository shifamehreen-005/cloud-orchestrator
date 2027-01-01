"""Repo hygiene tests.

Replaces the old scripts that imported `open_dag_page` and
`check_quota_before_planning`, which no longer exist.
"""

from pathlib import Path

from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.results import ActionResult, Status, redact
from orchestrator_core.testing import fake_runner
from orchestrator_core import runner, validate
from orchestrator_core.registry import discover


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_orchestrator_core_imports_from_repo_root():
    import orchestrator_core
    import orchestrator_core.services

    assert orchestrator_core.__doc__
    assert orchestrator_core.services.__doc__
    actions = discover()
    assert "storage.create_bucket" in actions
    assert "pubsub.create_topic" in actions
    assert all(action.maturity.value != "stable" for action in actions.values())


def test_plan_hash_and_validate_and_redact():
    plan = Plan(
        project="demo-proj",
        steps=[PlanStep(id="s1", action="pubsub.create_topic", params={"topic": "events"})],
    )
    assert len(plan.plan_hash()) == 16
    assert validate.check("pubsub_id", "events") == "events"
    redacted = redact({"password": "DummyPass-123", "topic": "events"})
    assert redacted["password"] == "***"
    assert redacted["topic"] == "events"
    result = ActionResult("pubsub.create_topic", Status.CREATED, "events")
    assert result.ok


def test_fake_runner_records_commands_and_never_needs_real_gcloud():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "pubsub", "topics", "list", stdout="[]")
        result = runner.run_gcloud(
            ["pubsub", "topics", "list", "--project=demo-proj", "--quiet", "--format=json"]
        )
    assert result.ok
    assert result.stdout == "[]"
    assert fr.commands == [
        ["gcloud", "pubsub", "topics", "list", "--project=demo-proj", "--quiet", "--format=json"]
    ]


def test_agents_md_holds_the_rules_and_cursor_rule_points_to_it():
    agents = (REPO_ROOT / "AGENTS.md").read_text()
    rule = (REPO_ROOT / ".cursor" / "rules" / "follow-plan.mdc").read_text()
    for needle in ("fake_runner", "shell=True", "--project", "--quiet", "--help", "offline_tested", ".env"):
        assert needle in agents, needle
    assert "Follow AGENTS.md." in rule
    assert "pip install -e ." in agents


def test_gitignore_covers_secrets_and_eval_results():
    gitignore = (REPO_ROOT / ".gitignore").read_text()
    for needle in (".env", "creds/", "evals/results/", "*-key.json", "*credentials*.json"):
        assert needle in gitignore
    # Blanket *.json would hide tracked JSON files.
    assert "\n*.json\n" not in f"\n{gitignore}\n"


def test_pyproject_packages_orchestrator_core():
    text = (REPO_ROOT / "pyproject.toml").read_text()
    assert 'include = ["orchestrator_core", "orchestrator_core.*"]' in text
    assert 'pythonpath = ["."]' in text
    assert 'requires-python = ">=3.11"' in text


def test_ci_uses_python_311_and_pytest():
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert 'python-version: "3.11"' in workflow
    assert "pip install -r requirements.txt" in workflow
    assert "pip install -e ." in workflow
    assert "python -m pytest -q" in workflow
    assert "run: node --test web/tests/" in workflow


def test_removed_legacy_scripts_are_gone():
    assert not (REPO_ROOT / "cloud_orchestrator" / "test_planner_guard_integration.py").exists()
    assert not (REPO_ROOT / "cloud_orchestrator" / "test_visualization.py").exists()
    import ast

    tree = ast.parse((REPO_ROOT / "tests" / "test_repo_hygiene.py").read_text())
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    assert "cloud_orchestrator.agents.planner_agent.tools.planner_tool" not in imported
