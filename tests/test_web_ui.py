"""API tests for the local web app. Fake chat and fake events only."""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import Any

import httpx
import uvicorn
from fastapi.testclient import TestClient

from orchestrator_core import runner
from orchestrator_core.events import Event, emit
from orchestrator_core.server import EXAMPLE_PROMPTS, REPO_ROOT, AdkChatBackend, EventHub, create_app
from orchestrator_core.testing import fake_runner

from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud

DAG_MODULE = REPO_ROOT / "orchestrator_core" / "dag.py"
DAG_UI = REPO_ROOT / "web" / "dag" / "index.html"

PASSWORD = "DummyPass-123"


class FakeChat:
    """Scripted backend. Never talks to Gemini or Google Cloud."""

    def __init__(self, turns: list[dict[str, Any]] | None = None) -> None:
        self.turns = list(turns or [])
        self._state: dict[str, Any] = {}
        self.sent: list[str] = []

    async def start(self) -> None:
        return None

    async def reset(self) -> None:
        self._state = {}

    async def send(self, text: str) -> str:
        self.sent.append(text)
        if not self.turns:
            return "No scripted reply."
        turn = self.turns.pop(0)
        self._state.update(turn.get("state") or {})
        for event in turn.get("events") or []:
            emit(**event)
        return str(turn.get("reply") or "")

    async def state(self) -> dict[str, Any]:
        return dict(self._state)


BUCKET = {"id": "s1", "action": "storage.create_bucket", "params": {"bucket": "demo-photos"}, "depends_on": []}
TOPIC = {"id": "s2", "action": "pubsub.create_topic", "params": {"topic": "demo-found"}, "depends_on": ["s1"]}
BUCKET_PLAN = {"kind": "plan", "steps": [BUCKET], "create_resources": True, "approved": ["s1"]}
TWO_PIECES = {"kind": "plan", "steps": [BUCKET, TOPIC]}


def scripted_server(monkeypatch, planner_replies: list[Any]) -> Any:
    """The real server and agents, with scripted planner answers. Use it inside fake_runner()."""
    from cloud_orchestrator.agents.orchestrator.agent import build_workflow
    from cloud_orchestrator.fake_llm import install_fake_llm

    monkeypatch.setenv("FAKE_LLM", "1")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("NAME_PREFIX", "demo")
    for name in ("ALLOWED_PROJECTS", "DRY_RUN", "GOOGLE_CLOUD_LOCATION"):
        monkeypatch.delenv(name, raising=False)
    install_fake_llm(planner_replies)
    workflow = build_workflow()  # One for everybody, as on the real server.
    return create_app(lambda: AdkChatBackend(workflow), load_env=False)


def yes_to(shown: dict[str, Any]) -> dict[str, Any]:
    """What the yes button sends: the words, and which plan was on screen."""
    return {"message": shown["agree_text"], "plan_id": shown["plan_id"], "plan_hash": shown["plan_hash"]}


def only_visitor(client: TestClient) -> Any:
    """The server's side of the one chat this test has. It starts the chat if there is none."""
    client.post("/api/session/start")
    [visitor] = client.app.state.visitors.all()
    return visitor


def _client(turns: list[dict[str, Any]] | None = None) -> TestClient:
    return TestClient(create_app(lambda: FakeChat(turns), load_env=False))


def test_snapshot_starts_empty():
    with _client() as client:
        snap = client.get("/api/snapshot").json()
        assert snap["empty"] is True
        assert len(snap["examples"]) == 3
        assert snap["examples"] == list(EXAMPLE_PROMPTS)


def test_health_reports_adk_and_missing_dag():
    with _client() as client:
        body = client.get("/health").json()
        assert body["ok"] is True
        assert body["adk"]
        assert body["dag"] is DAG_MODULE.is_file()


def test_chat_returns_reply_and_redacts_password():
    turns = [
        {
            "reply": f"I stored the password {PASSWORD} for the database.",
            "state": {
                "planned_plan": {
                    "project": "demo-project",
                    "region": "us-central1",
                    "name_prefix": "dorm",
                    "steps": [],
                    "password": PASSWORD,
                },
                "planned_project_id": "demo-project",
            },
        }
    ]
    with _client(turns) as client:
        response = client.post("/api/chat", json={"message": f"password {PASSWORD}"})
        assert response.status_code == 200
        body = response.json()
        blob = json.dumps(body)
        assert PASSWORD not in blob
        assert "***" in body["reply"]
        assert body["cleanup"]["command"] == ""  # Nothing was built, so there is nothing to clean up.
        assert body["name_prefix"] == "dorm"


def test_fake_events_drive_progress_and_results():
    turns = [
        {
            "reply": "Created the photos bucket.",
            "state": {
                "planned_plan": {
                    "project": "demo-project",
                    "region": "us-central1",
                    "name_prefix": "dorm",
                    "steps": [
                        {
                            "id": "s1",
                            "action": "storage.create_bucket",
                            "params": {"bucket": "dorm-photos"},
                            "depends_on": [],
                        }
                    ],
                },
                "planned_project_id": "demo-project",
                "diagram_mermaid": "flowchart TD\n    s1[storage.create_bucket]",
                "worker_results": [
                    {
                        "action": "storage.create_bucket",
                        "status": "created",
                        "resource": "dorm-photos",
                        "message": "",
                        "details": {},
                    }
                ],
                "created_resources": [
                    {
                        "action": "storage.create_bucket",
                        "resource": "dorm-photos",
                        "status": "created",
                    }
                ],
            },
            "events": [
                {
                    "kind": "phase",
                    "agent": "planner",
                    "message": "Planning the dorm backend",
                },
                {
                    "kind": "step_start",
                    "agent": "worker",
                    "message": "Creating bucket",
                    "step_id": "s1",
                    "action": "storage.create_bucket",
                },
                {
                    "kind": "step_end",
                    "agent": "worker",
                    "message": "created dorm-photos",
                    "step_id": "s1",
                    "action": "storage.create_bucket",
                    "status": "created",
                    "data": {"resource": "dorm-photos"},
                },
            ],
        }
    ]
    with _client(turns) as client:
        body = client.post("/api/chat", json={"message": "build the dorm backend"}).json()
        kinds = [item["kind"] for item in body["progress"]]
        assert "phase" in kinds
        assert "step_start" in kinds
        assert "step_end" in kinds
        assert body["results"]
        card = body["results"][0]
        assert card["resource"] == "dorm-photos"
        assert card["status"] == "created"
        assert card["cost"] == "free"
        assert "console.cloud.google.com/storage/browser/dorm-photos" in card["console_url"]
        assert "project=demo-project" in card["console_url"]
        diagram = client.get("/dag").json()
        if DAG_MODULE.is_file():
            assert diagram["available"] is True
            assert diagram["graph"]
        else:
            assert diagram["available"] is False
            assert "not installed" in diagram["reason"]
        mermaid = diagram["mermaid"]
        assert "dorm-photos" in mermaid or "storage.create_bucket" in mermaid


def test_events_are_redacted_in_snapshot():
    said = {"kind": "info", "agent": "worker", "message": "using password field", "data": {"password": PASSWORD, "bucket": "dorm-photos"}}
    with _client([{"events": [said]}]) as client:
        client.post("/api/chat", json={"message": "hi"})
        snap = client.get("/api/snapshot").json()
        blob = json.dumps(snap)
        assert PASSWORD not in blob
        assert snap["progress"]
        assert snap["progress"][-1]["message"] == "using password field"


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def test_sse_streams_bus_events():
    said = {"kind": "step_end", "agent": "worker", "message": "bucket-ready", "status": "created", "action": "storage.create_bucket"}
    app = create_app(lambda: FakeChat([{"events": [said]}]), load_env=False)
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started
    received: list[str] = []
    try:
        base = f"http://127.0.0.1:{port}"
        cookies = httpx.post(f"{base}/api/session/start").cookies
        with httpx.stream("GET", f"{base}/events", cookies=cookies, timeout=5.0) as response:
            assert response.status_code == 200
            assert "text/event-stream" in response.headers["content-type"]

            def emit_later() -> None:
                time.sleep(0.2)
                httpx.post(f"{base}/api/chat", json={"message": "hi"}, cookies=cookies)

            threading.Thread(target=emit_later, daemon=True).start()
            for line in response.iter_lines():
                if not line:
                    continue
                received.append(line)
                if "bucket-ready" in line:
                    break
    finally:
        server.should_exit = True
        thread.join(timeout=5)
    assert any("bucket-ready" in line for line in received)
    assert PASSWORD not in "".join(received)


def test_a_new_listener_gets_each_event_once():
    hub = EventHub()
    hub.hear(Event("info", "worker", "before"))
    queue, past = hub.listen()
    hub.hear(Event("info", "worker", "after"))
    assert [item["message"] for item in past] == ["before"]
    assert queue.empty()  # No loop is running, so "after" was not queued here.
    assert len(hub.history()) == 2


def test_reset_clears_session_and_events():
    said = {"kind": "info", "agent": "planner", "message": "still here"}
    turns = [{"reply": "hello", "state": {"planned_project_id": "demo-project"}, "events": [said]}]
    with _client(turns) as client:
        assert client.post("/api/chat", json={"message": "hi"}).json()["progress"]
        cleared = client.post("/api/session/reset").json()
        assert cleared["messages"] == []
        assert cleared["progress"] == []
        assert cleared["empty"] is True


def test_pieces_reach_the_page_one_at_a_time(monkeypatch):
    """The second piece can't finish until the page has heard that the first one did."""
    heard_first = threading.Event()
    in_time: list[bool] = []

    def slow_cloud(args, stdin, timeout, env):
        if "create" in args and "topics" in args:
            in_time.append(heard_first.wait(8))
        return answers(args, stdin, timeout, env)

    app = scripted_server(monkeypatch, [TWO_PIECES])
    with fake_runner() as answers:
        _happy_cloud(answers)
        runner.set_backend(slow_cloud)
        port = _free_port()
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 10
        while time.time() < deadline and not server.started:
            time.sleep(0.05)
        base = f"http://127.0.0.1:{port}"
        heard: list[tuple[str, str]] = []

        def listen() -> None:
            with httpx.stream("GET", f"{base}/events", cookies=cookies, timeout=30) as response:
                for line in response.iter_lines():
                    event = json.loads(line[6:]) if line.startswith("data: ") else {}
                    if event.get("kind") in {"step_start", "step_end"}:
                        heard.append((event["kind"], event["step_id"]))
                        if heard[-1] == ("step_end", "s1"):
                            heard_first.set()
                        if heard[-1] == ("step_end", "s2"):
                            return

        try:
            cookies = httpx.post(f"{base}/api/session/start").cookies
            shown = httpx.post(f"{base}/api/chat", json={"message": "photos and a topic"}, cookies=cookies, timeout=30).json()
            listener = threading.Thread(target=listen, daemon=True)
            listener.start()
            built = httpx.post(f"{base}/api/chat", json=yes_to(shown), cookies=cookies, timeout=30).json()
            listener.join(timeout=10)
        finally:
            server.should_exit = True
            thread.join(timeout=5)
    assert in_time == [True]
    assert heard == [("step_start", "s1"), ("step_end", "s1"), ("step_start", "s2"), ("step_end", "s2")]
    assert [r["status"] for r in built["results"]] == ["created", "created"]


def test_the_snapshot_describes_the_plan(monkeypatch):
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [BUCKET_PLAN])) as client:
        _happy_cloud(cloud)
        empty = client.get("/api/snapshot").json()
        assert (empty["plan_steps"], empty["cost_line"], empty["agree_text"], empty["blocked"]) == ([], "", "", None)
        assert "awaiting_confirmation" not in empty
        snap = client.post("/api/chat", json={"message": "a place for photos"}).json()
    assert snap["plan_steps"][0]["label"] == "Storage bucket"
    assert snap["cost_line"] in snap["reply"]
    assert snap["agree_text"] == "yes"


def test_empty_chat_message_rejected():
    with _client() as client:
        response = client.post("/api/chat", json={"message": ""})
        assert response.status_code == 422


def test_dag_ui_degrades_or_serves_u3():
    with _client() as client:
        response = client.get("/dag-ui/")
        if DAG_UI.is_file():
            assert response.status_code == 200
            assert "dag-canvas" in response.text or "Plan diagram" in response.text
        else:
            assert response.status_code == 404
            assert response.json()["available"] is False
