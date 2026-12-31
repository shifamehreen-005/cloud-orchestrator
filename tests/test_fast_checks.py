"""The checks of a plan are quick and still just as strict, and what one visitor's checks said reaches nobody else."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from cloud_orchestrator.agents.guard_agent import guard
from cloud_orchestrator.agents.guard_agent.tools.check import check_plan
from orchestrator_core import checks, events, google_code, runner
from orchestrator_core.registry import discover
from orchestrator_core.runner import RunResult
from orchestrator_core.testing import FakeRunner
from test_google_code import ALPHA, BETA, CODES, PROJECTS, TwoClouds, cloud, say, two  # noqa: F401 - fixtures
from test_web_ui import _happy_cloud

START_S = 0.2  # How long one start of the fake gcloud takes here.
BUCKET = {"id": "s1", "action": "storage.create_bucket", "params": {"bucket": "demo-photos"}}
VM = {"id": "s2", "action": "compute.create_vm", "params": {"instance": "demo-vm", "zone": "us-central1-a"}}
NETWORK = {"id": "s3", "action": "vpc.create_network", "params": {"network": "demo-net"}}


def plan(*steps, project="demo-project", build=False):
    return {"project": project, "region": "us-central1", "create_resources": build, "steps": list(steps or [BUCKET])}


class SlowCloud:
    """A Google where every start of gcloud takes a while. Counts the starts, and how many run at once."""

    def __init__(self, wait=0.0):
        self.fake, self.wait = FakeRunner(), wait
        _happy_cloud(self.fake)
        self.fake.on("gcloud", "compute", "machine-types", "describe", stdout='{"guestCpus": 2}')
        quotas = [{"metric": m, "limit": 24, "usage": 1} for m in ("CPUS", "INSTANCES", "NETWORKS", "CPUS_ALL_REGIONS")]
        for what in ("regions", "project-info"):
            self.fake.on("gcloud", "compute", what, "describe", stdout=json.dumps({"quotas": quotas}))
        self.raises = ()
        self.now = self.most = 0
        self._lock = threading.Lock()

    def __call__(self, args, stdin, timeout, env):
        with self._lock:
            self.now += 1
            self.most = max(self.most, self.now)
        try:
            time.sleep(self.wait)
            if self.raises and tuple(args[1:1 + len(self.raises)]) == self.raises:
                raise subprocess.TimeoutExpired(args, timeout)
            return self.fake(args, stdin, timeout, env)
        finally:
            with self._lock:
                self.now -= 1

    def starts(self):
        """What was started since the last time this was asked."""
        said = [" ".join(word for word in args[1:4] if not word.startswith("--")) for args in self.fake.commands]
        self.fake.calls.clear()
        return said


@pytest.fixture
def slow(monkeypatch):
    discover()
    for name in ("ALLOWED_PROJECTS", "NAME_PREFIX", "GOOGLE_CLOUD_PROJECT", "PUBLIC"):
        monkeypatch.delenv(name, raising=False)
    made = SlowCloud()
    runner.set_backend(made)
    yield made
    runner.set_backend(None)


# --- fewer waits ---


@pytest.mark.parametrize("steps, starts, rounds", [([BUCKET], 5, 2), ([BUCKET, VM, NETWORK], 8, 3)])
def test_the_checks_run_side_by_side_four_at_most(slow, steps, starts, rounds):
    slow.wait = START_S
    began = time.monotonic()
    assert check_plan(plan(*steps))["status"] == "WARN"
    took = time.monotonic() - began
    assert len(slow.starts()) == starts and slow.most == 4
    assert took < (rounds + 0.9) * START_S < starts * START_S


def test_each_question_is_asked_once_for_a_plan(slow):
    twins = [{**VM, "id": f"s{n}", "params": {**VM["params"], "instance": f"demo-vm{n}"}} for n in (1, 2, 3)]
    check_plan(plan(*twins, NETWORK))
    started = slow.starts()
    assert len(started) == len(set(started)) == 8


def test_the_next_plan_does_not_ask_again_for_five_minutes(slow, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(checks, "_now", lambda: now[0])
    with checks.using(checks.Known()), google_code.holding(ALPHA, "alpha-project"):
        first = check_plan(plan(project="alpha-project"))
        assert len(slow.starts()) == 4
        now[0] += checks.KEEP_S - 1
        assert check_plan(plan(project="alpha-project")) == first
        assert slow.starts() == []
        now[0] += 2  # The time counts from the first answer, not from the last use.
        check_plan(plan(project="alpha-project"))
        assert len(slow.starts()) == 4


def test_limits_are_never_kept(slow):
    with checks.using(checks.Known()), google_code.holding(ALPHA, "alpha-project"):
        check_plan(plan(VM, project="alpha-project"))
        slow.starts()
        check_plan(plan(VM, project="alpha-project"))
        assert {word.split()[0] for word in slow.starts()} == {"compute"}


def test_on_your_own_computer_the_login_is_asked_each_time_and_another_one_starts_over(slow):
    with checks.using(checks.Known()):
        check_plan(plan())
        slow.starts()
        check_plan(plan())
        assert slow.starts() == ["auth list"]
        slow.fake.on("gcloud", "auth", "list", stdout='[{"account": "other@example.com"}]')
        check_plan(plan())
        assert len(slow.starts()) == 5


def test_without_a_visitor_nothing_is_kept(slow):
    check_plan(plan())
    slow.starts()
    check_plan(plan())
    assert len(slow.starts()) == 5


# --- just as strict ---


def test_another_code_or_another_project_starts_over(slow):
    known = checks.Known()
    for code, project in ((ALPHA, "alpha-project"), (BETA, "alpha-project"), (BETA, "beta-project"), (ALPHA, "alpha-project")):
        with checks.using(known), google_code.holding(code, project):
            check_plan(plan(project=project))
        assert len(slow.starts()) == 4, project
        assert code not in repr(vars(known))


NO = "ERROR: (gcloud.x) PERMISSION_DENIED: no"
RULES = {
    "login": (("auth", "list"), {"stdout": "[]"}),
    "project gone": (("projects", "describe"), {"returncode": 1, "stderr": "NOT_FOUND"}),
    "project not allowed": (("projects", "describe"), {"returncode": 1, "stderr": NO}),
    "project off": (("projects", "describe"), {"stdout": '{"lifecycleState": "DELETE_REQUESTED"}'}),
    "project not json": (("projects", "describe"), {"stdout": "oops"}),
    "billing off": (("billing", "projects", "describe"), {"stdout": '{"billingEnabled": false}'}),
    "billing broken": (("billing", "projects", "describe"), {"returncode": 1, "stderr": "ERROR: gcloud crashed"}),
    "budget used up": (("billing", "budgets", "list"), {"stdout": '[{"displayName": "b", "amount": {"specifiedAmount": {"units": "5"}}, "amountSpent": {"units": "6"}}]'}),
    "limit reached": (("compute", "regions", "describe"), {"stdout": '{"quotas": [{"metric": "INSTANCES", "limit": 1, "usage": 1}]}'}),
}


@pytest.mark.parametrize("rule", RULES)
def test_every_rule_still_blocks_and_nothing_kept_can_clear_a_build(slow, rule):
    """All was fine a moment ago. The check after the yes asks Google again."""
    with checks.using(checks.Known()):
        assert check_plan(plan(BUCKET, VM))["status"] == "WARN"
        words, answer = RULES[rule]
        slow.fake.on("gcloud", *words, **answer)
        assert check_plan(plan(BUCKET, VM, build=True))["status"] == "BLOCK"
        slow.starts()
        assert check_plan(plan(BUCKET, VM))["status"] == "BLOCK"  # And what was kept is gone.


def test_a_blocked_plan_keeps_nothing_so_a_repair_counts_at_once(slow):
    with checks.using(checks.Known()):
        slow.fake.on("gcloud", "billing", "projects", "describe", stdout='{"billingEnabled": false}')
        assert check_plan(plan())["status"] == "BLOCK"
        _happy_cloud(slow.fake)
        assert check_plan(plan())["status"] == "WARN"


def test_an_answer_that_failed_is_asked_again(slow):
    with checks.using(checks.Known()):
        slow.fake.on("gcloud", "billing", "budgets", "list", returncode=1, stderr=NO)
        assert any("Could not list budgets" in r for r in check_plan(plan())["reasons"])
        slow.starts()
        check_plan(plan())
        assert slow.starts() == ["auth list", "billing budgets list"]


@pytest.mark.parametrize("words", [("auth", "list"), ("projects", "describe"), ("billing", "projects"), ("billing", "budgets"), ("services", "list"), ("compute", "regions")])
def test_a_check_that_never_answers_gives_no_verdict(slow, words):
    slow.raises = words
    state = {"planned_plan": plan(BUCKET, VM), "plan_hash": "x"}
    assert guard.check_session_plan(SimpleNamespace(state=state))["status"] == "ERROR"


def test_a_busy_google_is_asked_twice_more_for_the_services_too(slow, monkeypatch):
    monkeypatch.setattr("orchestrator_core.busy.WAITS", (0.0, 0.0))
    slow.fake.on("gcloud", "services", "list", returncode=1, stderr="HTTPError 503: The service is currently unavailable.")
    assert any("Could not list enabled APIs" in r for r in check_plan(plan())["reasons"])
    assert slow.starts().count("services list") == 3


# --- two visitors ---


def test_two_visitors_at_once_never_swap_codes_or_answers(two, cloud):
    """Both checks are in the middle at the same moment, each on threads of their own."""
    both, met = threading.Barrier(2), set()

    def meet(args):
        if args[1:4] == ["billing", "projects", "describe"]:
            met.add(args[4])
            both.wait(20)

    cloud.before = meet
    shown: dict = {}
    turns = [threading.Thread(target=lambda who=who, page=page: shown.update({who: say(page, f"{who} wants news").json()})) for who, page in zip(CODES, two)]
    for turn in turns:
        turn.start()
    for turn in turns:
        turn.join(60)
    assert met == set(PROJECTS.values())
    for who in CODES:
        assert shown[who]["plan_id"] and shown[who]["project"] == PROJECTS[who]
    used = {(env["CLOUDSDK_AUTH_ACCESS_TOKEN"], word) for args, env in cloud.calls for word in args if word.startswith("--project=")}
    assert used == {(ALPHA, "--project=alpha-project"), (BETA, "--project=beta-project")}
    assert not [thread for thread in threading.enumerate() if thread.name.startswith("check")]


def test_a_visitor_never_gets_what_another_ones_check_said(two, cloud):
    """Even with the same code and the same project."""
    alpha, beta = two
    say(alpha, "alpha wants news")
    first = len(cloud.calls)
    say(alpha, "alpha wants news again")
    assert len(cloud.calls) == first
    beta.headers.update({"X-Gcp-Token": ALPHA, "X-Gcp-Project": "alpha-project"})
    say(beta, "alpha wants news")
    assert len(cloud.calls) == 2 * first
    alpha.post("/api/session/reset")
    say(alpha, "alpha wants news")
    assert len(cloud.calls) == 3 * first


def test_a_thread_gets_the_code_for_its_question_only_and_none_after(cloud):
    seen = []
    cloud.before = lambda args: seen.append((threading.current_thread().name, google_code.is_here()))
    ask = ["projects", "describe", "alpha-project", "--project=alpha-project"]
    with checks.asking() as questions:
        with google_code.holding(ALPHA, "alpha-project"):
            assert questions.ask(ask).ok
        assert seen[0][0].startswith("check") and seen[0][1]
        left = questions._pool.submit(google_code._held.get).result()
        assert left is None  # The same thread, after its question.


# --- never a silent wait ---


def test_a_slow_check_says_what_it_does_at_once_and_goes_on_saying_it(slow, monkeypatch):
    monkeypatch.setattr(events, "EVERY_S", 0.05)
    slow.wait = START_S
    heard, others = [], []
    with events.heard_by(others.append):
        pass
    began = time.time()
    with events.heard_by(heard.append):
        check_plan(plan())
    assert heard[0].agent == "guard" and heard[0].message == "Checking your project" and heard[0].ts - began < 1
    assert len(heard) >= 4 and any("budget" in e.message for e in heard) and others == []
    times = [e.ts for e in heard]
    assert max(b - a for a, b in zip(times, times[1:])) < START_S
    assert events.EVERY_S < 5
    quiet = len(heard)
    time.sleep(0.15)
    assert len(heard) == quiet


def test_waiting_for_gemini_is_not_silent(slow, monkeypatch):
    from cloud_orchestrator.agents.planner_agent.planner import plan_turn

    monkeypatch.setattr(events, "EVERY_S", 0.05)
    heard = []

    def gemini(_prompt):
        time.sleep(0.2)
        return json.dumps({"kind": "plan", "project": "demo-project", "steps": [BUCKET]})

    with events.heard_by(heard.append):
        plan_turn("a bucket", {}, gemini)
    said = [e.message for e in heard if e.agent == "planner"]
    assert said[0] == "Working out your plan" and len(said) >= 3


def test_a_long_build_step_is_not_silent(slow, monkeypatch):
    from cloud_orchestrator.agents.worker_hub_agent.execute_plan import execute_plan

    monkeypatch.setattr(events, "EVERY_S", 0.05)
    slow.wait = 0.12
    heard = []
    monkeypatch.delenv("DRY_RUN", raising=False)
    with events.heard_by(heard.append):
        execute_plan(plan({"id": "s1", "action": "pubsub.create_topic", "params": {"topic": "demo-news"}}, build=True))
    said = [e.message for e in heard if e.kind == "info" and e.agent == "worker"]
    assert said[0] == "Turning on the Google services you need"
    assert any(text.startswith("Still working on it: Message topic") for text in said)


def test_the_connect_step_says_when_google_is_busy(slow, monkeypatch):
    monkeypatch.setattr("orchestrator_core.busy.WAITS", (0.0, 0.0))
    slow.fake.on("gcloud", "projects", "list", returncode=1, stderr="HTTPError 429: Quota exceeded")
    with google_code.holding(ALPHA, "alpha-project"):
        assert google_code.check()["message"] == "Google is busy. Try again in a minute."
    assert slow.starts() == ["projects list"] * 3


# --- things that are already there ---

DELETES = [{"id": f"s{n}", "action": "secret_manager.delete_secret", "params": {"secret_id": f"old{n}-login"}} for n in range(1, 5)]


def look_up(project="alpha-project", code=ALPHA, steps=DELETES):
    from cloud_orchestrator.agents.planner_agent import existing
    from orchestrator_core.plan import Plan

    with google_code.holding(code, project):
        gone, unsure = existing.missing(Plan.model_validate(plan(*steps, project=project)), [])
    return gone and gone.name, unsure


def test_names_are_looked_up_side_by_side_with_the_visitors_own_code(cloud):
    together = threading.Barrier(4)  # Breaks when they come one after the other.
    cloud.before = lambda _args: together.wait(20)
    cloud.fake.on("gcloud", "secrets", "describe", stdout="{}")
    assert look_up() == (None, [])
    assert {env["CLOUDSDK_AUTH_ACCESS_TOKEN"] for _args, env in cloud.calls} == {ALPHA}
    assert {word for args, _env in cloud.calls for word in args if word.startswith("--project=")} == {"--project=alpha-project"}


def test_whether_a_piece_is_there_is_asked_every_time(slow):
    slow.fake.on("gcloud", "secrets", "describe", stdout="{}")
    with checks.using(checks.Known()):
        assert look_up() == (None, [])
        slow.fake.on("gcloud", "secrets", "describe", "old2-login", returncode=1, stderr="ERROR: (gcloud.secrets.describe) NOT_FOUND: Secret [x] not found.")
        assert look_up()[0] == "old2-login"


def test_a_look_that_breaks_off_is_unsure_and_never_gone(slow):
    slow.raises = ("secrets", "describe")
    assert look_up() == (None, [f"old{n}-login" for n in range(1, 5)])


def test_online_another_project_is_never_looked_at(cloud, monkeypatch):
    monkeypatch.setenv("PUBLIC", "1")
    monkeypatch.setenv("ALLOWED_PROJECTS", "servers-project")
    from cloud_orchestrator.agents.planner_agent import existing
    from orchestrator_core.plan import Plan

    with google_code.holding(ALPHA, "alpha-project"):
        for project in ("servers-project", "beta-project"):
            assert existing.missing(Plan.model_validate(plan(*DELETES, project=project)), []) == (None, [])
    assert cloud.calls == []
