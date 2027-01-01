"""Every yes runs its own commands. Nothing is remembered from an earlier run or another chat."""

from __future__ import annotations

import json

import pytest

from orchestrator_core.plan import Plan
from orchestrator_core.registry import discover
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.orchestrator.tests.test_consent import BUCKET, PROJECT, Chat, plan, step
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.worker_hub_agent import execute_plan as worker

ZONE = "us-central1-b"
VM = step("compute.create_vm", instance="demo-vm", zone=ZONE)
DB = step("firestore.create_db", database="demo-db")
NOT_FOUND = {"returncode": 1, "stderr": "NOT_FOUND: 404 not found, it does not exist"}

# name: (create step, delete step, words that agree to the create, gcloud command group, name in commands)
KINDS = {
    "bucket": (BUCKET, step("storage.delete_bucket", bucket="demo-photos"), "yes", ("storage", "buckets"), "gs://demo-photos"),
    "vm": (VM, step("compute.delete_vm", instance="demo-vm", zone=ZONE), "yes, I accept the cost", ("compute", "instances"), "demo-vm"),
    "database": (DB, step("firestore.delete_db", database="demo-db"), "yes", ("firestore", "databases"), "--database=demo-db"),
}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    discover()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", PROJECT)
    monkeypatch.setenv("NAME_PREFIX", "demo")
    for name in ("GOOGLE_CLOUD_LOCATION", "ALLOWED_PROJECTS", "DRY_RUN"):
        monkeypatch.delenv(name, raising=False)


class Cloud:
    """A fake project that remembers which pieces exist between turns."""

    def __init__(self):
        self.there: set[str] = set()
        self.broken: set[str] = set()  # Pieces whose create command fails.

    def rules(self, fake) -> None:
        for kind, (_create, _delete, _yes, group, _name) in KINDS.items():
            on = ("gcloud", *group)
            if kind in self.there:
                fake.on(*on, "describe", stdout='{"name": "it"}')
                fake.on(*on, "create", returncode=1, stderr="HTTPError 409: you already own this bucket. already exists")
                if kind == "bucket":
                    fake.on(*on, "list", stdout=json.dumps([{"name": "demo-photos"}]))
            else:
                fake.on(*on, "describe", **NOT_FOUND)
                fake.on(*on, "delete", **NOT_FOUND)
            if kind in self.broken:
                fake.on(*on, "create", returncode=1, stderr="permission denied")

    def turn(self, chat: Chat, payload: dict, words: str) -> tuple[list[tuple[str, str]], list[str]]:
        """One plan and one yes. Returns the create and delete commands, and the statuses."""
        chat.cloud_rules = self.rules
        chat.say("photos, a vm and a database", payload)
        before = len(chat.changes)
        chat.say(words)
        ran = []
        for command in chat.changes[before:]:
            for kind, (_create, _delete, _yes, group, name) in KINDS.items():
                if tuple(command[1:3]) == group and name in command and command[3] in ("create", "delete"):
                    ran.append((command[3], kind))
                    if command[3] == "delete":
                        self.there.discard(kind)
                    elif kind not in self.broken:
                        self.there.add(kind)
        return ran, [r["status"] for r in chat.state[sess.WORKER_RESULTS]]


@pytest.mark.parametrize("kind", KINDS)
def test_create_delete_create_delete_runs_a_command_each_time(kind):
    create, delete, yes, *_ = KINDS[kind]
    cloud, chat = Cloud(), Chat()
    # gcloud does not wait for a Firestore delete, and here the database still shows right after it.
    done = "updated" if kind == "database" else "deleted"
    for _ in range(2):
        assert cloud.turn(chat, plan(create), yes) == ([("create", kind)], ["created"])
        assert cloud.there == {kind}
        assert cloud.turn(chat, plan(delete), "I approve s1") == ([("delete", kind)], [done])
        assert cloud.there == set()


@pytest.mark.parametrize("kind", KINDS)
def test_a_second_chat_with_the_same_plan_looks_for_itself(kind):
    create, _delete, yes, *_ = KINDS[kind]
    cloud, first, second = Cloud(), Chat(), Chat()
    assert cloud.turn(first, plan(create), yes)[1] == ["created"]
    assert cloud.turn(second, plan(create), yes)[1] == ["exists_owned"]
    cloud.there.clear()  # Someone removed it in the console.
    assert cloud.turn(second, plan(create), yes) == ([("create", kind)], ["created"])


def test_a_run_that_stopped_halfway_finds_the_finished_piece():
    cloud, chat = Cloud(), Chat()
    both = plan(BUCKET, {**DB, "id": "s2"})
    cloud.broken = {"database"}
    assert cloud.turn(chat, both, "yes")[1] == ["created", "failed"]
    cloud.broken = set()
    ran, statuses = cloud.turn(chat, both, "yes")
    assert statuses == ["exists_owned", "created"]
    assert ("create", "database") in ran


@pytest.mark.parametrize("kind", KINDS)
def test_deleting_something_that_is_gone_does_not_say_deleted(kind):
    _create, delete, *_ = KINDS[kind]
    cloud = Cloud()
    cloud.there.add(kind)
    chat = Chat(cloud.rules)
    chat.say(f"remove my {kind}", plan(delete))
    cloud.there.clear()  # Someone removed it before the yes.
    chat.say("I approve s1")
    assert [r["status"] for r in chat.state[sess.WORKER_RESULTS]] == ["ok"]
    assert "absent" in chat.state[sess.WORKER_RESULTS][0]["message"]


def test_the_worker_keeps_nothing_between_runs():
    def containers() -> dict[str, str]:
        return {k: repr(v) for k, v in vars(worker).items() if isinstance(v, (dict, list, set)) and k != "__builtins__"}

    before = containers()
    body = Plan(project=PROJECT, region="us-central1", name_prefix="demo", create_resources=True, steps=[BUCKET])
    with fake_runner():
        assert worker.execute_plan(body)["executed"] is True
    assert containers() == before
