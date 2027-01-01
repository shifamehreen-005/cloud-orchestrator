"""The read-only questions before a plan, asked over HTTPS, because each start of gcloud takes seconds.

ask() takes the gcloud command and gives the answer gcloud would give, from the same place at Google. Only a
clear answer counts: 200 with what was asked for, or Google's own 403 or 404. For all else it gives None, and
gcloud is asked. Nothing is built here. The code is the visitor's own, or on your own computer the token of the
account gcloud uses. That token stays in this program's memory, for five minutes at most.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import quote

from orchestrator_core import google_code, runner, validate
from orchestrator_core.runner import RunResult

logger = logging.getLogger("orchestrator_core.google_http")

KEEP_S = 5 * 60
TIMEOUT_S = 10
MOST_PAGES = 10
_now = time.monotonic


@dataclass(frozen=True)
class Address:
    url: str
    docs: str
    rows: str = ""  # The field with the rows, when the answer is a list.
    query: tuple[tuple[str, str], ...] = ()
    needs: str = "name"  # An answer about one thing without this field is no clear answer.
    page: str = "pageToken"
    quota: bool = False  # gcloud sends the project along for these (X-Goog-User-Project).


_DOCS = "https://cloud.google.com/"
_COMPUTE = "https://compute.googleapis.com/compute/v1/projects/{project}"
_COMPUTE_DOCS = f"{_DOCS}compute/docs/reference/rest/v1/"

# The words of the gcloud command, and the address that has the same answer.
ADDRESSES = {
    "projects describe": Address(
        "https://cloudresourcemanager.googleapis.com/v1/projects/{name}", f"{_DOCS}resource-manager/reference/rest/v1/projects/get", needs="lifecycleState"),
    "billing projects describe": Address(
        "https://cloudbilling.googleapis.com/v1/projects/{name}/billingInfo", f"{_DOCS}billing/docs/reference/rest/v1/projects/getBillingInfo"),
    "billing budgets list": Address(
        "https://billingbudgets.googleapis.com/v1/billingAccounts/{billing_account}/budgets",
        f"{_DOCS}billing/docs/reference/budget/rest/v1/billingAccounts.budgets/list", rows="budgets", query=(("pageSize", "100"),), quota=True),
    "services list": Address(
        "https://serviceusage.googleapis.com/v1/projects/{project}/services", f"{_DOCS}service-usage/docs/reference/rest/v1/services/list",
        rows="services", query=(("filter", "state:ENABLED"), ("pageSize", "200"))),
    "compute regions describe": Address(f"{_COMPUTE}/regions/{{name}}", f"{_COMPUTE_DOCS}regions/get"),
    "compute machine-types describe": Address(f"{_COMPUTE}/zones/{{zone}}/machineTypes/{{name}}", f"{_COMPUTE_DOCS}machineTypes/get"),
    "compute project-info describe": Address(_COMPUTE, f"{_COMPUTE_DOCS}projects/get"),
    # Is it there?
    "compute instances list": Address(f"{_COMPUTE}/aggregated/instances", f"{_COMPUTE_DOCS}instances/aggregatedList", rows="items"),
    "compute networks describe": Address(f"{_COMPUTE}/global/networks/{{name}}", f"{_COMPUTE_DOCS}networks/get"),
    "compute firewall-rules describe": Address(f"{_COMPUTE}/global/firewalls/{{name}}", f"{_COMPUTE_DOCS}firewalls/get"),
    "storage buckets describe": Address("https://storage.googleapis.com/storage/v1/b/{name}", f"{_DOCS}storage/docs/json_api/v1/buckets/get"),
    "pubsub topics describe": Address(
        "https://pubsub.googleapis.com/v1/projects/{project}/topics/{name}", f"{_DOCS}pubsub/docs/reference/rest/v1/projects.topics/get"),
    "pubsub subscriptions describe": Address(
        "https://pubsub.googleapis.com/v1/projects/{project}/subscriptions/{name}", f"{_DOCS}pubsub/docs/reference/rest/v1/projects.subscriptions/get"),
    "secrets describe": Address(
        "https://secretmanager.googleapis.com/v1/projects/{project}/secrets/{name}",
        f"{_DOCS}secret-manager/docs/reference/rest/v1/projects.secrets/get", quota=True),
    "iam service-accounts describe": Address(
        "https://iam.googleapis.com/v1/projects/{project}/serviceAccounts/{name}", f"{_DOCS}iam/docs/reference/rest/v1/projects.serviceAccounts/get", quota=True),
    "sql instances describe": Address(
        "https://sqladmin.googleapis.com/v1/projects/{project}/instances/{name}", f"{_DOCS}sql/docs/mysql/admin-api/rest/v1/instances/get", quota=True),
    "firestore databases describe": Address(
        "https://firestore.googleapis.com/v1/projects/{project}/databases/{database}", f"{_DOCS}firestore/docs/reference/rest/v1/projects.databases/get", quota=True),
    "logging sinks describe": Address(
        "https://logging.googleapis.com/v2/projects/{project}/sinks/{name}", f"{_DOCS}logging/docs/reference/v2/rest/v2/projects.sinks/get", quota=True),
    "run services list": Address(
        "https://run.googleapis.com/apis/serving.knative.dev/v1/namespaces/{project}/services",
        f"{_DOCS}run/docs/reference/rest/v1/namespaces.services/list", rows="items", page="continue", quota=True),
}
_FLAGS = {"project", "quiet", "format", "enabled", "limit", "filter", "zone", "billing-account", "database"}
_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]*")


# --- sending ---


def _over_https(url: str, query: Mapping[str, str], headers: Mapping[str, str]) -> tuple[int, Any]:
    import httpx  # Comes with google-genai.

    got = httpx.get(url, params=query, headers=headers, timeout=TIMEOUT_S, follow_redirects=False, verify=True)
    return got.status_code, got.json()


_sender: Optional[Callable[..., tuple[int, Any]]] = _over_https  # Tests put a pretend Google here.


def _is_on() -> bool:
    """A pretend gcloud never goes with the real addresses."""
    return _sender is not None and (_sender is not _over_https or runner.is_real())


# --- whose login ---

# These change what gcloud asks, where, or how, so then the questions are left to gcloud.
_ONLY_GCLOUD = re.compile(
    r"quota_project|access_token_file|api_endpoint_overrides|\[proxy\]|CLOUDSDK_PROXY|use_client_certificate\s*=\s*true"
    r"|universe_domain\s*=\s*(?!googleapis\.com\s*$)", re.I | re.M)
_kept: Optional[tuple[tuple[str, str], float, str]] = None  # The settings and project it is for, since when, and the token.


def _settings() -> str:
    """gcloud's settings on this computer. Another account changes them. "" when they can't be read."""
    folder = os.environ.get("CLOUDSDK_CONFIG") or (
        os.path.join(os.environ.get("APPDATA", ""), "gcloud") if os.name == "nt" else os.path.expanduser("~/.config/gcloud"))
    said = [f"{name}={value}" for name, value in sorted(os.environ.items()) if name.upper().startswith("CLOUDSDK_")]
    try:
        name = os.environ.get("CLOUDSDK_ACTIVE_CONFIG_NAME") or Path(folder, "active_config").read_text(encoding="utf-8").strip()
        return "\n".join([*said, name, Path(folder, "configurations", f"config_{name}").read_text(encoding="utf-8")])
    except (OSError, ValueError):
        return ""


def own_token(project: str) -> str:
    """A token for the account that gcloud uses on this computer, or "". Never online, and never with a visitor's code."""
    global _kept
    if google_code.visitors_own() or not _is_on():
        return ""
    settings = _settings()
    if not settings or _ONLY_GCLOUD.search(settings):
        logger.info("gcloud's settings here are special or can't be read, so gcloud is asked instead")
        return ""
    whose = (google_code.mark_of(settings), project)
    kept = _kept  # Read once: the timer may drop it at any moment.
    if kept and kept[0] == whose and _now() - kept[1] < KEEP_S:
        return kept[2]
    try:
        with runner.watching(None):
            said = runner.run_gcloud(
                ["auth", "print-access-token", f"--project={project}", "--quiet"], timeout=90,
                env={**os.environ, "CLOUDSDK_CORE_DISABLE_FILE_LOGGING": "1"})  # Or gcloud writes the token to its log file.
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    token = said.stdout.strip() if said.ok else ""
    if google_code.wrong_with(token, None) or not token:
        return ""
    since = _now()
    _kept = (whose, since, token)
    timer = threading.Timer(KEEP_S, _drop, [since])  # Also gone when nobody asks again.
    timer.daemon = True
    timer.start()
    return token


def _drop(since: float) -> None:
    kept = _kept
    if kept and kept[1] == since:
        forget()


def forget() -> None:
    global _kept
    _kept = None


# --- the questions ---


def _find(command: Sequence[str]) -> Optional[tuple[str, Address, str, str, str]]:
    """The gcloud words, the address, its full url, the project, and the name to look for in a list."""
    words = [word for word in command if not word.startswith("-")]
    flags = {name: value for name, _, value in (word[2:].partition("=") for word in command if word.startswith("-"))}
    if set(flags) - _FLAGS or flags.get("format") != "json":
        return None
    for key, name in ((" ".join(words), ""), (" ".join(words[:-1]), (words or [""])[-1].removeprefix("gs://"))):
        address = ADDRESSES.get(key)
        if address is None or ("{name}" in address.url) != bool(name):
            continue
        parts = {"project": flags.get("project", ""), "name": name, "zone": flags.get("zone", ""),
                 "billing_account": flags.get("billing-account", ""), "database": flags.get("database", "")}
        if not re.fullmatch(validate.PATTERNS["project"], parts["project"]):
            return None
        if any(f"{{{part}}}" in address.url and not _PART.fullmatch(value) for part, value in parts.items()):
            return None
        url = address.url.format(**{part: quote(value, safe="") for part, value in parts.items()})
        return key, address, url, parts["project"], flags.get("filter", "").rpartition("=")[2]
    return None


def knows(command: Sequence[str]) -> bool:
    return _is_on() and _find(command) is not None


def ask(command: Sequence[str], own: Callable[[], str]) -> Optional[RunResult]:
    """What gcloud would say to this command, or None when gcloud has to be asked. `own` gives this computer's token."""
    if not knows(command) or google_code.refusal(["gcloud", *command]):
        return None
    token = google_code.code() if google_code.visitors_own() else own()
    if not token:
        return None
    try:
        said = _ask(command, token)
    except Exception as error:  # noqa: BLE001 - whatever went wrong, it is no answer
        logger.info("no answer over HTTPS: %s", type(error).__name__)
        return None
    if said and said.ok:
        google_code.worked()
    return said


def _ask(command: Sequence[str], token: str) -> Optional[RunResult]:
    key, address, url, project, wanted = _find(command)
    query, rows = dict(address.query), []
    for _page in range(MOST_PAGES):
        status, body = _send(url, query, token, project if address.quota else "")
        if status != 200:
            return _refused(command, key, status, body, token)
        if not isinstance(body, dict) or "error" in body or body.get("unreachable") or body.get("unreachables"):
            return None
        if not address.rows:
            return RunResult(["gcloud", *command], 0, json.dumps(body), "") if address.needs in body else None
        rows += _rows(body.get(address.rows) or [], wanted)
        more = body.get("nextPageToken") or (body.get("metadata") or {}).get("continue")
        if not more:
            return RunResult(["gcloud", *command], 0, json.dumps(rows), "")
        query[address.page] = more
    return None


def _send(url: str, query: Mapping[str, str], token: str, quota: str) -> tuple[int, Any]:
    """gcloud sends the project along for a person, and not for a service account. We can't tell, so a no is tried
    once more without it. Only a yes counts then. https://cloud.google.com/apis/docs/system-parameters"""
    headers = {"Authorization": f"Bearer {token}"}
    first = _sender(url, query, {**headers, "X-Goog-User-Project": quota} if quota else headers)
    if quota and first[0] == 403 and (second := _sender(url, query, headers))[0] == 200:
        return second
    if first[0] == 401:
        forget()
    return first


def _rows(found: Any, wanted: str) -> list[Any]:
    """The rows of one page, and only the ones with the wanted name when there is one."""
    if isinstance(found, dict):  # Machines come by zone.
        found = [row for zone in found.values() for row in zone.get("instances") or []]
    if not isinstance(found, list):
        raise ValueError("not a list")
    return [row for row in found if not wanted or (row.get("name") or row["metadata"]["name"]).lower() == wanted.lower()]


def _refused(command: Sequence[str], key: str, status: int, body: Any, token: str) -> Optional[RunResult]:
    """Google's 403 or 404, in gcloud's words. Without Google's own message it is no clear answer."""
    error = body.get("error") if isinstance(body, dict) else None
    name = {403: "PERMISSION_DENIED", 404: "NOT_FOUND"}.get(status)
    if not name or not isinstance(error, dict) or not error.get("message") or "Exceeded" in json.dumps(error.get("errors")):
        return None
    message = " ".join(str(error["message"]).replace(token, "***").split())
    said = f"Could not fetch resource:\n - {message}" if key.startswith("compute ") else f"{name}: {message}"
    return RunResult(["gcloud", *command], 1, "", f"ERROR: (gcloud.{key.replace(' ', '.')}) {said}")
