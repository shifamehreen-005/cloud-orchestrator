"""The visitor's own Google Cloud code: held for one request, given to gcloud, then dropped.

This is the one place that decides whose Google Cloud login a command gets. Online that is only ever the
visitor's: without a code no Google command starts, and the server's own login is out of reach. The code is
in the environment of the gcloud it is for, and nowhere else. Only the project the visitor chose can be used.
https://cloud.google.com/sdk/docs/authorizing (CLOUDSDK_AUTH_ACCESS_TOKEN)
"""

from __future__ import annotations

import hmac
import os
import re
import secrets
import tempfile
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, Callable, Iterator, Mapping, Optional

from orchestrator_core import busy, validate
from orchestrator_core.web_guard import is_public

if TYPE_CHECKING:
    from orchestrator_core.runner import RunResult

HEADER = "x-gcp-token"
PROJECT_HEADER = "x-gcp-project"
WORDS = {
    "no_token": "Connect your Google Cloud first.",
    "bad_token": "That Google Cloud code didn't work. Get a new one and paste it again.",
    "expired_token": "Your Google Cloud code has run out. Get a new one and paste it again.",
    "no_project": "Pick a Google Cloud project first.",
}
GO_ON = (
    "Your Google Cloud code ran out, so I stopped. What was built is on your list. "
    "Connect again with a new code, then say yes to the same plan to go on. Pieces that are already there stay as they are."
)
NOT_STARTED = {
    "expired_token": "Your Google Cloud code ran out before this step. Nothing was changed.",
    "ended": "This chat ended before this step. Nothing was changed.",
}
NOT_CHECKED = "We couldn't reach Google Cloud just now. Try again in a minute."
NO_PROJECTS = "This account has no Google Cloud project yet. Create one in Google Cloud, then connect again."
NO_BILLING = "Billing is off for {project}. You can plan, but Google may refuse to build until you turn it on."
FRESH_S = 15  # Google took the code this short ago, so it is not asked again before the next step.
NOT_ONLINE = "is not available on the website yet"

# What works with a visitor's code. All of it is gcloud with --project, or a client that takes `credentials()`.
# Left out: bq and kubectl (they can't take the code safely), files on the server's own disk, and steps that
# can reach into another project. Anything new is left out until it is put here.
ONLINE = frozenset({
    "artifacts.create_repo", "artifacts.delete_repo",
    "cloud_run.delete_service", "cloud_run.deploy_service", "cloud_run.get_url", "cloud_run.update_env",
    "cloud_sql.create_database", "cloud_sql.create_instance", "cloud_sql.create_user", "cloud_sql.delete_instance",
    "cloud_sql.set_authorized_network",
    "compute.create_vm", "compute.delete_vm", "compute.get_external_ip", "compute.snapshot_disk", "compute.start_vm", "compute.stop_vm",
    "firestore.create_db", "firestore.delete_db", "firestore.seed_docs", "firestore.set_ttl",
    "gke.create_autopilot_cluster", "gke.delete_cluster",
    "iam.create_sa", "iam.delete_sa", "iam.grant_resource_role", "iam.grant_role",
    "monitoring.create_alert", "monitoring.create_dashboard", "monitoring.delete_alert", "monitoring.delete_dashboard",
    "pubsub.create_subscription", "pubsub.create_topic", "pubsub.delete_subscription", "pubsub.delete_topic", "pubsub.publish", "pubsub.pull",
    "secret_manager.access_secret", "secret_manager.add_version", "secret_manager.create_secret", "secret_manager.delete_secret",
    "storage.create_bucket", "storage.delete_bucket", "storage.set_lifecycle_rule", "storage.set_public_read",
    "vpc.create_firewall_rule", "vpc.create_network", "vpc.create_serverless_connector", "vpc.create_subnet",
    "vpc.delete_firewall_rule", "vpc.delete_network", "vpc.delete_serverless_connector", "vpc.delete_subnet", "vpc.list_subnets",
})

_CODE = re.compile(r"[\x21-\x7e]{20,4096}")
# From the server's environment gcloud gets these and nothing more, so no login or key of the server's.
_KEPT = {
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "PYTHONUTF8",
    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "CLOUDSDK_PYTHON", "CLOUDSDK_PYTHON_SITEPACKAGES",
}
# Flags that pick another login or another settings file, or print what is sent.
_NEVER = {"--account", "--impersonate-service-account", "--access-token-file", "--configuration", "--flags-file", "--billing-project", "--log-http"}
_SOME_PROJECT = re.compile(r"\bprojects/([^/\s]+)/")
_RAN_OUT = re.compile(r"\bUNAUTHENTICATED\b|HTTPError 401|ACCESS_TOKEN_EXPIRED|invalid authentication credentials", re.I)


class Held:
    """The code of one request. It is emptied when the request ends, also for a thread that still runs."""

    __slots__ = ("code", "project", "given", "ran_out", "ended", "worked")

    def __init__(self, code: str, project: str, ended: Callable[[], bool]) -> None:
        self.code, self.project, self.given, self.ran_out, self.ended = code, project, bool(code), False, ended
        self.worked = 0.0  # When Google last took it.


_held: ContextVar[Optional[Held]] = ContextVar("google_cloud_code", default=None)
_MARK_KEY = secrets.token_bytes(32)  # New each time the program starts.


@contextmanager
def holding(code: str, project: str = "", ended: Callable[[], bool] = lambda: False) -> Iterator[Held]:
    """Keep this code for one request. `ended` says whether the visitor has left."""
    held = Held(code, project, ended)
    mark = _held.set(held)
    try:
        yield held
    finally:
        _held.reset(mark)
        held.code = ""


def wrong_with(code: str, project: Optional[str]) -> str:
    """The code for what we don't even try, or "". `project` is None when it is not needed yet."""
    if not code:
        return "no_token" if is_public() else ""
    if not _CODE.fullmatch(code):
        return "bad_token"
    if project is None:
        return ""
    try:
        validate.check("project", project)
    except validate.ValidationError:
        return "no_project"
    return ""


def visitors_own() -> bool:
    """True when only the visitor's code may be used: always online, and on your own computer when one was given."""
    held = _held.get()
    return is_public() or bool(held and held.given)


def is_here() -> bool:
    """True while there is a code to use."""
    held = _held.get()
    return bool(held and held.code)


def login_mark() -> str:
    """Tells one code from another, without the code. "" when there is none."""
    return mark_of(code())


def mark_of(secret: str) -> str:
    return hmac.new(_MARK_KEY, secret.encode(), "sha256").hexdigest() if secret else ""


def code() -> str:
    """The visitor's code, for one question to Google. Never keep it."""
    held = _held.get()
    return held.code if held else ""


def worked() -> None:
    """Google just took the code."""
    if held := _held.get():
        held.worked = time.monotonic()


def default_project() -> str:
    """The project to build in when the plan names none. Online it is never the server's own."""
    if not visitors_own():
        return os.environ.get("GOOGLE_CLOUD_PROJECT") or ""
    held = _held.get()
    return held.project if held else ""


def allowed_projects() -> str:
    """Like the ALLOWED_PROJECTS setting, split by commas. "" means any. With a visitor's code, only the chosen one."""
    own = os.environ.get("ALLOWED_PROJECTS", "").strip()
    chosen = default_project()
    if not visitors_own() or (own and not is_public() and chosen not in [item.strip() for item in own.split(",")]):
        return own  # On your own computer your own list still counts.
    return chosen or "none"


def not_online(action: str) -> bool:
    return visitors_own() and action not in ONLINE


def ran_out() -> bool:
    held = _held.get()
    return bool(held and held.ran_out)


def why_stop() -> str:
    """Why the next step must not start: "expired_token", "ended", or ""."""
    held = _held.get()
    if held is None:
        return ""
    return "ended" if held.ended() else "expired_token" if held.ran_out else ""


def try_out() -> None:
    """Before a step: does Google still take the code? Otherwise its create could end in "not sure it was made"."""
    from orchestrator_core import runner

    held = _held.get()
    if held and held.code and not held.ran_out and time.monotonic() - held.worked >= FRESH_S:
        runner.run_gcloud(["projects", "describe", held.project, f"--project={held.project}", "--quiet", "--format=json"])


def heard(said: str) -> None:
    """Google's answer to a step that failed. It may say that the code is over."""
    held = _held.get()
    if held and held.given and _RAN_OUT.search(said or ""):
        held.ran_out = True


def refusal(args: list[str]) -> str:
    """Why this command must not start, written the way gcloud writes it, or ""."""
    if not visitors_own():
        return ""
    if not is_here():
        return "ERROR: UNAUTHENTICATED: No Google Cloud code was given, so nothing was run."
    if args[0] != "gcloud":
        return f"ERROR: PERMISSION_DENIED: {args[0]} {NOT_ONLINE}."
    chosen = default_project()
    named = [arg.partition("=")[2] for arg in args if arg.startswith("--project=")]
    named += [found for arg in args for found in _SOME_PROJECT.findall(arg)]
    if args[1:2] == ["projects"] or args[1:3] == ["billing", "projects"]:
        named += [arg for arg in args[args.index("projects") + 2:] if not arg.startswith("-")]
    listing = args[1:3] == ["projects", "list"]
    if (not listing and not any(arg.startswith("--project=") for arg in args)) or any(name != chosen for name in named):
        return "ERROR: PERMISSION_DENIED: Only the project you picked can be used, so nothing was run."
    if any(arg.partition("=")[0] in _NEVER | {"--project"} and not arg.startswith("--project=") for arg in args):
        return "ERROR: PERMISSION_DENIED: This command could use another login, so nothing was run."
    return ""


def call(backend: Callable[..., "RunResult"], args: list[str], stdin: Optional[str], timeout: float, env: Optional[Mapping[str, str]]) -> "RunResult":
    """Runs a command, with the visitor's code when there has to be one."""
    if not visitors_own():
        return backend(args, stdin, timeout, env)
    from orchestrator_core import google_errors
    from orchestrator_core.runner import RunResult

    if no := refusal(args):  # Asked again, because the request can end between two commands.
        return RunResult(args, 1, "", no)
    held = _held.get()
    code = held.code
    # A settings folder of its own, so nothing is read from, or left for, anybody else.
    with tempfile.TemporaryDirectory(prefix="visitor-gcloud-", ignore_cleanup_errors=True) as folder:
        got = backend(args, stdin, timeout, _environment(folder, code, held.project))
    if not got.ok and google_errors.kind(got) == google_errors.SIGNED_OUT:
        held.ran_out = True
    elif got.ok:
        held.worked = time.monotonic()
    else:
        heard(f"{got.stderr}\n{got.stdout}")
    return RunResult(got.args, got.returncode, (got.stdout or "").replace(code, "***"), (got.stderr or "").replace(code, "***"))


def _environment(folder: str, code: str, project: str) -> dict[str, str]:
    kept = {name: value for name, value in os.environ.items() if name.upper() in _KEPT}
    return {
        **kept, "HOME": folder, "USERPROFILE": folder, "APPDATA": folder, "LOCALAPPDATA": folder,
        "CLOUDSDK_CONFIG": folder, "CLOUDSDK_CORE_PROJECT": project, "CLOUDSDK_CORE_DISABLE_PROMPTS": "1",
        "CLOUDSDK_CORE_DISABLE_FILE_LOGGING": "1", "CLOUDSDK_CORE_DISABLE_USAGE_REPORTING": "1",
        "CLOUDSDK_CORE_CHECK_GCE_METADATA": "0",  # On a Google computer gcloud would find the server's own login there.
        "CLOUDSDK_AUTH_ACCESS_TOKEN": code,
    }


def credentials() -> Any:
    """For Google's Python clients: the visitor's code, or None to let the client use this computer's own login."""
    if not visitors_own():
        return None
    if not is_here():
        raise PermissionError(WORDS["no_token"])
    return _credentials(_held.get())


def _credentials(held: Held) -> Any:
    from google.auth import credentials as google_credentials
    from google.auth import exceptions

    class FromTheVisitor(google_credentials.Credentials):
        """Reads the code from the holder each time, so a client that lives longer has nothing."""

        def __init__(self) -> None:
            super().__init__()
            self._quota_project_id = held.project

        @property
        def token(self) -> str:
            return held.code

        @token.setter
        def token(self, _value: Any) -> None:
            """Google's own class empties it when it starts."""

        def refresh(self, request: Any) -> None:
            held.ran_out = True
            raise exceptions.RefreshError(WORDS["expired_token"])

    return FromTheVisitor()


def check() -> dict[str, Any]:
    """The visitor's projects, and whether billing is on for the chosen one, or for the first. Changes nothing."""
    import json

    from orchestrator_core import runner

    google_is_busy = False

    def ask(*words: str) -> Any:
        nonlocal google_is_busy
        got = busy.retry(lambda: runner.run_gcloud([*words, "--quiet"]), lambda r: "" if r.ok else r.stderr or r.stdout)
        google_is_busy = not got.ok and busy.is_busy(got.stderr or got.stdout)
        try:
            return json.loads(got.stdout) if got.ok else None
        except ValueError:
            return None

    rows = ask("projects", "list", "--filter=lifecycleState:ACTIVE", "--sort-by=projectId", "--limit=500", "--format=json(projectId,name)")
    if not isinstance(rows, list):
        return _answer(WORDS["bad_token"]) if ran_out() else {**_answer(busy.busy_line() if google_is_busy else NOT_CHECKED), "not_checked": True}
    projects = [{"id": str(row["projectId"]), "name": str(row.get("name") or "")} for row in rows if isinstance(row, dict) and row.get("projectId")]
    if not projects:
        return {**_answer(NO_PROJECTS), "url": "https://console.cloud.google.com/projectcreate", "link": "Create a project"}
    held = _held.get()
    if held.project not in [row["id"] for row in projects]:
        held.project = projects[0]["id"]
    billing = ask("billing", "projects", "describe", held.project, f"--project={held.project}", "--format=json(billingEnabled)")
    on = bool(billing.get("billingEnabled")) if isinstance(billing, dict) else None
    return {"ok": True, "message": NO_BILLING.format(project=held.project) if on is False else "", "projects": projects, "project": held.project, "billing": on}


def _answer(message: str) -> dict[str, Any]:
    return {"ok": False, "message": message, "projects": [], "project": "", "billing": None}
