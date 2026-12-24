#!/usr/bin/env python3
"""Check tools and login, set the project, write .env, and ask before enabling APIs.

This script never creates a service-account key. Local runs use Application
Default Credentials from `gcloud auth application-default login`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from orchestrator_core import runner, validate
from orchestrator_core.validate import ValidationError

# Minimum APIs for planning with Vertex AI. The worker enables the rest on create.
SETUP_APIS = (
    "aiplatform.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "serviceusage.googleapis.com",
    "iam.googleapis.com",
    "cloudbilling.googleapis.com",
)

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_LOCATION = "global"

Prompt = Callable[[str], str]


def _prompt(message: str) -> str:
    return input(message)


def which(name: str) -> str | None:
    return shutil.which(name)


def check_tools() -> list[str]:
    missing: list[str] = []
    if sys.version_info < (3, 11):
        missing.append("Python 3.11 or newer")
    for tool in ("gcloud", "bq"):
        if which(tool) is None:
            missing.append(tool)
    return missing


def _json(stdout: str):
    text = (stdout or "").strip()
    if not text:
        return None
    return json.loads(text)


def active_account() -> str:
    result = runner.run_gcloud(
        ["auth", "list", "--filter=status:ACTIVE", "--format=value(account)", "--quiet"]
    )
    if not result.ok:
        return ""
    return result.stdout.strip()


def adc_ok() -> bool:
    result = runner.run_gcloud(
        ["auth", "application-default", "print-access-token", "--quiet"]
    )
    return result.ok and bool(result.stdout.strip())


def project_exists(project: str) -> bool:
    result = runner.run_gcloud(
        ["projects", "describe", project, "--format=json", "--quiet"]
    )
    return result.ok


def billing_enabled(project: str) -> bool | None:
    result = runner.run_gcloud(
        ["billing", "projects", "describe", project, "--format=json", "--quiet"]
    )
    if not result.ok:
        return None
    data = _json(result.stdout) or {}
    if "billingEnabled" not in data:
        return None
    return bool(data.get("billingEnabled"))


def env_text(
    project: str,
    *,
    location: str = DEFAULT_LOCATION,
    model: str = DEFAULT_MODEL,
    allowed_projects: str = "",
    name_prefix: str = "",
    dry_run: str = "false",
    use_vertex: str = "true",
) -> str:
    allowed = allowed_projects or project
    return (
        "# Written by scripts/setup.sh. Do not commit this file.\n"
        f"GOOGLE_CLOUD_PROJECT={project}\n"
        f"GOOGLE_CLOUD_LOCATION={location}\n"
        f"GOOGLE_GENAI_USE_VERTEXAI={use_vertex}\n"
        f"MODEL={model}\n"
        f"ALLOWED_PROJECTS={allowed}\n"
        f"NAME_PREFIX={name_prefix}\n"
        f"DRY_RUN={dry_run}\n"
        "# Optional Gemini Developer API key. Leave unset when using Vertex AI + ADC.\n"
        "# GOOGLE_API_KEY=\n"
    )


def write_env(path: Path, contents: str, *, overwrite: bool, prompt: Prompt) -> bool:
    if path.exists() and not overwrite:
        answer = prompt(f"{path} already exists. Overwrite? [y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            return False
    path.write_text(contents, encoding="utf-8")
    return True


def enable_apis(project: str, apis: tuple[str, ...] = SETUP_APIS):
    return runner.run_gcloud(
        ["services", "enable", *apis, f"--project={project}", "--quiet"]
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare this clone to use your own Google Cloud project."
    )
    parser.add_argument("--project", help="Google Cloud project id")
    parser.add_argument("--location", default=os.getenv("GOOGLE_CLOUD_LOCATION", DEFAULT_LOCATION))
    parser.add_argument("--model", default=os.getenv("MODEL", DEFAULT_MODEL))
    parser.add_argument("--name-prefix", default=os.getenv("NAME_PREFIX", ""))
    parser.add_argument(
        "--enable-apis",
        action="store_true",
        help="Enable the setup APIs without asking",
    )
    parser.add_argument(
        "--skip-enable-apis",
        action="store_true",
        help="Do not enable any API",
    )
    parser.add_argument(
        "--overwrite-env",
        action="store_true",
        help="Replace an existing .env without asking",
    )
    parser.add_argument(
        "--env-file",
        default=str(REPO_ROOT / ".env"),
        help="Where to write .env",
    )
    return parser.parse_args(argv)


def run_setup(argv: list[str] | None = None, prompt: Prompt = _prompt) -> int:
    args = parse_args(argv)
    missing = check_tools()
    if missing:
        print("Missing: " + ", ".join(missing))
        print("Install the Google Cloud CLI: https://cloud.google.com/sdk/docs/install")
        return 1

    account = active_account()
    if not account:
        print("No active gcloud account. Run: gcloud auth login")
        return 1
    if not adc_ok():
        print("Application Default Credentials are missing.")
        print("Run: gcloud auth application-default login")
        return 1

    project = (args.project or os.getenv("GOOGLE_CLOUD_PROJECT") or "").strip()
    if not project:
        project = prompt("Google Cloud project id: ").strip()
    try:
        validate.check("project", project)
    except ValidationError as exc:
        print(str(exc))
        return 1

    if not project_exists(project):
        print(f"Cannot describe project {project}. Check the id and your access.")
        return 1

    billed = billing_enabled(project)
    if billed is False:
        print(f"Billing is off for {project}. Turn billing on before using this tool.")
        print("https://cloud.google.com/billing/docs/how-to/modify-project")
        return 1
    if billed is None:
        print("Could not read billing status. Confirm billing is on in the console.")

    set_project = runner.run_gcloud(["config", "set", "project", project, "--quiet"])
    if not set_project.ok:
        print(set_project.stderr.strip() or "Failed to set the gcloud project.")
        return 1

    quota = runner.run_gcloud(
        ["auth", "application-default", "set-quota-project", project, "--quiet"]
    )
    if not quota.ok:
        print(quota.stderr.strip() or "Failed to set the ADC quota project.")
        return 1

    enable = args.enable_apis
    if not enable and not args.skip_enable_apis:
        print("These APIs are needed to plan with Gemini on Vertex AI:")
        for api in SETUP_APIS:
            print(f"  {api}")
        answer = prompt("Enable these APIs on this project? [y/N] ").strip().lower()
        enable = answer in {"y", "yes"}
    if enable:
        result = enable_apis(project)
        if not result.ok:
            print(result.stderr.strip() or "Failed to enable APIs.")
            return 1
        print("Enabled setup APIs.")
    else:
        print("Skipped enabling APIs. The worker still asks before creating resources.")

    contents = env_text(
        project,
        location=args.location,
        model=args.model,
        allowed_projects=project,
        name_prefix=args.name_prefix,
    )
    written = write_env(
        Path(args.env_file),
        contents,
        overwrite=args.overwrite_env,
        prompt=prompt,
    )
    if written:
        print(f"Wrote {args.env_file}")
    else:
        print("Left the existing .env unchanged.")

    print("Setup finished. Next: adk web cloud_orchestrator/agents")
    return 0


def main() -> int:
    return run_setup()


if __name__ == "__main__":
    raise SystemExit(main())
