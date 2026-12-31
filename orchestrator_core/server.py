"""Local web app: chat, live progress, diagram, results, and cleanup.

Start with:

    python -m orchestrator_core.server

The process wraps the ADK InMemoryRunner and streams the frozen event
bus over Server-Sent Events. Tests inject a fake chat backend. No secrets
leave this module: replies, snapshots, events, and logs go through redact.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import logging
import mimetypes
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Mapping, Optional, Protocol
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from orchestrator_core.events import Event, subscribe
from orchestrator_core.registry import discover, get
from orchestrator_core.results import SECRET_KEYS, redact

logger = logging.getLogger("orchestrator_core.server")

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = REPO_ROOT / "web"
DAG_WEB_DIR = WEB_DIR / "dag"
ASSETS_DIR = WEB_DIR / "assets"
PAGES = {
    "/": "index.html",
    "/build": "build.html",
    "/tech": "tech.html",
    "/tests": "tests.html",
    "/sources": "sources.html",
}
# Windows can map .js to text/plain, and browsers refuse to run modules served that way.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/json", ".json")

APP_NAME = "cloud-orchestrator-ui"
USER_ID = "local-user"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
EVENT_HISTORY = 500
CONSOLE = "https://console.cloud.google.com"

EXAMPLE_PROMPTS = (
    "Dorm lost-and-found: photos, item records, notifications, and a status page.",
    "Create a Cloud Storage bucket for app photos in us-central1.",
    "Plan a Pub/Sub topic and subscription for order events. Wait for my yes.",
)

# Official console entry points. Storage bucket URLs are documented at
# https://cloud.google.com/storage/docs/cloud-console
_CONSOLE_BY_SERVICE = {
    "storage": lambda resource, project, region: (
        f"{CONSOLE}/storage/browser/{quote(resource, safe='')}?project={quote(project)}"
        if resource
        else f"{CONSOLE}/storage/browser?project={quote(project)}"
    ),
    "pubsub": lambda resource, project, region: (
        f"{CONSOLE}/cloudpubsub/topic/detail/{quote(resource, safe='')}?project={quote(project)}"
        if resource
        else f"{CONSOLE}/cloudpubsub/topic/list?project={quote(project)}"
    ),
    "firestore": lambda resource, project, region: (
        f"{CONSOLE}/firestore/databases/{quote(resource or '(default)', safe='()')}/data"
        f"?project={quote(project)}"
    ),
    "iam": lambda resource, project, region: (
        f"{CONSOLE}/iam-admin/serviceaccounts?project={quote(project)}"
    ),
    "secret_manager": lambda resource, project, region: (
        f"{CONSOLE}/security/secret-manager/secret/{quote(resource, safe='')}/versions"
        f"?project={quote(project)}"
        if resource
        else f"{CONSOLE}/security/secret-manager?project={quote(project)}"
    ),
    "monitoring": lambda resource, project, region: (
        f"{CONSOLE}/monitoring/dashboards?project={quote(project)}"
    ),
    "bigquery": lambda resource, project, region: (
        f"{CONSOLE}/bigquery?project={quote(project)}"
    ),
    "compute": lambda resource, project, region: (
        f"{CONSOLE}/compute/instances?project={quote(project)}"
    ),
    "cloud_sql": lambda resource, project, region: (
        f"{CONSOLE}/sql/instances/{quote(resource, safe='')}/overview?project={quote(project)}"
        if resource
        else f"{CONSOLE}/sql/instances?project={quote(project)}"
    ),
    "cloud_run": lambda resource, project, region: (
        f"{CONSOLE}/run/detail/{quote(region or 'us-central1', safe='')}/{quote(resource, safe='')}"
        f"?project={quote(project)}"
        if resource
        else f"{CONSOLE}/run?project={quote(project)}"
    ),
    "artifacts": lambda resource, project, region: (
        f"{CONSOLE}/artifacts?project={quote(project)}"
    ),
    "logging": lambda resource, project, region: (
        f"{CONSOLE}/logs/router?project={quote(project)}"
    ),
    "vpc": lambda resource, project, region: (
        f"{CONSOLE}/networking/networks/list?project={quote(project)}"
    ),
    "gke": lambda resource, project, region: (
        f"{CONSOLE}/kubernetes/list?project={quote(project)}"
    ),
    "vertex_ai": lambda resource, project, region: (
        f"{CONSOLE}/vertex-ai?project={quote(project)}"
    ),
}


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)


class ChatBackend(Protocol):
    async def start(self) -> None: ...

    async def reset(self) -> None: ...

    async def send(self, text: str) -> str: ...

    async def state(self) -> dict[str, Any]: ...

    def awaiting_confirmation(self) -> bool: ...


def collect_secrets(obj: Any, found: Optional[list[str]] = None) -> tuple[str, ...]:
    """Pull secret-looking values out of nested data so replies can be scrubbed."""
    if found is None:
        found = []
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            if str(key).lower() in SECRET_KEYS:
                secret = value.get_secret_value() if hasattr(value, "get_secret_value") else value
                if isinstance(secret, str) and secret and secret not in found:
                    found.append(secret)
            else:
                collect_secrets(value, found)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            collect_secrets(item, found)
    elif hasattr(obj, "get_secret_value"):
        secret = obj.get_secret_value()
        if isinstance(secret, str) and secret and secret not in found:
            found.append(secret)
    return tuple(found)


def scrub(obj: Any, secrets: tuple[str, ...] = ()) -> Any:
    return redact(obj, secrets)


def _plan_dict(state: Mapping[str, Any]) -> dict[str, Any]:
    for key in ("planned_plan", "current_plan"):
        plan = state.get(key)
        if isinstance(plan, dict) and plan:
            return dict(plan)
    return {}


def _project_of(state: Mapping[str, Any]) -> str:
    plan = _plan_dict(state)
    return str(
        plan.get("project")
        or state.get("planned_project_id")
        or os.environ.get("GOOGLE_CLOUD_PROJECT")
        or ""
    )


def _prefix_of(state: Mapping[str, Any]) -> str:
    plan = _plan_dict(state)
    return str(plan.get("name_prefix") or os.environ.get("NAME_PREFIX") or "")


def _region_of(state: Mapping[str, Any]) -> str:
    plan = _plan_dict(state)
    return str(plan.get("region") or os.environ.get("GOOGLE_CLOUD_LOCATION") or "")


def console_url(action: str, resource: str, project: str, region: str = "") -> str:
    if not project:
        return f"{CONSOLE}/"
    service = (action or "").split(".", 1)[0]
    builder = _CONSOLE_BY_SERVICE.get(service)
    if builder is None:
        return f"{CONSOLE}/home/dashboard?project={quote(project)}"
    try:
        return builder(resource or "", project, region or "")
    except Exception:
        return f"{CONSOLE}/home/dashboard?project={quote(project)}"


def cleanup_command(prefix: str) -> str:
    if not prefix:
        return ""
    return f"python scripts/cleanup.py --prefix {prefix}"


def _action_meta(action_name: str) -> dict[str, str]:
    action = get(action_name) if action_name else None
    if action is None:
        return {"cost": "", "purpose": "", "maturity": ""}
    return {
        "cost": action.cost.value,
        "purpose": action.summary,
        "maturity": action.maturity.value,
    }


def resource_cards(state: Mapping[str, Any], history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build result cards from worker session state and step_end events."""
    project = _project_of(state)
    region = _region_of(state)
    secrets = collect_secrets(state)
    cards: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(item: Mapping[str, Any]) -> None:
        action = str(item.get("action") or "")
        resource = str(item.get("resource") or "")
        status = str(item.get("status") or "")
        key = (action, resource or status)
        if key in seen:
            return
        seen.add(key)
        meta = _action_meta(action)
        card = {
            "action": action,
            "resource": resource,
            "status": status,
            "message": str(item.get("message") or ""),
            "purpose": meta["purpose"],
            "cost": meta["cost"] or str(item.get("cost") or ""),
            "maturity": meta["maturity"],
            "console_url": console_url(action, resource, project, region),
        }
        cards.append(scrub(card, secrets))

    for item in state.get("worker_results") or []:
        if isinstance(item, dict):
            add(item)
    for item in state.get("created_resources") or []:
        if isinstance(item, dict):
            add(item)
    for event in history:
        if event.get("kind") != "step_end":
            continue
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        add(
            {
                "action": event.get("action") or data.get("action") or "",
                "resource": data.get("resource") or "",
                "status": event.get("status") or data.get("status") or "",
                "message": event.get("message") or "",
                "cost": data.get("cost") or "",
            }
        )
    return cards


def progress_items(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = []
    for event in history:
        items.append(
            {
                "kind": event.get("kind") or "",
                "agent": event.get("agent") or "",
                "message": event.get("message") or "",
                "step_id": event.get("step_id") or "",
                "action": event.get("action") or "",
                "status": event.get("status") or "",
                "ts": event.get("ts") or 0,
            }
        )
    return items


def load_dag_module() -> Any:
    """Import U3's dag module only when it is present."""
    try:
        return importlib.import_module("orchestrator_core.dag")
    except ImportError:
        return None


def diagram_payload(state: Mapping[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
    secrets = collect_secrets(state)
    mermaid = str(state.get("diagram_mermaid") or "")
    plan = _plan_dict(state)
    statuses: dict[str, str] = {}
    for event in history:
        step_id = str(event.get("step_id") or "")
        if not step_id:
            continue
        if event.get("kind") == "step_start":
            statuses[step_id] = "running"
        elif event.get("kind") == "step_end":
            statuses[step_id] = str(event.get("status") or "")
    ui_available = (DAG_WEB_DIR / "index.html").is_file() or (DAG_WEB_DIR / "view.js").is_file()
    payload: dict[str, Any] = {
        "available": False,
        "ui_available": ui_available,
        "ui_url": "/dag-ui/" if ui_available else "",
        "reason": "",
        "mermaid": mermaid,
        "graph": None,
        "statuses": statuses,
        "plan": scrub(plan, secrets) if plan else {},
    }
    module = load_dag_module()
    if module is None:
        payload["reason"] = (
            "The interactive diagram is not installed yet. "
            "When a plan is ready, Mermaid text from the planner appears here."
        )
        return scrub(payload, secrets)

    built: Any = None
    for name in ("web_payload", "graph_payload"):
        fn = getattr(module, name, None)
        if callable(fn):
            try:
                built = fn(plan, statuses, secrets=secrets) if plan else fn(plan)
            except TypeError:
                try:
                    built = fn(plan, statuses) if plan else fn(plan)
                except Exception:
                    built = None
            except Exception:
                built = None
            if built is not None:
                break
    payload["available"] = True
    payload["reason"] = ""
    if isinstance(built, dict):
        payload["graph"] = built.get("graph") or built
        payload["mermaid"] = str(built.get("mermaid") or mermaid or "")
        for key in ("cytoscape", "nodes", "edges", "groups"):
            if key in built:
                payload[key] = built[key]
    elif built is not None:
        payload["graph"] = built
    mermaid_fn = getattr(module, "to_mermaid", None) or getattr(module, "mermaid", None)
    if callable(mermaid_fn) and plan and not payload["mermaid"]:
        try:
            payload["mermaid"] = str(mermaid_fn(plan) or "")
        except Exception:
            payload["mermaid"] = mermaid
    return scrub(payload, secrets)


class EventHub:
    """Fan-out from the process event bus to SSE clients. Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: list[dict[str, Any]] = []
        self._queues: list[asyncio.Queue] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._unsubscribe: Optional[Callable[[], None]] = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        if self._unsubscribe is None:
            self._unsubscribe = subscribe(self._on_event)

    def stop(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        with self._lock:
            self._queues.clear()

    def history(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history)

    def clear(self) -> None:
        with self._lock:
            self._history.clear()

    def listen(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._queues.append(queue)
        return queue

    def unlisten(self, queue: asyncio.Queue) -> None:
        with self._lock:
            if queue in self._queues:
                self._queues.remove(queue)

    def _on_event(self, event: Event) -> None:
        payload = scrub(event.to_dict())
        with self._lock:
            self._history.append(payload)
            if len(self._history) > EVENT_HISTORY:
                self._history = self._history[-EVENT_HISTORY:]
            queues = list(self._queues)
        loop = self._loop
        if loop is None:
            return
        for queue in queues:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, payload)
            except RuntimeError:
                pass


class AdkChatBackend:
    """Wrap ADK InMemoryRunner.run_async for a Workflow or agent root."""

    def __init__(self, agent: Any = None, app_name: str = APP_NAME) -> None:
        self._agent = agent
        self._app_name = app_name
        self._runner = None
        self._session_id = ""
        self._pending_confirmation: dict[str, Any] | None = None

    def _ensure_runner(self) -> None:
        if self._runner is not None:
            return
        from cloud_orchestrator.adk_runtime import make_runner

        agent = self._agent
        if agent is None:
            from cloud_orchestrator.agents import root_agent as agent
        self._runner = make_runner(agent, self._app_name)

    async def start(self) -> None:
        self._ensure_runner()
        if self._session_id:
            return
        await self._create_session()

    async def reset(self) -> None:
        self._ensure_runner()
        self._session_id = ""
        self._pending_confirmation = None
        await self._create_session()

    async def _create_session(self) -> None:
        assert self._runner is not None
        self._session_id = uuid.uuid4().hex
        await self._runner.session_service.create_session(
            app_name=self._app_name,
            user_id=USER_ID,
            session_id=self._session_id,
        )

    async def send(self, text: str) -> str:
        await self.start()
        assert self._runner is not None
        from cloud_orchestrator.adk_runtime import run_chat_turn

        reply, self._pending_confirmation = await run_chat_turn(
            self._runner,
            user_id=USER_ID,
            session_id=self._session_id,
            text=text,
            pending=self._pending_confirmation,
        )
        return reply

    async def state(self) -> dict[str, Any]:
        if self._runner is None or not self._session_id:
            return {}
        session = await self._runner.session_service.get_session(
            app_name=self._app_name,
            user_id=USER_ID,
            session_id=self._session_id,
        )
        if session is None:
            return {}
        return dict(session.state or {})

    def awaiting_confirmation(self) -> bool:
        return self._pending_confirmation is not None


def _awaiting(chat: ChatBackend) -> bool:
    checker = getattr(chat, "awaiting_confirmation", None)
    if callable(checker):
        return bool(checker())
    return False


class AppState:
    def __init__(self, backend: ChatBackend, hub: EventHub) -> None:
        self.backend = backend
        self.hub = hub
        self.lock = asyncio.Lock()
        self.messages: list[dict[str, str]] = []


def build_snapshot(
    state: Mapping[str, Any],
    hub: EventHub,
    messages: list[dict[str, str]],
    *,
    awaiting_confirmation: bool = False,
) -> dict[str, Any]:
    secrets = collect_secrets(state)
    history = hub.history()
    prefix = _prefix_of(state)
    safe_messages = [
        {"role": item.get("role", ""), "text": str(scrub(item.get("text", ""), secrets))}
        for item in messages
    ]
    snap = {
        "project": _project_of(state),
        "region": _region_of(state),
        "name_prefix": prefix,
        "messages": safe_messages,
        "progress": progress_items(history),
        "results": resource_cards(state, history),
        "cleanup": {
            "prefix": prefix,
            "command": cleanup_command(prefix),
            "script": "scripts/cleanup.sh --prefix " + prefix if prefix else "",
        },
        "diagram": diagram_payload(state, history),
        "needs_clarification": bool(state.get("needs_clarification")),
        "guard_status": state.get("guard_status") or "",
        "empty": not messages and not history,
        "examples": list(EXAMPLE_PROMPTS),
        "awaiting_confirmation": bool(awaiting_confirmation),
    }
    return scrub(snap, secrets)


def create_app(
    backend: Optional[ChatBackend] = None,
    *,
    load_env: bool = True,
) -> FastAPI:
    if load_env:
        try:
            from cloud_orchestrator.load_env import load_repo_env

            load_repo_env()
        except Exception:
            logger.info("repo .env was not loaded")

    try:
        discover()
    except Exception:
        logger.info("service discovery skipped")

    try:
        from orchestrator_core.devlog import install

        install()
    except Exception:
        logger.info("developer terminal logs were not installed")

    hub = EventHub()
    chat = backend if backend is not None else AdkChatBackend()
    state = AppState(chat, hub)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        hub.start(asyncio.get_running_loop())
        try:
            await chat.start()
        except Exception as exc:
            logger.info("chat backend start deferred: %s", type(exc).__name__)
        yield
        hub.stop()

    app = FastAPI(title="Cloud Orchestrator", lifespan=lifespan)
    app.state.ui = state

    @app.get("/health")
    async def health() -> dict[str, Any]:
        adk_version = ""
        try:
            import google.adk

            adk_version = str(getattr(google.adk, "__version__", "") or "")
        except Exception:
            adk_version = ""
        return {"ok": True, "adk": adk_version, "dag": load_dag_module() is not None}

    @app.get("/")
    @app.get("/build")
    @app.get("/tech")
    @app.get("/tests")
    @app.get("/sources")
    async def page(request: Request) -> FileResponse:
        path = WEB_DIR / PAGES[request.url.path]
        if not path.is_file():
            raise HTTPException(status_code=500, detail=f"web/{path.name} is missing")
        return FileResponse(path)

    @app.get("/api/snapshot")
    async def snapshot() -> dict[str, Any]:
        session_state = await chat.state()
        return build_snapshot(
            session_state,
            hub,
            state.messages,
            awaiting_confirmation=_awaiting(chat),
        )

    @app.post("/api/session/reset")
    async def reset_session() -> dict[str, Any]:
        async with state.lock:
            await chat.reset()
            state.messages.clear()
            hub.clear()
        session_state = await chat.state()
        return build_snapshot(
            session_state,
            hub,
            state.messages,
            awaiting_confirmation=_awaiting(chat),
        )

    @app.post("/api/chat")
    async def chat_turn(body: ChatIn) -> dict[str, Any]:
        text = body.message.strip()
        if not text:
            raise HTTPException(status_code=400, detail="message is empty")
        async with state.lock:
            logger.info("chat turn chars=%s", len(text))
            try:
                reply = await chat.send(text)
            except Exception as exc:
                logger.info("chat turn failed: %s", type(exc).__name__)
                reply = (
                    "The orchestrator could not finish that turn. "
                    "Check the terminal for a redacted error, then try again."
                )
            session_state = await chat.state()
            secrets = collect_secrets(session_state)
            safe_reply = str(scrub(reply or "", secrets) or "")
            state.messages.append({"role": "user", "text": str(scrub(text, secrets))})
            state.messages.append({"role": "assistant", "text": safe_reply})
            snap = build_snapshot(
                session_state,
                hub,
                state.messages,
                awaiting_confirmation=_awaiting(chat),
            )
            snap["reply"] = safe_reply
            return snap

    @app.get("/dag")
    async def dag() -> dict[str, Any]:
        session_state = await chat.state()
        return diagram_payload(session_state, hub.history())

    @app.get("/events")
    async def events_stream(request: Request) -> StreamingResponse:
        queue = hub.listen()

        async def generate() -> AsyncIterator[str]:
            try:
                hello = {"kind": "info", "agent": "orchestrator", "message": "event stream ready", "ts": time.time()}
                yield f"event: ready\ndata: {json.dumps(hello)}\n\n"
                for item in hub.history():
                    yield f"data: {json.dumps(item)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    yield f"data: {json.dumps(item)}\n\n"
            finally:
                hub.unlisten(queue)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/dag-ui")
    async def dag_ui_redirect() -> RedirectResponse:
        return RedirectResponse(url="/dag-ui/")

    @app.get("/dag-ui/")
    @app.get("/dag-ui/{path:path}")
    async def dag_ui(path: str = "") -> Any:
        if not DAG_WEB_DIR.is_dir():
            return JSONResponse(
                {"available": False, "reason": "web/dag is not installed yet"},
                status_code=404,
            )
        target = (DAG_WEB_DIR / path).resolve() if path else (DAG_WEB_DIR / "index.html").resolve()
        try:
            target.relative_to(DAG_WEB_DIR.resolve())
        except ValueError:
            raise HTTPException(status_code=404, detail="not found")
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            raise HTTPException(status_code=404, detail="not found")
        return FileResponse(target)

    if ASSETS_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")

    return app


app = create_app()


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Cloud Orchestrator local web app")
    parser.add_argument("--host", default=os.environ.get("UI_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.environ.get("UI_PORT", DEFAULT_PORT)))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logger.info("starting web app on http://%s:%s", args.host, args.port)
    import uvicorn

    uvicorn.run(
        "orchestrator_core.server:app",
        host=args.host,
        port=args.port,
        log_level="info",
        reload=False,
    )


if __name__ == "__main__":
    main()
