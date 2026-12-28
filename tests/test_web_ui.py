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

from orchestrator_core.events import emit
from orchestrator_core.server import EXAMPLE_PROMPTS, REPO_ROOT, create_app

DAG_MODULE = REPO_ROOT / "orchestrator_core" / "dag.py"
DAG_UI = REPO_ROOT / "web" / "dag" / "index.html"

PASSWORD = "DummyPass-123"


class FakeChat:
    """Scripted backend. Never talks to Gemini or Google Cloud."""

    def __init__(self, turns: list[dict[str, Any]] | None = None) -> None:
        self.turns = list(turns or [])
        self._state: dict[str, Any] = {}
        self.sent: list[str] = []
        self._awaiting = False

    async def start(self) -> None:
        return None

    async def reset(self) -> None:
        self._state = {}
        self._awaiting = False

    async def send(self, text: str) -> str:
        self.sent.append(text)
        if not self.turns:
            self._awaiting = False
            return "No scripted reply."
        turn = self.turns.pop(0)
        self._state.update(turn.get("state") or {})
        self._awaiting = bool(turn.get("awaiting_confirmation"))
        for event in turn.get("events") or []:
            emit(**event)
        return str(turn.get("reply") or "")

    async def state(self) -> dict[str, Any]:
        return dict(self._state)

    def awaiting_confirmation(self) -> bool:
        return self._awaiting


def _client(turns: list[dict[str, Any]] | None = None) -> TestClient:
    return TestClient(create_app(FakeChat(turns), load_env=False))


def test_index_has_empty_state_and_static_assets():
    with _client() as client:
        page = client.get("/")
        assert page.status_code == 200
        html = page.text
        assert "What to type" in html
        assert "Progress" in html
        assert "Diagram" in html
        assert "Results" in html
        assert "Cleanup" in html
        css = client.get("/static/style.css")
        js = client.get("/static/app.js")
        assert css.status_code == 200
        assert js.status_code == 200
        assert "EventSource" in js.text
        assert "Approve" in html
        assert "Decline" in html
        assert "awaiting_confirmation" in js.text
        assert 'sendMessage("yes")' in js.text
        assert 'sendMessage("no")' in js.text
        snap = client.get("/api/snapshot").json()
        assert snap["empty"] is True
        assert snap["awaiting_confirmation"] is False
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
        assert body["cleanup"]["command"] == "python scripts/cleanup.py --prefix dorm"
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
    with _client() as client:
        emit(
            "info",
            "worker",
            "using password field",
            data={"password": PASSWORD, "bucket": "dorm-photos"},
        )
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
    app = create_app(FakeChat(), load_env=False)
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
        with httpx.stream("GET", f"http://127.0.0.1:{port}/events", timeout=5.0) as response:
            assert response.status_code == 200
            assert "text/event-stream" in response.headers["content-type"]

            def emit_later() -> None:
                time.sleep(0.2)
                emit(
                    "step_end",
                    "worker",
                    "bucket-ready",
                    status="created",
                    action="storage.create_bucket",
                )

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


def test_reset_clears_session_and_events():
    turns = [{"reply": "hello", "state": {"planned_project_id": "demo-project"}}]
    with _client(turns) as client:
        client.post("/api/chat", json={"message": "hi"})
        emit("info", "planner", "still here")
        cleared = client.post("/api/session/reset").json()
        assert cleared["messages"] == []
        assert cleared["progress"] == []
        assert cleared["empty"] is True


def test_confirmation_pause_exposes_approve_and_decline():
    turns = [
        {
            "reply": "This step costs money or cannot be undone. Reply yes to approve it, or no to leave it unbuilt.",
            "awaiting_confirmation": True,
        },
        {"reply": "Left the paid step unbuilt.", "awaiting_confirmation": False},
    ]
    with _client(turns) as client:
        paused = client.post("/api/chat", json={"message": "Create the VM."}).json()
        assert paused["awaiting_confirmation"] is True
        assert "approve" in paused["reply"].lower() or "yes" in paused["reply"].lower()
        declined = client.post("/api/chat", json={"message": "no"}).json()
        assert declined["awaiting_confirmation"] is False
        assert "unbuilt" in declined["reply"].lower()
        snap = client.get("/api/snapshot").json()
        assert snap["awaiting_confirmation"] is False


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
