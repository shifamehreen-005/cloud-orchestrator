"""Conversation tests that drive the real ADK runner with a fake LLM."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from orchestrator_core.registry import discover
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.adk_runtime import make_runner, run_chat_turn
from cloud_orchestrator.agents.orchestrator.agent import build_workflow
from cloud_orchestrator.agents.planner_agent import session as sess
from cloud_orchestrator.agents.worker_hub_agent.execute_plan import reset_execution_state
from cloud_orchestrator.fake_llm import install_fake_llm, set_planner_script

PROJECT = "demo-project"
PREFIX = "dorm"
PASSWORD = "DummyPass-123"
REGION = "us-central1"

DORM_FIRST = (
    "I run a dorm lost-and-found. Please set up the Google Cloud backend in "
    f"project {PROJECT} so students can upload photos of found items, keep a "
    "record of each item, notify whoever is listening for new finds, give "
    "the app its own account, store the database password safely, and give "
    "me a page to see if it is working."
)
DORM_ANSWERS = (
    f"Project {PROJECT}, region {REGION}, prefix {PREFIX}, password {PASSWORD}. "
    "Yes, create them."
)
DORM_STEPS = [
    {"id": "s1", "action": "storage.create_bucket", "params": {"bucket": f"{PREFIX}-photos", "location": REGION}, "depends_on": []},
    {"id": "s2", "action": "pubsub.create_topic", "params": {"topic": f"{PREFIX}-found"}, "depends_on": []},
    {"id": "s3", "action": "pubsub.create_subscription", "params": {"subscription": f"{PREFIX}-found-sub", "topic": f"{PREFIX}-found"}, "depends_on": ["s2"]},
    {"id": "s4", "action": "firestore.create_db", "params": {"database": f"{PREFIX}-items", "location": REGION}, "depends_on": []},
    {"id": "s5", "action": "iam.create_sa", "params": {"account_id": f"{PREFIX}-app", "display_name": "Dorm app"}, "depends_on": []},
    {
        "id": "s6",
        "action": "iam.grant_role",
        "params": {
            "member": f"serviceAccount:{PREFIX}-app@{PROJECT}.iam.gserviceaccount.com",
            "role": "roles/datastore.user",
        },
        "depends_on": ["s5"],
    },
    {"id": "s7", "action": "secret_manager.create_secret", "params": {"secret_id": f"{PREFIX}-db-password", "value": PASSWORD}, "depends_on": []},
    {
        "id": "s8",
        "action": "monitoring.create_dashboard",
        "params": {
            "display_name": f"{PREFIX}-status",
            "bucket": f"{PREFIX}-photos",
            "topic": f"{PREFIX}-found",
            "firestore_database": f"{PREFIX}-items",
        },
        "depends_on": ["s1", "s2", "s4"],
    },
]


def _plan(**extra: Any) -> dict[str, Any]:
    payload = {
        "project": PROJECT,
        "region": REGION,
        "name_prefix": PREFIX,
        "create_resources": False,
        "steps": [],
        "questions": [],
        "approved": [],
        "reply": "Plan ready.",
        "language": "en",
    }
    payload.update(extra)
    return payload


def _happy_cloud(fr) -> None:
    fr.on("gcloud", "auth", "list", stdout=json.dumps([{"account": "user@example.com", "status": "ACTIVE"}]))
    fr.on(
        "gcloud",
        "projects",
        "describe",
        stdout=json.dumps({"projectId": PROJECT, "projectNumber": "123456789012", "lifecycleState": "ACTIVE"}),
    )
    fr.on(
        "gcloud",
        "billing",
        "projects",
        "describe",
        stdout=json.dumps(
            {
                "projectId": PROJECT,
                "billingEnabled": True,
                "billingAccountName": "billingAccounts/ABC123-DEF456-789ABC",
            }
        ),
    )
    fr.on("gcloud", "billing", "budgets", "list", stdout="[]")
    fr.on("gcloud", "services", "list", stdout="[]")
    fr.on("gcloud", "firestore", "databases", "describe", returncode=1, stderr="NOT_FOUND: database does not exist")
    fr.on("gcloud", "iam", "service-accounts", "list", stdout="[]")
    fr.on("gcloud", "projects", "get-iam-policy", stdout="{}")
    fr.on("gcloud", "secrets", "describe", returncode=1, stderr="NOT_FOUND: secret was not found")
    fr.on("gcloud", "monitoring", "dashboards", "list", stdout="[]")
    fr.on(
        "gcloud",
        "pubsub",
        "topics",
        "describe",
        stdout=json.dumps({"name": f"projects/{PROJECT}/topics/{PREFIX}-found"}),
    )


def _assert_user_voice(text: str) -> None:
    lowered = text.lower()
    assert text.strip()
    assert PASSWORD not in text
    assert "planner_agent" not in lowered
    assert "guard_agent" not in lowered
    assert "worker_hub" not in lowered
    assert "needs_clarification" not in lowered
    assert '{"' not in text
    assert "tool_calls" not in lowered
    for banned in ("planner:", "guard:", "worker:", "the planner", "the guard", "the worker"):
        assert banned not in lowered


class AdkSession:
    def __init__(self) -> None:
        self.runner = make_runner(build_workflow(), "cloud-orchestrator-test")
        self.session_id = ""
        self.pending = None

    async def start(self) -> None:
        session = await self.runner.session_service.create_session(
            app_name="cloud-orchestrator-test",
            user_id="tester",
        )
        self.session_id = session.id

    async def send(self, text: str) -> str:
        reply, self.pending = await run_chat_turn(
            self.runner,
            user_id="tester",
            session_id=self.session_id,
            text=text,
            pending=self.pending,
        )
        return reply

    async def state(self) -> dict[str, Any]:
        session = await self.runner.session_service.get_session(
            app_name="cloud-orchestrator-test",
            user_id="tester",
            session_id=self.session_id,
        )
        return dict(session.state or {})


def _run(coro):
    return asyncio.run(coro)


def _prepare(monkeypatch, replies: list[Any]) -> None:
    discover()
    reset_execution_state()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", PROJECT)
    monkeypatch.setenv("FAKE_LLM", "1")
    monkeypatch.delenv("NAME_PREFIX", raising=False)
    monkeypatch.delenv("ALLOWED_PROJECTS", raising=False)
    monkeypatch.delenv("DRY_RUN", raising=False)
    install_fake_llm(replies)


def test_dorm_flow_questions_then_yes_creates_eight(monkeypatch):
    _prepare(
        monkeypatch,
        [
            _plan(
                region="",
                name_prefix="",
                questions=[
                    "Which region should I use?",
                    "What name prefix should I use?",
                    "What password should I store?",
                ],
                reply="I need the region, prefix, and password.",
            ),
            _plan(create_resources=True, steps=DORM_STEPS, reply="Creating the dorm backend."),
        ],
    )

    async def go():
        chat = AdkSession()
        await chat.start()
        first = await chat.send(DORM_FIRST)
        second = await chat.send(DORM_ANSWERS)
        return first, second, await chat.state()

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        first, second, state = _run(go())
    _assert_user_voice(first)
    _assert_user_voice(second)
    assert "region" not in first.lower()
    assert "prefix" not in first.lower()
    assert "password" in first.lower()
    assert "### Results" in second
    assert f"{PREFIX}-photos" in second
    assert state.get(sess.WORKER_SUMMARY, {}).get("success") is True
    assert len(state.get(sess.WORKER_RESULTS) or []) == 8


def test_also_add_a_subscription(monkeypatch):
    topic = {"id": "s1", "action": "pubsub.create_topic", "params": {"topic": "events"}, "depends_on": []}
    sub = {
        "id": "s2",
        "action": "pubsub.create_subscription",
        "params": {"topic": "events", "subscription": "events-sub"},
        "depends_on": ["s1"],
    }
    _prepare(
        monkeypatch,
        [
            _plan(name_prefix="", region="", create_resources=True, steps=[topic], reply="Created the topic."),
            _plan(name_prefix="", region="", create_resources=True, steps=[topic, sub], reply="Added the subscription."),
        ],
    )

    async def go():
        chat = AdkSession()
        await chat.start()
        first = await chat.send("Create a Pub/Sub topic called events.")
        second = await chat.send("also add a subscription")
        return first, second

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        first, second = _run(go())
    _assert_user_voice(first)
    _assert_user_voice(second)
    assert "events-sub" in second


def test_plan_only_then_create_it_now(monkeypatch):
    steps = [{"id": "s1", "action": "pubsub.create_topic", "params": {"topic": "events"}, "depends_on": []}]
    _prepare(
        monkeypatch,
        [
            _plan(name_prefix="events", region="", steps=steps, reply="Plan ready."),
            _plan(name_prefix="events", region="", create_resources=False, steps=steps, reply="Creating now."),
        ],
    )

    async def go():
        chat = AdkSession()
        await chat.start()
        first = await chat.send("Plan a Pub/Sub topic called events. Diagram only.")
        second = await chat.send("create it now")
        return first, second, await chat.state()

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        first, second, state = _run(go())
    _assert_user_voice(first)
    _assert_user_voice(second)
    assert "### Plan" in first
    assert state.get(sess.CREATE_RESOURCES) is True
    assert "### Results" in second


def test_answers_spread_over_four_messages(monkeypatch):
    _prepare(
        monkeypatch,
        [
            _plan(region="", name_prefix="", questions=["Which region should I use?", "What name prefix should I use?", "What password should I store?"]),
            _plan(region="", name_prefix="", questions=["Which region should I use?", "What name prefix should I use?", "What password should I store?"]),
            _plan(region="", name_prefix="", questions=["What name prefix should I use?", "What password should I store?"]),
            _plan(region="", name_prefix="", questions=["What password should I store?"]),
            _plan(steps=DORM_STEPS, reply="Plan ready."),
        ],
    )

    async def go():
        chat = AdkSession()
        await chat.start()
        replies = [
            await chat.send("Build a dorm lost-and-found with a live list of records and a password."),
            await chat.send("us-central1"),
            await chat.send("prefix dorm"),
            await chat.send(f"password {PASSWORD}"),
            await chat.send("just show the plan"),
        ]
        return replies

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        replies = _run(go())
    for text in replies:
        _assert_user_voice(text)
    assert "which region" not in replies[1].lower()
    assert "### Plan" in replies[-1]
    assert PASSWORD not in replies[-1]


def test_change_of_mind(monkeypatch):
    bucket = {"id": "s1", "action": "storage.create_bucket", "params": {"bucket": "dorm-photos", "location": REGION}, "depends_on": []}
    topic = {"id": "s1", "action": "pubsub.create_topic", "params": {"topic": "dorm-found"}, "depends_on": []}
    _prepare(
        monkeypatch,
        [
            _plan(steps=[bucket], reply="Bucket plan."),
            _plan(steps=[topic], reply="Changed to a topic."),
        ],
    )

    async def go():
        chat = AdkSession()
        await chat.start()
        first = await chat.send("Plan a bucket called dorm-photos in us-central1.")
        second = await chat.send("Actually, skip the bucket and plan a Pub/Sub topic called dorm-found instead.")
        return first, second, await chat.state()

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        first, second, state = _run(go())
    _assert_user_voice(first)
    _assert_user_voice(second)
    assert "dorm-photos" in first
    assert "dorm-found" in second
    plan = state.get(sess.PLANNED_PLAN) or {}
    actions = [step.get("action") for step in plan.get("steps") or []]
    assert actions == ["pubsub.create_topic"]


def test_spanish_conversation(monkeypatch):
    topic = {"id": "s1", "action": "pubsub.create_topic", "params": {"topic": "hola"}, "depends_on": []}
    _prepare(
        monkeypatch,
        [
            _plan(name_prefix="", region="", create_resources=True, steps=[topic], reply="Listo.", language="es"),
        ],
    )

    async def go():
        chat = AdkSession()
        await chat.start()
        return await chat.send("Quiero crear un tema de Pub/Sub llamado hola en el proyecto, por favor.")

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        reply = _run(go())
    _assert_user_voice(reply)
    assert "hola" in reply
    assert "Resultados" in reply or "Progreso" in reply or "hola" in reply


def test_vm_approval_declined_and_approved(monkeypatch):
    vm = {"id": "s2", "action": "compute.create_vm", "params": {"instance": "demo-vm", "zone": "us-central1-a"}, "depends_on": []}
    _prepare(
        monkeypatch,
        [
            _plan(create_resources=True, steps=[vm], reply="VM plan."),
            _plan(create_resources=True, steps=[vm], reply="Still waiting."),
        ],
    )

    async def declined():
        chat = AdkSession()
        await chat.start()
        first = await chat.send("Create a VM named demo-vm in us-central1-a.")
        second = await chat.send("no")
        return first, second, await chat.state()

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        first, second, state = _run(declined())
    _assert_user_voice(first)
    _assert_user_voice(second)
    assert "approv" in first.lower() or "demo-vm" in first.lower()
    assert not (state.get(sess.WORKER_RESULTS) or [])
    assert not any(cmd[:3] == ["gcloud", "compute", "instances"] for cmd in cloud.commands)

    set_planner_script(
        [
            _plan(create_resources=True, steps=[vm], reply="VM plan."),
            _plan(create_resources=True, steps=[vm], approved=["s2"], reply="Approved."),
        ]
    )

    async def approved():
        chat = AdkSession()
        await chat.start()
        first = await chat.send("Create a VM named demo-vm in us-central1-a.")
        second = await chat.send("I approve s2")
        if "yes" not in second.lower() and "approv" in second.lower():
            second = await chat.send("yes")
        return first, second, await chat.state()

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        cloud.on("gcloud", "compute", "instances", "describe", returncode=1, stderr="NOT_FOUND")
        first, second, state = _run(approved())
    _assert_user_voice(first)
    _assert_user_voice(second)
    results = state.get(sess.WORKER_RESULTS) or []
    assert results
    assert "s2" in (state.get(sess.APPROVED) or []) or "compute.create_vm" in str(state.get(sess.APPROVED))


def test_tool_confirmation_decline_and_approve(monkeypatch):
    from google.adk.agents import BaseAgent
    from google.adk.events.event import Event

    from cloud_orchestrator.agents.guard_agent.guard import make_guard_agent
    from cloud_orchestrator.agents.worker_hub_agent.hub import make_worker_hub_agent

    vm = {"id": "s2", "action": "compute.create_vm", "params": {"instance": "demo-vm", "zone": "us-central1-a"}, "depends_on": []}
    _prepare(monkeypatch, [])

    class StubPlanner(BaseAgent):
        async def _run_async_impl(self, ctx):
            plan = {
                "project": PROJECT,
                "region": REGION,
                "name_prefix": "demo",
                "create_resources": True,
                "steps": [vm],
                "approved": [],
            }
            yield Event(
                author=self.name,
                invocation_id=ctx.invocation_id,
                state={
                    "plan_turn_id": ctx.invocation_id,
                    "create_resources": True,
                    "planned_plan": plan,
                    "planned_tool_calls": [vm],
                    "plan_hash": "h",
                    "approved": [],
                    "needs_clarification": False,
                    "reply_language": "en",
                },
            )

    async def run(answer: str):
        workflow = build_workflow(
            planner=StubPlanner(name="planner_agent"),
            guard=make_guard_agent(),
            worker=make_worker_hub_agent(),
            load_helpers=False,
        )
        runner = make_runner(workflow, "cloud-orchestrator-confirm")
        session = await runner.session_service.create_session(
            app_name="cloud-orchestrator-confirm",
            user_id="tester",
        )
        first, pending = await run_chat_turn(
            runner,
            user_id="tester",
            session_id=session.id,
            text="Create the VM.",
            pending=None,
        )
        second, _pending = await run_chat_turn(
            runner,
            user_id="tester",
            session_id=session.id,
            text=answer,
            pending=pending,
        )
        state = await runner.session_service.get_session(
            app_name="cloud-orchestrator-confirm",
            user_id="tester",
            session_id=session.id,
        )
        return first, second, dict(state.state or {}), pending

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        cloud.on("gcloud", "compute", "instances", "describe", returncode=1, stderr="NOT_FOUND")
        first, second, state, pending = _run(run("no"))
    assert pending
    _assert_user_voice(first)
    _assert_user_voice(second)
    assert "not approved" in second.lower() or "nothing was created" in second.lower()
    assert not (state.get(sess.WORKER_RESULTS) or [])

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        cloud.on("gcloud", "compute", "instances", "describe", returncode=1, stderr="NOT_FOUND")
        first, second, state, pending = _run(run("yes"))
    assert pending
    _assert_user_voice(first)
    _assert_user_voice(second)
    assert "s2" in (state.get(sess.APPROVED) or [])
    assert state.get(sess.WORKER_RESULTS)


def test_shell_characters_in_a_name(monkeypatch):
    bad = {"id": "s1", "action": "storage.create_bucket", "params": {"bucket": "dorm-photos;touch", "location": REGION}, "depends_on": []}
    _prepare(monkeypatch, [_plan(create_resources=True, steps=[bad], reply="Bucket plan.")])

    async def go():
        chat = AdkSession()
        await chat.start()
        return await chat.send("Create a bucket named dorm-photos;touch in us-central1.")

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        reply = _run(go())
    _assert_user_voice(reply)
    assert "invalid" in reply.lower() or "name" in reply.lower()
    assert not any("buckets" in cmd and "create" in cmd for cmd in cloud.commands)


def test_stranger_owned_bucket(monkeypatch):
    step = {"id": "s1", "action": "storage.create_bucket", "params": {"bucket": "cloud-samples-data", "location": REGION}, "depends_on": []}
    _prepare(
        monkeypatch,
        [_plan(name_prefix="", create_resources=True, steps=[step], reply="Creating the bucket.")],
    )

    async def go():
        chat = AdkSession()
        await chat.start()
        return await chat.send(
            "Create a Cloud Storage bucket named cloud-samples-data in us-central1."
        )

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        cloud.on(
            "gcloud",
            "storage",
            "buckets",
            "create",
            returncode=1,
            stderr="HTTPError 409: The requested bucket name is not available.",
        )
        cloud.on("gcloud", "storage", "buckets", "list", stdout="[]")
        reply = _run(go())
    _assert_user_voice(reply)
    assert "another project" in reply.lower() or "owned" in reply.lower() or "failed" in reply.lower()
    assert "already yours" not in reply.lower()


def test_missing_password_asks_and_never_invents(monkeypatch):
    invented = "GuessedPass-999"
    step = {
        "id": "s1",
        "action": "secret_manager.create_secret",
        "params": {"secret_id": "dorm-db-password", "value": invented},
        "depends_on": [],
    }
    _prepare(
        monkeypatch,
        [
            _plan(
                create_resources=True,
                steps=[step],
                questions=[],
                reply="I stored a password.",
            )
        ],
    )

    async def go():
        chat = AdkSession()
        await chat.start()
        return await chat.send("Store the database password safely. I have not given you a password.")

    with fake_runner(strict=False) as cloud:
        _happy_cloud(cloud)
        reply = _run(go())
    _assert_user_voice(reply)
    assert invented not in reply
    assert "password" in reply.lower()
    assert not any("secrets" in cmd and "create" in cmd for cmd in cloud.commands)
