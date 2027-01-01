"""The image and the Render file: nothing private can get in, every page does, and no secret is written down."""

import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
RULES = [line.strip() for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines() if line.strip() and line[0] != "#"]
PRIVATE = [
    ".env", ".env.local", "cloud_orchestrator/.env", "web/.env", "creds/worker.json", "cloud_orchestrator/creds/worker.json",
    "orchestrator_core/my-key.json", "cloud_orchestrator/application_default_credentials.json",
    ".git/config", ".claude/settings.json", ".superpowers/PLAN.md", ".ledger/pieces.json", ".venv/bin/python",
    "cloud_orchestrator/.venv/bin/python", "tests/test_web_ui.py", "e2e/conftest.py", "web/tests/api.test.js",
    "cloud_orchestrator/agents/planner_agent/tests/test_planner.py", "cloud_orchestrator/agents/guard_agent/test_guard.py",
    "orchestrator_core/__pycache__/server.cpython-311.pyc", ".pytest_cache/x", "evals/results/run.json",
]


def _regex(rule: str) -> str:
    """Docker's own meaning: ** is any folders, * and ? stay inside one name."""
    out = re.escape(rule.strip("/")).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
    return f"{out}(?:/.*)?"


def is_kept_out(path: str) -> bool:
    """The last rule that fits a file, or a folder it is in, decides."""
    out = False
    for rule in RULES:
        if re.fullmatch(_regex(rule.lstrip("!")), path):
            out = not rule.startswith("!")
    return out


def copied() -> list[str]:
    """The files and folders of the repo that the Dockerfile puts in the image."""
    lines = re.findall(r"(?m)^(?:COPY|ADD)\s+(.+)$", DOCKERFILE)
    return [word.strip("./") for line in lines if "--from" not in line for word in line.split()[:-1] if not word.startswith("--")]


@pytest.mark.parametrize("path", PRIVATE)
def test_nothing_private_gets_in(path):
    assert is_kept_out(path)


def test_only_named_folders_are_copied():
    assert set(copied()) == {"requirements.txt", "orchestrator_core", "cloud_orchestrator", "web"}
    commands = re.sub(r"(?m)^#.*", "", DOCKERFILE)
    assert not re.search(r"creds|\.env\b|CREDENTIALS|API_KEY", commands)


def test_everything_that_runs_gets_in():
    tracked = subprocess.run(["git", "ls-files", *copied()], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    runs = [f for f in tracked if not re.search(r"(^|/)(tests|offline_tests)/|/test_\w+\.py$", f)]
    assert {f"web/{name}.html" for name in ("index", "build", "tech", "tests", "sources")} <= set(runs)
    assert [f for f in runs if is_kept_out(f)] == []


def test_it_runs_as_a_normal_user_online_and_as_one_program():
    assert re.search(r"(?m)^USER (?!root|0\b)\w+", DOCKERFILE)
    assert re.search(r"PUBLIC=1", DOCKERFILE)
    assert DOCKERFILE.index("\nUSER ") < DOCKERFILE.index("\nCMD ")
    assert "orchestrator_core.server" in DOCKERFILE and "--workers" not in DOCKERFILE and "adk web" not in DOCKERFILE
    assert "sha256sum -c" in DOCKERFILE  # The download is checked.


def test_render_yaml_is_free_and_has_no_secret():
    [site] = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))["services"]
    assert (site["type"], site["runtime"], site["plan"], site["healthCheckPath"]) == ("web", "docker", "free", "/health")
    assert site["envVars"] == [{"key": "PUBLIC", "value": "1"}, {"key": "PUBLIC_HOST", "sync": False}]


def test_the_open_deploy_script_is_gone():
    assert not (ROOT / "deploy-to-cloud-run.sh").exists()
    assert "deploy-to-cloud-run" not in (ROOT / "docs" / "run-it-yourself.md").read_text(encoding="utf-8")


def test_known_holes_are_kept_out_and_test_tools_stay_out_of_the_image():
    """Found with the "vulnerabilities" that https://pypi.org/pypi/<name>/<version>/json lists."""
    wanted = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"(?m)^urllib3>=2\.8\.0", wanted) and re.search(r"(?m)^cryptography>=50\.0\.0", wanted)
    [install] = [line for line in DOCKERFILE.splitlines() if "pip install" in line]
    pattern = re.search(r"grep -v '([^']+)' requirements.txt \| pip install", install)[1]
    left = [line for line in wanted.splitlines() if not re.search(pattern, line)]
    assert not any("pytest" in line for line in left) and len(left) >= len(wanted.splitlines()) - 3
