"""Tests for agent D: docs, env example, setup, cleanup, and the service table."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from orchestrator_core.registry import Cost, Maturity, action, unregister
from orchestrator_core.testing import fake_runner

from scripts import cleanup, gen_service_table, setup_cloud


OWNED_DOCS = [
    REPO / "README.md",
    REPO / "AGENTS.md",
    REPO / "docs" / "how-it-works.md",
    REPO / "docs" / "run-it-yourself.md",
    REPO / "docs" / "build-on-it.md",
    REPO / "docs" / "services.md",
    REPO / "docs" / "from-hackathon-to-now.md",
    REPO / "docs" / "test-results.md",
    REPO / "docs" / "problems-we-fixed.md",
    REPO / "docs" / "known-limits.md",
    REPO / "CHANGELOG.md",
]


def _doc(name: str) -> str:
    return (REPO / name).read_text(encoding="utf-8")


def test_owned_docs_exist():
    for path in OWNED_DOCS:
        assert path.is_file(), path


def test_readme_has_required_sections_and_no_invented_eval_numbers():
    readme = _doc("README.md")
    for needle in ("bring-your-own-cloud", "5-minute quickstart", "Limits", "<!-- fill after live eval -->"):
        assert needle in readme, needle
    design = _doc("docs/how-it-works.md")
    assert "```mermaid" in design
    assert "Safety model" in design
    services = _doc("docs/services.md")
    for needle in ("Maturity", "offline_tested", "experimental", "stable"):
        assert needle in services, needle
    rows = {line.split("`")[1]: line for line in services.splitlines() if line.startswith("| `")}
    for name, entry in gen_service_table.discover().items():
        if not entry.handler.__module__.startswith("orchestrator_core.services."):
            continue
        service, verb = name.split(".", 1)
        assert verb in rows[service], name
        assert entry.maturity.value in rows[service], name
    for path in OWNED_DOCS:
        text = path.read_text(encoding="utf-8")
        assert "GOOGLE_APPLICATION_CREDENTIALS" not in text, path
    assert "creds/worker.json" not in readme


def test_setup_doc_uses_adc_and_no_service_account_keys():
    text = _doc("docs/run-it-yourself.md")
    for needle in (
        "gcloud auth login",
        "gcloud auth application-default login",
        "gcloud auth application-default set-quota-project",
        "billing",
        "GOOGLE_API_KEY",
        "GOOGLE_GENAI_USE_VERTEXAI",
        "scripts/setup.sh",
    ):
        assert needle in text, needle
    assert "Create new key" not in text
    assert "does not create a service-account key" in text
    assert "does not use `creds/worker.json`" in text


def test_env_example_has_required_keys_and_no_secrets():
    text = (REPO / ".env.example").read_text(encoding="utf-8")
    for key in (
        "GOOGLE_CLOUD_PROJECT=",
        "GOOGLE_CLOUD_LOCATION=",
        "GOOGLE_GENAI_USE_VERTEXAI=",
        "MODEL=",
        "ALLOWED_PROJECTS=",
        "NAME_PREFIX=",
        "DRY_RUN=",
    ):
        assert key in text, key
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in text
    assert "BEGIN PRIVATE KEY" not in text


def test_demo_steps_are_documented():
    text = _doc("docs/run-it-yourself.md")
    for needle in (
        "plain English",
        "lost-and-found",
        "Also add a subscription",
        "shell characters",
        "setup.sh",
        "evals/results",
    ):
        assert needle in text, needle


def test_changelog_maps_findings_to_task_ids():
    text = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    for task in ("H", "W", "P", "G", "D", "E", "S1", "S5"):
        assert task in text
    assert "Three lists" in text or "three lists" in text
    assert "409" in text
    assert "shell" in text.lower()


def test_shell_scripts_are_executable_wrappers():
    for name in ("setup.sh", "cleanup.sh"):
        path = REPO / "scripts" / name
        assert path.is_file(), path
        # Windows checkouts do not keep Unix execute bits. The scripts are
        # still valid wrappers; Git Bash or `python scripts/*.py` can run them.
        if os.name != "nt":
            mode = path.stat().st_mode
            assert mode & stat.S_IXUSR
        body = path.read_text(encoding="utf-8")
        assert "shell=True" not in body


class _Dummy(BaseModel):
    name: str


def test_gen_service_table_empty_and_registered(tmp_path):
    empty = gen_service_table.render_table({})
    assert "No service plugins" in empty

    @action(
        "demo.ping",
        params=_Dummy,
        summary="Ping a demo resource",
        cost=Cost.FREE,
        maturity=Maturity.OFFLINE_TESTED,
        docs=("https://example.invalid/docs",),
    )
    def ping(p, ctx):
        return None

    try:
        from orchestrator_core.registry import all_actions

        table = gen_service_table.render_table(all_actions())
        assert "`demo.ping`" in table
        assert "offline_tested" in table
        assert "https://example.invalid/docs" in table
        readme = tmp_path / "README.md"
        readme.write_text(
            "before\n<!-- service-table:start -->\nold\n<!-- service-table:end -->\nafter\n",
            encoding="utf-8",
        )
        updated = gen_service_table.replace_table(readme.read_text(), table)
        assert "`demo.ping`" in updated
        assert "\nold\n" not in updated
    finally:
        unregister("demo.ping")


def test_setup_writes_env_and_asks_before_enabling_apis(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    answers = iter(["y",])  # enable APIs
    monkeypatch.setattr(setup_cloud, "which", lambda name: "/usr/bin/" + name)

    with fake_runner(strict=False) as fr:
        fr.on("gcloud", "auth", "list", stdout="user@example.com\n")
        fr.on(
            "gcloud",
            "auth",
            "application-default",
            "print-access-token",
            stdout="token\n",
        )
        fr.on("gcloud", "projects", "describe", stdout='{"projectId":"demo-proj-1"}')
        fr.on(
            "gcloud",
            "billing",
            "projects",
            "describe",
            stdout='{"billingEnabled": true}',
        )
        code = setup_cloud.run_setup(
            [
                "--project",
                "demo-proj-1",
                "--env-file",
                str(env_file),
                "--overwrite-env",
            ],
            prompt=lambda _msg: next(answers),
        )
    assert code == 0
    text = env_file.read_text(encoding="utf-8")
    assert "GOOGLE_CLOUD_PROJECT=demo-proj-1" in text
    assert "ALLOWED_PROJECTS=demo-proj-1" in text
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in text
    joined = [" ".join(cmd) for cmd in fr.commands]
    assert any(cmd.startswith("gcloud services enable") for cmd in joined)
    assert any("set-quota-project" in cmd for cmd in joined)
    for cmd in fr.commands:
        if cmd[0] == "gcloud" and cmd[1] not in {"auth", "config"}:
            assert any(part.startswith("--project=") or part == "demo-proj-1" or part.startswith("demo-proj-1") for part in cmd) or "projects" in cmd or "billing" in cmd or "config" in cmd


def test_setup_skips_apis_when_user_says_no(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    monkeypatch.setattr(setup_cloud, "which", lambda name: "/usr/bin/" + name)
    with fake_runner() as fr:
        fr.on("gcloud", "auth", "list", stdout="user@example.com\n")
        fr.on(
            "gcloud",
            "auth",
            "application-default",
            "print-access-token",
            stdout="token\n",
        )
        fr.on("gcloud", "projects", "describe", stdout='{"projectId":"demo-proj-1"}')
        fr.on(
            "gcloud",
            "billing",
            "projects",
            "describe",
            stdout='{"billingEnabled": true}',
        )
        code = setup_cloud.run_setup(
            [
                "--project",
                "demo-proj-1",
                "--env-file",
                str(env_file),
                "--overwrite-env",
            ],
            prompt=lambda _msg: "n",
        )
    assert code == 0
    assert not any(cmd[:3] == ["gcloud", "services", "enable"] for cmd in fr.commands)


def test_setup_refuses_when_not_logged_in(monkeypatch):
    monkeypatch.setattr(setup_cloud, "which", lambda name: "/usr/bin/" + name)
    with fake_runner() as fr:
        fr.on("gcloud", "auth", "list", stdout="")
        code = setup_cloud.run_setup(["--project", "demo-proj-1"], prompt=lambda _m: "n")
    assert code == 1


def test_setup_refuses_billing_off(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_cloud, "which", lambda name: "/usr/bin/" + name)
    with fake_runner() as fr:
        fr.on("gcloud", "auth", "list", stdout="user@example.com\n")
        fr.on(
            "gcloud",
            "auth",
            "application-default",
            "print-access-token",
            stdout="token\n",
        )
        fr.on("gcloud", "projects", "describe", stdout='{"projectId":"demo-proj-1"}')
        fr.on(
            "gcloud",
            "billing",
            "projects",
            "describe",
            stdout='{"billingEnabled": false}',
        )
        code = setup_cloud.run_setup(
            ["--project", "demo-proj-1", "--env-file", str(tmp_path / ".env")],
            prompt=lambda _m: "n",
        )
    assert code == 1


def test_cleanup_rejects_bad_prefix():
    with pytest.raises(Exception):
        cleanup.check_prefix("D")
    with pytest.raises(Exception):
        cleanup.check_prefix("default")
    assert cleanup.check_prefix("demo") == "demo"
    assert cleanup.matches_prefix("demo-bucket", "demo")
    assert not cleanup.matches_prefix("other-bucket", "demo")
    assert not cleanup.matches_prefix("default", "demo")


def _bucket_list():
    return json.dumps(
        [
            {"name": "demo-files"},
            {"name": "keep-me"},
            {"name": "default"},
        ]
    )


def test_cleanup_lists_prefix_matches_and_asks_once(capsys):
    asked = []

    def prompt(message: str) -> str:
        asked.append(message)
        return "n"

    with fake_runner() as fr:
        fr.on("gcloud", "storage", "buckets", "list", stdout=_bucket_list())
        code = cleanup.run_cleanup(
            ["--prefix", "demo", "--project", "demo-proj-1"],
            prompt=prompt,
        )
    out = capsys.readouterr().out
    assert code == 0
    assert "demo-files" in out
    assert "keep-me" not in out
    assert len(asked) == 1
    assert "No resources deleted." in out
    assert not any(cmd[1:3] == ["storage", "rm"] for cmd in fr.commands)


def test_cleanup_deletes_matching_bucket_when_the_prefix_is_typed_again():
    with fake_runner() as fr:
        fr.on("gcloud", "storage", "buckets", "list", stdout=_bucket_list())
        code = cleanup.run_cleanup(
            ["--prefix", "demo", "--project", "demo-proj-1"],
            prompt=lambda _m: "demo",
        )
    assert code == 1  # The fake cloud still lists it, so it is not called deleted.
    deletes = [cmd for cmd in fr.commands if cmd[1:3] == ["storage", "rm"]]
    assert deletes
    assert deletes[0][:6] == [
        "gcloud",
        "storage",
        "rm",
        "--recursive",
        "gs://demo-files/",
        "--project=demo-proj-1",
    ]
    assert "--quiet" in deletes[0]


def test_cleanup_list_commands_use_project_quiet_and_json():
    with fake_runner() as fr:
        cleanup.collect("demo-proj-1", "demo", "global")
    for cmd in fr.commands:
        if cmd[0] == "gcloud":
            assert "--project=demo-proj-1" in cmd
            assert "--quiet" in cmd
            if "list" in cmd:
                assert "--format=json" in cmd
        if cmd[0] == "bq":
            assert "--project_id=demo-proj-1" in cmd
            assert "--format=json" in cmd


def test_cleanup_command_uses_the_project_from_env_file(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.setattr(
        cleanup, "load_repo_env", lambda: monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-proj-1")
    )
    monkeypatch.setattr(sys, "argv", ["cleanup.py", "--prefix", "demo", "--list-only"])
    with fake_runner() as cloud:
        assert cleanup.main() == 0
    assert any("--project=demo-proj-1" in command for command in cloud.commands)


def test_cleanup_cli_help():
    proc = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "cleanup.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "--prefix" in proc.stdout
