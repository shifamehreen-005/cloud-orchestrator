"""The questions before a plan go to Google over HTTPS. They are as strict as the gcloud way, and the token stays inside."""

from __future__ import annotations

import json
import logging
import time
from urllib.parse import urlsplit

import httpx
import pytest

from cloud_orchestrator.agents.guard_agent.tools.check import check_plan
from cloud_orchestrator.agents.planner_agent import existing
from orchestrator_core import checks, events, google_code, google_http
from orchestrator_core.plan import Plan
from orchestrator_core.runner import RunResult
from test_fast_checks import ALPHA, BUCKET, NETWORK, VM, plan, slow  # noqa: F401 - fixture

TOKEN = "ya" + "29." + "ownerO1" * 9
ACCOUNT = "012345-678901-ABCDEF"
QUOTAS = [{"metric": m, "limit": 24, "usage": 1} for m in ("CPUS", "INSTANCES", "NETWORKS", "CPUS_ALL_REGIONS")]
PROJECT_URL = "cloudresourcemanager.googleapis.com/v1/projects/demo-project"
BILLING_URL = "cloudbilling.googleapis.com/v1/projects/demo-project/billingInfo"
BUDGETS_URL = f"billingbudgets.googleapis.com/v1/billingAccounts/{ACCOUNT}/budgets"
SERVICES_URL = "serviceusage.googleapis.com/v1/projects/demo-project/services"
COMPUTE = "compute.googleapis.com/compute/v1/projects/demo-project"


def no(status, message, reason=""):
    names = {400: "INVALID_ARGUMENT", 401: "UNAUTHENTICATED", 403: "PERMISSION_DENIED", 404: "NOT_FOUND", 429: "RESOURCE_EXHAUSTED"}
    return status, {"error": {"code": status, "message": message, "status": names.get(status, "UNAVAILABLE"), "errors": [{"reason": reason}]}}


class Rest:
    """Google's own addresses. Everything is fine until `says` is changed. Keeps each call."""

    def __init__(self):
        self.calls: list[tuple[str, dict, dict]] = []
        self.says = {
            PROJECT_URL: (200, {"projectId": "demo-project", "projectNumber": "1", "lifecycleState": "ACTIVE", "name": "Demo"}),
            BILLING_URL: (200, {"name": "projects/demo-project/billingInfo", "billingEnabled": True, "billingAccountName": f"billingAccounts/{ACCOUNT}"}),
            BUDGETS_URL: (200, {"budgets": [{"displayName": "b", "amount": {"specifiedAmount": {"units": "5"}}}]}),
            SERVICES_URL: (200, {"services": [{"name": "projects/1/services/storage.googleapis.com", "config": {"name": "storage.googleapis.com"}}]}),
            f"{COMPUTE}/zones/us-central1-a/machineTypes/e2-micro": (200, {"name": "e2-micro", "guestCpus": 2}),
            f"{COMPUTE}/regions/us-central1": (200, {"name": "us-central1", "quotas": QUOTAS}),
            COMPUTE: (200, {"name": "demo-project", "quotas": QUOTAS}),
        }

    def __call__(self, url, query, headers):
        self.calls.append((url, dict(query), dict(headers)))
        said = self.says[url.removeprefix("https://")]
        said = said(query, headers) if callable(said) else said
        if isinstance(said, Exception):
            raise said
        return said


@pytest.fixture
def rest(slow, monkeypatch, tmp_path):  # noqa: F811
    """The same healthy project over HTTPS (`rest`) and through gcloud (`slow.fake`)."""
    made = Rest()
    made.gcloud = slow
    monkeypatch.setattr(google_http, "_sender", made)
    (tmp_path / "configurations").mkdir()
    (tmp_path / "active_config").write_text("default", encoding="utf-8")
    made.settings = tmp_path / "configurations" / "config_default"
    made.settings.write_text("[core]\naccount = me@example.com\n", encoding="utf-8")
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path))
    google_http.forget()
    for words, url in {
        ("projects", "describe"): PROJECT_URL, ("billing", "projects", "describe"): BILLING_URL, ("billing", "budgets", "list"): BUDGETS_URL,
        ("services", "list"): SERVICES_URL, ("compute", "machine-types"): f"{COMPUTE}/zones/us-central1-a/machineTypes/e2-micro",
        ("compute", "regions"): f"{COMPUTE}/regions/us-central1", ("compute", "project-info"): COMPUTE,
    }.items():
        body = made.says[url][1]
        slow.fake.on("gcloud", *words, stdout=json.dumps(body.get("budgets") or body.get("services") or body))
    slow.fake.on("gcloud", "auth", "print-access-token", stdout=f"{TOKEN}\n")
    yield made
    google_http.forget()


def by_gcloud(monkeypatch, *steps, build=False):
    with monkeypatch.context() as m:
        m.setattr(google_http, "_sender", None)
        return check_plan(plan(*steps, build=build))


# --- fewer starts of gcloud ---


@pytest.mark.parametrize("steps, before", [([BUCKET], 5), ([BUCKET, VM, NETWORK], 8)])
def test_one_start_of_gcloud_for_a_plan_and_none_for_the_next(rest, monkeypatch, steps, before):
    old = by_gcloud(monkeypatch, *steps)
    assert len(rest.gcloud.starts()) == before
    with checks.using(checks.Known()):
        assert check_plan(plan(*steps)) == old
        assert rest.gcloud.starts() == ["auth print-access-token"]
        assert check_plan(plan(*steps)) == old
        assert rest.gcloud.starts() == []


def test_with_a_visitors_code_gcloud_is_not_started_at_all(rest, monkeypatch):
    monkeypatch.setenv("PUBLIC", "1")
    with google_code.holding(ALPHA, "demo-project"):
        assert check_plan(plan())["status"] == "WARN"
    assert rest.gcloud.starts() == []
    assert {headers["Authorization"] for _url, _query, headers in rest.calls} == {f"Bearer {ALPHA}"}


def test_online_the_servers_own_token_is_never_asked_for(rest, monkeypatch):
    monkeypatch.setenv("PUBLIC", "1")
    assert google_http.own_token("demo-project") == ""
    assert check_plan(plan())["status"] == "BLOCK"
    with google_code.holding(ALPHA, "alpha-project"):  # Another project than the one they picked.
        check_plan(plan())
    assert rest.gcloud.starts() == [] and rest.calls == []


# --- the same verdict both ways ---

GONE, DENIED = "Project 'demo-project' not found or deleted.", "The caller does not have permission"
SPENT = {"displayName": "b", "amount": {"specifiedAmount": {"units": "5"}}}
REGION_URL = f"{COMPUTE}/regions/us-central1"


def full(metric):
    return {"name": "x", "quotas": [{"metric": metric, "limit": 1, "usage": 1}]}


# rule: (the gcloud command, the address, what Google answers, the verdict, words in the reasons)
RULES = {
    "project gone": ("projects describe", PROJECT_URL, no(404, GONE), "BLOCK", "does not exist or is not visible"),
    "project not allowed": ("projects describe", PROJECT_URL, no(403, DENIED), "BLOCK", "No permission to read project"),
    "project off": ("projects describe", PROJECT_URL, (200, {"lifecycleState": "DELETE_REQUESTED"}), "BLOCK", "not ACTIVE"),
    "billing off": ("billing projects describe", BILLING_URL, (200, {"name": "x", "billingEnabled": False}), "BLOCK", "Billing is not enabled"),
    "billing left out": ("billing projects describe", BILLING_URL, (200, {"name": "x"}), "BLOCK", "Billing is not enabled"),
    "billing not allowed": ("billing projects describe", BILLING_URL, no(403, DENIED), "WARN", "couldn't check billing"),
    "billing gone": ("billing projects describe", BILLING_URL, no(404, "Requested entity was not found."), "BLOCK", "Could not read billing"),
    "billing account odd": ("billing projects describe", BILLING_URL, (200, {"name": "x", "billingEnabled": True, "billingAccountName": "?"}), "WARN", "could not be parsed"),
    "no budget": ("billing budgets list", BUDGETS_URL, (200, []), "WARN", "No budget covers"),
    "budget of another project": ("billing budgets list", BUDGETS_URL, (200, [{**SPENT, "budgetFilter": {"projects": ["projects/2"]}}]), "WARN", "No budget covers"),
    "budget used up": ("billing budgets list", BUDGETS_URL, (200, [{**SPENT, "amountSpent": {"units": "6"}}]), "BLOCK", "exceeded"),
    "budget nearly used up": ("billing budgets list", BUDGETS_URL, (200, [{**SPENT, "amountSpent": {"units": "4", "nanos": 900000000}}]), "WARN", "near its limit"),
    "budgets not allowed": ("billing budgets list", BUDGETS_URL, no(403, DENIED), "WARN", "Could not list budgets"),
    "services not allowed": ("services list", SERVICES_URL, no(403, DENIED), "WARN", "Could not list enabled APIs"),
    "no service on": ("services list", SERVICES_URL, (200, []), "WARN", ""),
    "machines at the limit": ("compute regions describe", REGION_URL, (200, full("INSTANCES")), "BLOCK", "INSTANCES in us-central1"),
    "limits not allowed": ("compute regions describe", REGION_URL, no(403, "Required 'compute.regions.get' permission for 'projects/x'"), "WARN", "No live quota reading"),
    "networks at the limit": ("compute project-info describe", COMPUTE, (200, full("NETWORKS")), "BLOCK", "NETWORKS in global"),
    "machine type unknown": ("compute machine-types describe", f"{COMPUTE}/zones/us-central1-a/machineTypes/e2-micro", no(404, "The resource 'projects/x/y' was not found"), "WARN", ""),
}


@pytest.mark.parametrize("build", [False, True])
@pytest.mark.parametrize("rule", RULES)
def test_both_ways_give_the_same_verdict_for_every_rule(rest, monkeypatch, rule, build):
    words, url, (status, body), verdict, reason = RULES[rule]
    if status == 200:
        rest.gcloud.fake.on("gcloud", *words.split(), stdout=json.dumps(body))
        body = {{BUDGETS_URL: "budgets", SERVICES_URL: "services"}[url]: body} if isinstance(body, list) else body
    else:
        error = body["error"]
        said = f"Could not fetch resource:\n - {error['message']}" if url.startswith(COMPUTE) else f"{error['status']}: {error['message']}"
        rest.gcloud.fake.on("gcloud", *words.split(), returncode=1, stderr=f"ERROR: (gcloud.{words.replace(' ', '.')}) {said}")
    steps = (BUCKET, VM, NETWORK)
    old = by_gcloud(monkeypatch, *steps, build=build)
    rest.gcloud.starts()
    if status == 200 and "lifecycleState" in body:
        body = {"name": "Demo", **body}
    rest.says[url] = (status, body)
    new = check_plan(plan(*steps, build=build))
    assert new == old and new["status"] == verdict and any(reason in r for r in new["reasons"])
    assert rest.gcloud.starts() == ["auth print-access-token"]  # Every one of these is a clear answer.


def test_without_a_login_the_words_are_the_same(rest, monkeypatch):
    rest.gcloud.fake.on("gcloud", "auth", "print-access-token", returncode=1, stderr="ERROR: You do not currently have an active account selected.")
    rest.gcloud.fake.on("gcloud", "auth", "list", stdout="[]")
    old = by_gcloud(monkeypatch)
    assert check_plan(plan()) == old and old["status"] == "BLOCK" and "gcloud auth login" in old["reasons"][-1]
    assert rest.calls == []


# --- no clear answer is never "fine" ---

UNCLEAR = {
    "no net": httpx.ConnectError("no"), "too slow": httpx.ReadTimeout("no"), "not json": ValueError("no"),
    "busy": no(429, "Quota exceeded"), "broken": no(503, "Try later"), "signed out": no(401, "Request had invalid credentials"),
    "moved": (302, {}), "empty": (200, {}), "a list": (200, []), "nothing": (200, None), "an error inside": (200, no(403, "x")[1]),
    "a page and no answer": (404, {}), "too many calls": no(403, "Rate Limit Exceeded", "rateLimitExceeded"), "bad question": no(400, "Bad"),
}


@pytest.mark.parametrize("url, words", [(PROJECT_URL, "projects describe"), (BILLING_URL, "billing projects describe")])
@pytest.mark.parametrize("what", UNCLEAR)
def test_without_a_clear_answer_gcloud_is_asked_and_its_word_counts(rest, monkeypatch, what, url, words):
    rest.says[url] = UNCLEAR[what]
    assert check_plan(plan()) == by_gcloud(monkeypatch)
    rest.gcloud.fake.on("gcloud", *words.split(), returncode=1, stderr="ERROR: gcloud crashed")
    rest.gcloud.starts()
    assert check_plan(plan())["status"] == "BLOCK"
    assert words in " ".join(rest.gcloud.starts())


@pytest.mark.parametrize("url", [BUDGETS_URL, SERVICES_URL])
@pytest.mark.parametrize("what", sorted(set(UNCLEAR) - {"empty"}))  # An empty list of budgets is an answer.
def test_an_unclear_list_is_asked_again_too(rest, monkeypatch, url, what):
    rest.says[url] = UNCLEAR[what]
    assert check_plan(plan()) == by_gcloud(monkeypatch)


def test_every_page_of_a_list_is_read_and_one_that_never_ends_is_no_answer(rest):
    used_up = {**SPENT, "amountSpent": {"units": "6"}}
    rest.says[BUDGETS_URL] = lambda query, _h: (200, {"budgets": [used_up]} if query.get("pageToken") == "two" else {"budgets": [SPENT], "nextPageToken": "two"})
    assert check_plan(plan())["status"] == "BLOCK"
    rest.says[BUDGETS_URL] = (200, {"budgets": [], "nextPageToken": "again"})
    rest.gcloud.starts()
    check_plan(plan())
    assert "billing budgets list" in rest.gcloud.starts()


def test_the_budgets_are_asked_for_on_the_project_like_gcloud_does_and_once_more_without(rest):
    """https://cloud.google.com/apis/docs/system-parameters (X-Goog-User-Project)"""
    used_up = {**SPENT, "amountSpent": {"units": "6"}}
    rest.says[BUDGETS_URL] = lambda _q, headers: no(403, "It is disabled.", "SERVICE_DISABLED") if "X-Goog-User-Project" in headers else (200, {"budgets": [used_up]})
    assert check_plan(plan())["status"] == "BLOCK"
    assert {h.get("X-Goog-User-Project") for url, _q, h in rest.calls if "billingbudgets" in url} == {"demo-project", None}
    assert {h.get("X-Goog-User-Project") for url, _q, h in rest.calls if "billingbudgets" not in url} == {None}


# --- the token ---


def test_the_token_is_kept_for_five_minutes_at_most(rest, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(google_http, "_now", lambda: now[0])
    ask = lambda: google_http.own_token("demo-project")  # noqa: E731
    assert ask() == ask() == TOKEN and len(rest.gcloud.starts()) == 1
    now[0] += 5 * 60
    assert ask() == TOKEN and len(rest.gcloud.starts()) == 1
    monkeypatch.setattr(google_http, "KEEP_S", 0.05)
    google_http.forget()
    ask()
    deadline = time.monotonic() + 5
    while google_http._kept and time.monotonic() < deadline:
        time.sleep(0.02)
    assert google_http._kept is None  # Also when nobody asks again.


def test_another_account_another_project_a_build_and_a_block_start_over(rest):
    with checks.using(checks.Known()):
        check_plan(plan())
        rest.gcloud.starts()
        rest.settings.write_text("[core]\naccount = other@example.com\n", encoding="utf-8")
        rest.gcloud.fake.on("gcloud", "auth", "print-access-token", stdout=TOKEN.replace("O1", "P2"))
        rest.calls.clear()
        check_plan(plan())
        assert rest.gcloud.starts() == ["auth print-access-token"] and len(rest.calls) == 4  # Nothing from the first account.
        check_plan(plan(build=True))
        assert rest.gcloud.starts() == ["auth print-access-token"] and len(rest.calls) == 8
        google_http.own_token("other-project")
        assert rest.gcloud.starts() == ["auth print-access-token"]
        rest.says[BILLING_URL] = (200, {"name": "x"})
        assert check_plan(plan(build=True))["status"] == "BLOCK" and google_http._kept is None


def test_a_token_google_does_not_take_is_dropped(rest):
    rest.says[PROJECT_URL] = no(401, "Request had invalid authentication credentials.")
    check_plan(plan())
    assert google_http._kept is None


@pytest.mark.parametrize("setting", ["[billing]\nquota_project = x", "[core]\nuniverse_domain = example.com", "[api_endpoint_overrides]\ncompute = https://x",
                                     "[context_aware]\nuse_client_certificate = true", "[proxy]\ntype = http"])
def test_settings_that_only_gcloud_follows_leave_the_questions_to_gcloud(rest, setting):
    rest.settings.write_text(setting, encoding="utf-8")
    check_plan(plan())
    assert rest.calls == [] and len(rest.gcloud.starts()) == 5
    rest.settings.unlink()  # And so do settings that can't be read.
    check_plan(plan())
    assert rest.calls == [] and len(rest.gcloud.starts()) == 5


def test_the_token_is_in_no_command_event_log_or_answer(rest, caplog):
    caplog.set_level(logging.DEBUG)
    rest.says[SERVICES_URL] = no(403, f"No, {TOKEN}")
    rest.says[BUDGETS_URL] = ValueError(TOKEN)
    heard = []
    with events.heard_by(heard.append):
        report = check_plan(plan())
    asked = google_http.ask(["services", "list", "--enabled", "--project=demo-project", "--quiet", "--format=json", "--limit=1000"], lambda: TOKEN)
    everywhere = repr((report, heard, asked, rest.gcloud.fake.commands, [url for url, _q, _h in rest.calls], [q for _u, q, _h in rest.calls]))
    assert TOKEN not in everywhere and TOKEN not in caplog.text and len(rest.calls) > 4


# --- the addresses ---


def test_only_fixed_google_hosts_over_https(rest, monkeypatch):
    seen = []

    def get(url, **how):
        seen.append(how)
        return httpx.Response(302, json={}, headers={"location": "https://elsewhere.example.com"})

    monkeypatch.setattr(httpx, "get", get)
    assert google_http._over_https(f"https://{PROJECT_URL}", {}, {})[0] == 302
    assert seen[0]["follow_redirects"] is False and seen[0]["verify"] is True and 0 < seen[0]["timeout"] <= 15
    for address in google_http.ADDRESSES.values():
        assert address.url.startswith("https://") and urlsplit(address.url).netloc.endswith(".googleapis.com") and "{" not in urlsplit(address.url).netloc
        assert address.docs.startswith("https://cloud.google.com/")


@pytest.mark.parametrize("command", [
    ["projects", "describe", "demo-project/../x", "--project=demo-project", "--quiet", "--format=json"],
    ["projects", "describe", "demo-project", "--project=Demo?x=1", "--quiet", "--format=json"],
    ["projects", "describe", "demo-project", "--project=demo-project", "--quiet", "--format=value(x)"],
    ["projects", "describe", "demo-project", "--project=demo-project", "--quiet", "--format=json", "--account=x"],
    ["compute", "regions", "describe", "..", "--project=demo-project", "--quiet", "--format=json"],
    ["projects", "delete", "demo-project", "--project=demo-project", "--quiet", "--format=json"],
    ["auth", "list", "--project=demo-project", "--quiet", "--format=json"],
])
def test_anything_odd_or_unknown_is_left_to_gcloud(rest, command):
    assert google_http.ask(command, lambda: TOKEN) is None and rest.calls == []


# --- is it there? ---

THERE = {
    "bucket": "storage.googleapis.com/storage/v1/b/old-one", "topic": "pubsub.googleapis.com/v1/projects/demo-project/topics/old-one",
    "subscription": "pubsub.googleapis.com/v1/projects/demo-project/subscriptions/old-one",
    "secret": "secretmanager.googleapis.com/v1/projects/demo-project/secrets/old-one",
    "account": "iam.googleapis.com/v1/projects/demo-project/serviceAccounts/old-one%40demo-project.iam.gserviceaccount.com",
    "sql": "sqladmin.googleapis.com/v1/projects/demo-project/instances/old-one",
    "database": "firestore.googleapis.com/v1/projects/demo-project/databases/old-one",
    "network": f"{COMPUTE}/global/networks/old-one", "firewall": f"{COMPUTE}/global/firewalls/old-one",
    "sink": "logging.googleapis.com/v2/projects/demo-project/sinks/old-one",
    "vm": f"{COMPUTE}/aggregated/instances", "web": "run.googleapis.com/apis/serving.knative.dev/v1/namespaces/demo-project/services",
}


def look(kind):
    with checks.asking() as questions:
        return existing.look(kind, "old-one", "demo-project", questions)


@pytest.mark.parametrize("kind", existing._KINDS)
def test_whether_a_piece_is_there_is_told_apart_from_not_allowed(rest, kind):
    url, listed = THERE[kind], kind in ("vm", "web")
    rows = {"vm": lambda *names: {"items": {"zones/a": {"warning": {}}, "zones/b": {"instances": [{"name": n} for n in names]}}},
            "web": lambda *names: {"items": [{"metadata": {"name": n}} for n in names]}}.get(kind)
    gone = "The resource 'projects/demo-project/global/x/old-one' was not found" if COMPUTE in url else "It was not found."
    rest.says[url] = (200, rows("other", "old-one") if listed else {"name": "old-one"})
    assert look(kind) is True
    rest.says[url] = (200, rows("old-one-2")) if listed else no(404, gone)
    assert look(kind) is False
    rest.says[url] = no(403, DENIED)
    assert look(kind) is None
    assert rest.gcloud.starts() == ["auth print-access-token"]
    broken = RunResult([], 1, "", "ERROR: gcloud crashed")
    rest.gcloud.fake.on("gcloud", returncode=broken.returncode, stderr=broken.stderr)
    for unclear in (httpx.ConnectError("no"), (404, {}), (200, {**(rows() if listed else {}), "unreachable": ["us-central1"]})):
        rest.says[url] = unclear
        assert look(kind) is None


def test_a_missing_project_is_not_a_missing_piece(rest):
    rest.says[THERE["network"]] = no(404, "The resource 'projects/demo-project' was not found")
    rest.says[THERE["topic"]] = no(404, "Requested project not found or user does not have access to it")
    assert look("network") is None and look("topic") is None


def test_the_names_and_the_check_of_one_message_share_one_token(rest):
    rest.says[THERE["topic"]] = (200, {"name": "x"})
    step = {"id": "s1", "action": "pubsub.delete_topic", "params": {"topic": "old-one"}}
    assert existing.missing(Plan.model_validate(plan(step)), []) == (None, [])
    check_plan(plan(step))
    assert rest.gcloud.starts() == ["auth print-access-token"]


def test_a_code_google_just_took_is_not_tried_out_again_before_the_first_step(rest):
    with google_code.holding(ALPHA, "demo-project"):
        check_plan(plan())
        google_code.try_out()
    assert rest.gcloud.starts() == []


def test_gcloud_keeps_the_token_out_of_its_own_log_file(rest, monkeypatch):
    """gcloud writes what it prints to <settings>/logs, and this prints a working login."""
    monkeypatch.setenv("KEPT_FOR_GCLOUD", "yes")
    assert google_http.own_token("demo-project") == TOKEN
    env = next(call["env"] for call in rest.gcloud.fake.calls if "print-access-token" in call["args"])
    assert env["CLOUDSDK_CORE_DISABLE_FILE_LOGGING"] == "1" and env["KEPT_FOR_GCLOUD"] == "yes"


def test_a_token_dropped_while_it_is_being_read_is_no_crash(rest, monkeypatch):
    google_http.own_token("demo-project")
    now = google_http._now
    monkeypatch.setattr(google_http, "_now", lambda: (google_http.forget(), now())[1])
    assert google_http.own_token("demo-project") == TOKEN
