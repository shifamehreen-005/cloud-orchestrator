"""Tests must not depend on the developer's .env file or shell."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from cloud_orchestrator import load_env

REPO_ROOT = Path(__file__).resolve().parents[1]
ISOLATED = (
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "MODEL",
    "ALLOWED_PROJECTS",
    "NAME_PREFIX",
    "DRY_RUN",
)

# Runs inside a fresh pytest. Reports variable names only, never values.
PROBE = f"""
import os
from pathlib import Path

from cloud_orchestrator import load_env

ISOLATED = {ISOLATED!r}
AT_IMPORT = [name for name in ISOLATED if name in os.environ]
FAKE_LLM_AT_IMPORT = os.environ.get("FAKE_LLM")


def test_fake_llm_is_on_before_import():
    assert FAKE_LLM_AT_IMPORT == "1"


def test_monkeypatch_can_turn_fake_llm_off(monkeypatch):
    monkeypatch.setenv("FAKE_LLM", "0")
    assert os.environ["FAKE_LLM"] == "0"


def test_shell_values_are_gone_before_import():
    assert AT_IMPORT == []


def test_dotenv_is_not_loaded(monkeypatch):
    monkeypatch.setattr(load_env, "REPO_ROOT", Path(__file__).parent)
    load_env.load_repo_env()
    assert [name for name in ISOLATED if name in os.environ] == []


def test_monkeypatch_still_works(monkeypatch):
    monkeypatch.setenv("MODEL", "set-by-test")
    assert os.environ["MODEL"] == "set-by-test"
"""


def _write_fake_dotenv(folder: Path) -> None:
    lines = [f"{name}=fake-from-dotenv" for name in ISOLATED]
    (folder / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_pytest_ignores_dotenv_and_shell_values(tmp_path):
    shutil.copy(REPO_ROOT / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_probe.py").write_text(PROBE, encoding="utf-8")
    _write_fake_dotenv(tmp_path)
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    env.pop("PYTHON_DOTENV_DISABLED", None)
    env.update({name: "fake-from-shell" for name in ISOLATED})
    env["FAKE_LLM"] = "0"

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_load_repo_env_still_reads_dotenv_outside_the_test_guard(tmp_path, monkeypatch):
    for name in (*ISOLATED, "PYTHON_DOTENV_DISABLED"):
        monkeypatch.setenv(name, "placeholder")  # so teardown removes what load adds
        monkeypatch.delenv(name)
    _write_fake_dotenv(tmp_path)
    monkeypatch.setattr(load_env, "REPO_ROOT", tmp_path)

    load_env.load_repo_env()

    assert os.environ["GOOGLE_CLOUD_PROJECT"] == "fake-from-dotenv"
    assert os.environ["MODEL"] == "fake-from-dotenv"
