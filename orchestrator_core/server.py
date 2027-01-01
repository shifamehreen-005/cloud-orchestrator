"""Local web app: chat, live progress, diagram, results, and cleanup.

Start with:

    python start.py

The process wraps the ADK InMemoryRunner and streams the frozen event
bus over Server-Sent Events. Tests inject a fake chat backend. No secrets
leave this module: replies, snapshots, events, and logs go through secrecy.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import logging
import mimetypes
import os
import re
import socket
import threading
import time
import uuid
import webbrowser
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, AsyncIterator, Callable, Mapping, Optional, Protocol

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr, StrictBool, field_validator

from orchestrator_core import built, checks, clean_up, events, gemini_key, google_code, ledger, login, notes, pieces, plain_errors, secrecy, secret_box, terminal
from orchestrator_core.console import console_url
from orchestrator_core.messages import step_of
from orchestrator_core.plain_words import type_name
from orchestrator_core.registry import discover, get
from orchestrator_core.visitors import BUSY, GONE, SWEEP_S, EventHub, Refused, Visitor, Visitors, in_thread
from orchestrator_core.web_guard import LOCAL_HOSTS, WebGuard, address_of, allowed_hosts, cookie_name, is_public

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
mimetypes.add_type("font/woff2", ".woff2")

APP_NAME = "cloud-orchestrator-ui"
USER_ID = "local-user"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
PLAN_CHANGED = "The plan changed. Please check it again."
LIST_CHANGED = "The list of pieces changed. Check it, then press Remove everything again."
KEY_IN_MESSAGE = "That looks like a key. Keys go on the Connect step."
KEY_HEADERS = (gemini_key.HEADER, google_code.HEADER)
TAB_HEADER = "x-tab"
MOST_TABS = 50
MAX_MESSAGE = 8000
MAX_SECRET = 65536  # The most that Secret Manager takes.
TOO_LONG = f"That message is too long. Keep it under {MAX_MESSAGE:,} characters."
# A feature is there when its route is. The pages read this and say "coming soon" for the rest.
FEATURES = {"cleanup": "/api/cleanup", "keys": "/api/key/check", "google": "/api/gcp/check"}

EXAMPLE_PROMPTS = (
    "Dorm lost-and-found: photos, item records, notifications, and a status page.",
    "Create a Cloud Storage bucket for app photos in us-central1.",
    "Plan a Pub/Sub topic and subscription for order events. Wait for my yes.",
)

class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE)
    # Which plan was on screen when the yes button was pressed. Only a yes needs them.
    plan_id: Optional[str] = Field(default=None, max_length=100)
    plan_hash: Optional[str] = Field(default=None, max_length=100)
    # Passwords from the boxes on that plan: step id -> field -> value. Never part of the message.
    secrets: Optional[dict[str, dict[str, Annotated[SecretStr, Field(max_length=MAX_SECRET)]]]] = Field(default=None, max_length=40)


class CleanupIn(BaseModel):
    """The yes to remove. It names each piece and the exact list that was on screen."""

    ids: list[Annotated[str, Field(max_length=100)]] = Field(min_length=1, max_length=500)
    confirm: StrictBool
    list_hash: str = Field(max_length=100)

    @field_validator("confirm")
    @classmethod
    def _is_yes(cls, value: bool) -> bool:
        if not value:
            raise ValueError("not confirmed")
        return value


class CheckedIn(CleanupIn):
    """The user looked in Google Cloud and says this one piece is not there."""

    ids: list[str] = Field(default=[], max_length=0)
    id: str = Field(min_length=1, max_length=100)


class ChatBackend(Protocol):
    async def start(self) -> None: ...

    async def reset(self) -> None: ...

    async def send(self, text: str, secrets: Optional[secret_box.Typed] = None) -> str: ...

    async def state(self) -> dict[str, Any]: ...


def scrub(obj: Any, secrets: tuple[str, ...] = ()) -> Any:
    return secrecy.for_people(obj, secrets)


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
        or google_code.default_project()
        or ""
    )


def _prefix_of(state: Mapping[str, Any]) -> str:
    plan = _plan_dict(state)
    return str(plan.get("name_prefix") or os.environ.get("NAME_PREFIX") or "")


def _region_of(state: Mapping[str, Any]) -> str:
    plan = _plan_dict(state)
    return str(plan.get("region") or os.environ.get("GOOGLE_CLOUD_LOCATION") or "")


def _action_meta(action_name: str) -> dict[str, str]:
    action = get(action_name) if action_name else None
    if action is None:
        return {"cost": "", "purpose": "", "maturity": ""}
    return {
        "cost": action.cost.value,
        "purpose": action.summary,
        "maturity": action.maturity.value,
    }


def _outcome(said: str, status: str, why: Any) -> str:
    """The worker's word for how a step ended, or "blocked" when it never ran because one it needs failed."""
    return said or ("blocked" if status == "failed" and str(why or "").startswith("blocked by ") else "")


def resource_cards(state: Mapping[str, Any], history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build result cards from worker session state and step_end events."""
    project = _project_of(state)
    region = _region_of(state)
    plan = _plan_dict(state)
    secrets = secrecy.collect(state)
    cards: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    # The databases on a deleted server went with it. Only the kept list knows.
    took = {
        (item.get("action"), item.get("resource")): item["took"]
        for item in state.get("created_resources") or []
        if isinstance(item, dict) and item.get("took")
    }

    def add(item: Mapping[str, Any]) -> None:
        action = str(item.get("action") or "")
        resource = str(item.get("resource") or "")
        status = str(item.get("status") or "")
        key = (action, resource or status)
        if key in seen:
            return
        seen.add(key)
        meta = _action_meta(action)
        became = _outcome(built.outcome(item), status, item.get("message"))
        note, details = notes.note(item), ""  # What the user must know, or "".
        if became == "blocked":
            note = ""
        elif status in ("failed", "not_supported"):
            plain, details = plain_errors.explain(str(item.get("message") or ""), project)
            note = notes.in_words(plain)
        card = {
            "action": action,
            "label": type_name(action),  # The same words as on the plan.
            "resource": resource,
            "status": status,
            "message": str(item.get("message") or ""),
            "note": note,
            "details": details,  # Google's own words about a step that failed.
            "nothing_made": built.nothing_made(item),  # It failed, and surely left nothing behind.
            "outcome": became,  # removed, gone, asked, not_saved, blocked or "".
            "took": took.get((action, resource), []),
            "purpose": meta["purpose"],
            "cost": meta["cost"] or str(item.get("cost") or ""),
            "maturity": meta["maturity"],
            "console_url": console_url(action, resource, project, step_of(item, plan).get("params"), region),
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
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        items.append(
            {
                "kind": event.get("kind") or "",
                "agent": event.get("agent") or "",
                "message": event.get("message") or "",
                "step_id": event.get("step_id") or "",
                "action": event.get("action") or "",
                "status": event.get("status") or "",
                "outcome": _outcome(data.get("outcome") or "", event.get("status") or "", data.get("why")),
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


def _as_it_runs(plan: dict[str, Any]) -> dict[str, Any]:
    """The plan with the arrows the page draws: what the worker waits for, not what the model wrote."""
    from cloud_orchestrator.agents.worker_hub_agent.execute_plan import with_real_dependencies
    from orchestrator_core.dag import first_to_last
    from orchestrator_core.plan import Plan

    try:
        steps = with_real_dependencies(Plan.model_validate(plan).steps)
    except ValueError:
        return plan
    graph = first_to_last(steps)
    if not graph["order"]:
        return plan
    needs = {step.id: [edge["source"] for edge in graph["edges"] if edge["target"] == step.id] for step in steps}
    return {**plan, "steps": [{**step.model_dump(), "depends_on": needs[step.id]} for step in steps]}


def diagram_payload(state: Mapping[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
    secrets = secrecy.collect(state)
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

    drawn = _as_it_runs(plan) if plan else plan
    built: Any = None
    for name in ("web_payload", "graph_payload"):
        fn = getattr(module, name, None)
        if callable(fn):
            try:
                built = fn(drawn, statuses, secrets=secrets) if plan else fn(plan)
            except TypeError:
                try:
                    built = fn(drawn, statuses) if plan else fn(plan)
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


class AdkChatBackend:
    """Wrap ADK InMemoryRunner.run_async for a Workflow or agent root."""

    def __init__(self, agent: Any = None, app_name: str = APP_NAME) -> None:
        self._agent = agent
        self._app_name = app_name
        self._runner = None
        self._session_id = ""
        self._before_turn: dict[str, Any] | None = None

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
        old, self._session_id = self._session_id, ""
        if old:
            await self._runner.session_service.delete_session(app_name=self._app_name, user_id=USER_ID, session_id=old)
        await self._create_session()

    async def _create_session(self) -> None:
        assert self._runner is not None
        self._session_id = uuid.uuid4().hex
        await self._runner.session_service.create_session(
            app_name=self._app_name,
            user_id=USER_ID,
            session_id=self._session_id,
        )

    async def send(self, text: str, secrets: Optional[secret_box.Typed] = None) -> str:
        await self.start()
        assert self._runner is not None
        from cloud_orchestrator.adk_runtime import run_chat_turn

        turn = run_chat_turn(self._runner, user_id=USER_ID, session_id=self._session_id, text=text, secrets=secrets)
        self._before_turn = await self.state()
        try:
            # The agents' tools block while gcloud runs. On this loop they would also hold
            # back /events, and every piece would land at once when the turn is over.
            return await in_thread(asyncio.run, turn)
        finally:
            self._before_turn = None

    async def offer_again(self, before: Mapping[str, Any]) -> None:
        """The build of this plan broke off because the code ran out, so the same plan waits for a new yes."""
        from cloud_orchestrator.agents import consent

        await self._note({**{key: before[key] for key in consent.OF_THE_OFFER if key in before},
                          consent.WAITING: {**before[consent.WAITING], "id": uuid.uuid4().hex}})

    async def check_again(self) -> None:
        """Runs the project check on the blocked plan. When it passes now, the plan waits for a yes."""
        from cloud_orchestrator.agents import consent
        from cloud_orchestrator.agents.guard_agent.guard import check_session_plan
        from cloud_orchestrator.agents.orchestrator.conversation import reply_from_state
        from cloud_orchestrator.agents.orchestrator.plan_view import plan_view

        before = await self.state()
        if plan_view(before)["blocked"] is None:
            return
        state = {**before, "create_resources": False, consent.AGREED: ""}

        def check() -> None:
            check_session_plan(SimpleNamespace(state=state))
            reply_from_state(state)  # This is also what lets the plan wait for a yes.

        await in_thread(check)
        await self._note({key: value for key, value in state.items() if key not in before or before[key] != value})

    async def withdraw(self) -> None:
        """The plan on the session no longer waits for a yes."""
        from cloud_orchestrator.agents import consent

        await self._note({consent.WAITING: None})

    async def _note(self, change: dict[str, Any]) -> None:
        if self._runner is None or not self._session_id:
            return
        from google.adk.events import Event as AdkEvent
        from google.adk.events import EventActions

        sessions = self._runner.session_service
        session = await sessions.get_session(app_name=self._app_name, user_id=USER_ID, session_id=self._session_id)
        if session is not None:
            await sessions.append_event(
                session, AdkEvent(author="orchestrator", actions=EventActions(state_delta=change))
            )

    async def forget(self, results: list[clean_up.Result]) -> None:
        """What was cleaned up is not "built in this chat" any more."""
        gone = [
            {"action": action, "resource": r.piece.name, "status": "deleted"}
            for r in results
            if r.status == "gone" and (action := pieces.KINDS[r.piece.action].delete)
        ]
        await self._note({"created_resources": built.after((await self.state()).get("created_resources") or [], gone)})

    async def state(self) -> dict[str, Any]:
        if self._before_turn is not None:
            return self._before_turn  # The turn's thread is writing to the session now.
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


def _anything_started(state: Mapping[str, Any]) -> bool:
    return any(not (result.get("details") or {}).get("not_started") for result in state.get("worker_results") or [])


def _diagram(session_state: Mapping[str, Any], history: list[dict[str, Any]], busy: bool) -> dict[str, Any]:
    """While a turn runs there is no plan to show, so the old one must not appear here either."""
    return diagram_payload({} if busy else session_state, history)


def _saved_list(book: ledger.Ledger, items: list[ledger.Piece]) -> dict[str, Any]:
    """The command that cleans up the saved list, and how many pieces on it are from another session.
    The list is on this computer, so a visitor online has no use for either."""
    if book.path is None:
        return {"command": "", "earlier": 0}
    here = {piece.id for piece in items}
    try:
        earlier, damaged = sum(piece.id not in here for piece in ledger.saved(book.path).pieces), bool(ledger.set_aside(book.path))
    except ledger.Unreadable:
        earlier, damaged = 0, True
    return {"command": clean_up.COMMAND if items or earlier or damaged else "", "earlier": earlier}


def build_snapshot(
    state: Mapping[str, Any],
    hub: EventHub,
    messages: list[dict[str, str]],
    busy: bool = False,
    book: Optional[ledger.Ledger] = None,
) -> dict[str, Any]:
    from cloud_orchestrator.agents.orchestrator.conversation import chat_note
    from cloud_orchestrator.agents.orchestrator.plan_view import no_plan, plan_view

    secrets = secrecy.collect(state)
    history = hub.history()
    book = book or ledger.Ledger()
    items = book.pieces
    safe_messages = [
        {"role": item.get("role", ""), "text": str(scrub(item.get("text", ""), secrets))}
        for item in messages
    ]
    snap = {
        "project": _project_of(state),
        "region": _region_of(state),
        "name_prefix": _prefix_of(state),
        "messages": safe_messages,
        "progress": progress_items(history),
        "results": resource_cards(state, history),
        "standing": clean_up.standing(book),
        "standing_hash": ledger.list_hash(items),
        "cleanup": _saved_list(book, items),
        "diagram": _diagram(state, history, busy),
        "needs_clarification": bool(state.get("needs_clarification")),
        "guard_status": state.get("guard_status") or "",
        "empty": not messages and not history,
        "examples": list(EXAMPLE_PROMPTS),
        "busy": busy,
        "chat_note": chat_note(state),
        **(no_plan() if busy else plan_view(state)),
    }
    return scrub(snap, secrets)


def _counts() -> dict[str, int]:
    """Numbers on the pages that change with the code. A page says {{actions}} and {{services}}."""
    names = list(discover())
    return {"actions": len(names), "services": len({name.partition(".")[0] for name in names})}


def create_app(
    new_backend: Callable[[], ChatBackend] = AdkChatBackend,
    *,
    load_env: bool = True,
) -> FastAPI:
    """`new_backend` makes the chat of one visitor. It is called once for each."""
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

    visitors = Visitors(new_backend)

    async def forget_idle() -> None:
        while True:
            await asyncio.sleep(SWEEP_S)
            visitors.sweep()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if new_backend is AdkChatBackend:
            try:
                importlib.import_module("cloud_orchestrator.agents")  # Slow the first time, so not in somebody's turn.
            except Exception as exc:
                logger.info("loading the agents was deferred: %s", type(exc).__name__)
        sweeping = asyncio.create_task(forget_idle())
        yield
        sweeping.cancel()

    # No /docs page: it would load its scripts from another site.
    app = FastAPI(title="Cloud Orchestrator", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.visitors = visitors
    app.add_middleware(WebGuard, hosts=allowed_hosts())

    def who(request: Request, use: bool = True) -> Optional[Visitor]:
        return visitors.find(request.cookies.get(cookie_name(request.headers), ""), use, request.headers.get(TAB_HEADER, ""))

    def welcome(request: Request) -> Visitor:
        """A new chat. The answer to this request carries its cookie, see WebGuard."""
        request.state.new_visitor, visitor = visitors.open()
        return seen(request, visitor)

    def seen(request: Request, visitor: Visitor) -> Visitor:
        """Which page of this visitor asks, so that closing one page does not end the chat of the others."""
        tab = request.headers.get(TAB_HEADER, "")
        if re.fullmatch(r"[\w-]{1,40}", tab) and len(visitor.tabs) < MOST_TABS:
            visitors.back(visitor, tab)
        return visitor

    def must_be_here(request: Request) -> Visitor:
        """The chat this request belongs to. If it has ended, the page hears that and gets a new one."""
        if visitor := who(request):
            return seen(request, visitor)
        visitor = welcome(request)
        name = request.cookies.get(cookie_name(request.headers))
        if name is not None and not visitors.was_empty(name):
            raise Refused(410, "session_gone", GONE)
        return visitor

    @asynccontextmanager
    async def a_check(request: Request) -> AsyncIterator[Visitor]:
        """One try of a key or a code, within every limit."""
        address = address_of(request)
        visitors.count_check(address)
        visitor = must_be_here(request)
        visitor.count_message()
        async with visitors.checking(visitor, address):
            yield visitor

    def one_at_a_time(visitor: Visitor) -> asyncio.Lock:
        if visitor.lock.locked():
            raise Refused(409, "busy", BUSY)
        return visitor.lock

    def own_key(request: Request) -> str:
        """The visitor's Gemini key, for this request only. Never keep it on the Visitor."""
        key = request.headers.get(gemini_key.HEADER, "").strip()
        if wrong := gemini_key.wrong_with(key):
            raise key_refused(wrong)
        return key

    def own_code(request: Request, needs_project: bool = True) -> tuple[str, str]:
        """The visitor's Google Cloud code and project, for this request only. Never keep them on the Visitor."""
        code, project = (request.headers.get(name, "").strip() for name in (google_code.HEADER, google_code.PROJECT_HEADER))
        if wrong := google_code.wrong_with(code, project if needs_project else None):
            raise Refused(400, wrong, google_code.WORDS[wrong])
        return code, project

    def key_refused(code: str) -> Refused:
        return Refused(gemini_key.STATUS.get(code, 400), code, gemini_key.WORDS[code])

    async def snapshot_of(visitor: Visitor) -> dict[str, Any]:
        return build_snapshot(await visitor.backend.state(), visitor.hub, visitor.messages, visitor.busy, visitor.ledger)

    @app.exception_handler(Refused)
    async def refused(_request: Request, exc: Refused) -> JSONResponse:
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def bad_request(_request: Request, exc: RequestValidationError) -> JSONResponse:
        """Says what is wrong without repeating what was sent."""
        too_long = any(e["type"] == "string_too_long" and e["loc"][-1] == "message" for e in exc.errors())
        error = {"code": "too_long", "message": TOO_LONG} if too_long else {"code": "bad_request", "message": "The page sent something we can't read. Reload it and try again."}
        return JSONResponse({"error": error}, status_code=422)

    @app.get("/api/config")
    async def config() -> dict[str, Any]:
        """Never asks the agents or Google, so it always answers."""
        public = is_public()
        paths = {getattr(route, "path", "") for route in app.routes}
        return {
            "public": public,
            "needs_key": public,
            "needs_gcp": public,
            "limits": {"message": MAX_MESSAGE},
            "features": {name: path in paths for name, path in FEATURES.items()},
        }

    @app.get("/health")
    async def health() -> dict[str, Any]:
        if is_public():
            return {"ok": True}  # Which versions run here is nobody's business.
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
    async def page(request: Request) -> HTMLResponse:
        path = WEB_DIR / PAGES[request.url.path]
        if not path.is_file():
            raise HTTPException(status_code=500, detail=f"web/{path.name} is missing")
        text = path.read_text(encoding="utf-8")
        for name, number in _counts().items():
            text = text.replace(f"{{{{{name}}}}}", str(number))
        return HTMLResponse(text)

    @app.post("/api/login/check")
    async def check_login() -> dict[str, Any]:
        """Whether this computer is ready, the same as the terminal says. Online there is nothing to ask."""
        if is_public():
            raise HTTPException(status_code=404, detail="not found")
        return await in_thread(login.status)

    @app.post("/api/plan/check")
    async def check_plan_again(request: Request) -> dict[str, Any]:
        """The project check once more, for the plan that is blocked. Nothing is planned and nothing is built."""
        code, project = own_code(request)
        visitor = must_be_here(request)
        visitor.count_message()
        async with one_at_a_time(visitor):
            visitor.known = checks.Known()  # What Google said before is why it is blocked.
            if again := getattr(visitor.backend, "check_again", None):
                with visitor.working(code=code, project=project) as (_gemini, google):
                    await again()
                if google.ran_out:
                    raise Refused(400, "expired_token", google_code.WORDS["expired_token"])
        return await snapshot_of(visitor)

    @app.get("/api/snapshot")
    async def snapshot(request: Request) -> dict[str, Any]:
        """Looking never starts a chat. Every page asks this, and two new chats at once would lose one."""
        if visitor := who(request):
            return await snapshot_of(visitor)
        return build_snapshot({}, EventHub(), [], book=ledger.Ledger(ledger.default_path()))

    @app.post("/api/session/start")
    async def start_session(request: Request) -> dict[str, Any]:
        """The build page asks this once when it opens. The chat that is already there goes on."""
        visitor = who(request)
        return await snapshot_of(seen(request, visitor) if visitor else welcome(request))

    @app.post("/api/session/reset")
    async def reset_session(request: Request) -> dict[str, Any]:
        visitor = who(request) or welcome(request)
        async with one_at_a_time(visitor):
            await visitor.start_over()
        return await snapshot_of(visitor)

    @app.post("/api/session/end")
    async def end_session(request: Request) -> dict[str, Any]:
        """Sent as a tab closes. With the last one the chat ends. The cookie stays, but it names nothing then."""
        visitors.leave(request.cookies.get(cookie_name(request.headers), ""), request.headers.get(TAB_HEADER, ""))
        return {"ok": True}

    @app.post("/api/cleanup")
    async def remove_pieces(body: CleanupIn, request: Request) -> Any:
        """Removes pieces from this session's list. The yes must name them and the list it was given for."""
        return await clean(request, body.ids, body.list_hash, lambda book: clean_up.clean_up(book, body.ids))

    @app.post("/api/cleanup/checked")
    async def user_checked(body: CheckedIn, request: Request) -> Any:
        """Takes a piece nobody was sure of off the list, on the user's word. Nothing is deleted."""
        return await clean(request, [body.id], body.list_hash, lambda book: clean_up.say_gone(book, body.id))

    async def clean(request: Request, ids: list[str], list_hash: str, work: Callable[[ledger.Ledger], list[clean_up.Result]]) -> Any:
        def refuse(code: str, status: int) -> JSONResponse:
            return JSONResponse({"error": {"code": code, "message": LIST_CHANGED}}, status_code=status)

        code, project = own_code(request)
        visitor = must_be_here(request)
        chat = visitor.backend
        async with one_at_a_time(visitor):  # No build can add to the list, and no second clean-up can start.
            book = visitor.ledger
            items = book.pieces
            if set(ids) - {piece.id for piece in items}:
                return refuse("unknown_piece", 400)
            if list_hash != ledger.list_hash(items):
                return refuse("list_changed", 409)
            with visitors.building(), visitor.working(code=code, project=project) as (_gemini, google):
                results = await in_thread(work, book)
            terminal.after_clean_up(results, book)
            if forget := getattr(chat, "forget", None):
                await forget(results)
            return scrub({
                "results": [
                    {
                        "id": r.piece.id, "status": r.status, "outcome": r.outcome, "warning": r.warning,
                        **dict(zip(("message", "details"), plain_errors.why_still_there(r.message, r.piece.project))),
                        "console_url": console_url(r.piece.action, r.piece.name, r.piece.project, r.piece.where, r.piece.region),
                    }
                    for r in results
                ],
                "standing": clean_up.standing(book),
                "standing_hash": ledger.list_hash(book.pieces),
                "code_problem": "expired_token" if google.ran_out else "",
            })

    @app.post("/api/key/check")
    async def check_key(request: Request) -> dict[str, Any]:
        """Whether Google takes this key. It counts as a message, so nobody can try out keys here all day."""
        from cloud_orchestrator.models import model_name

        key = own_key(request)
        if not key:
            raise key_refused("no_key")
        async with a_check(request) as visitor:
            with gemini_key.holding(key) as held:
                answer = await in_thread(gemini_key.check, model_name())
            visitor.proven = visitor.proven or answer["ok"] or held.worked
        return answer

    @app.post("/api/gcp/check")
    async def check_code(request: Request) -> dict[str, Any]:
        """The visitor's projects, and whether billing is on. It counts as a message, like the key's check."""
        code, project = own_code(request, needs_project=False)
        if not code:
            raise Refused(400, "no_token", google_code.WORDS["no_token"])
        async with a_check(request) as visitor:
            with google_code.holding(code, project) as held:
                answer = await in_thread(google_code.check)
            visitor.proven = visitor.proven or answer["ok"] or bool(held.worked)
        return answer

    @app.post("/api/chat")
    async def chat_turn(body: ChatIn, request: Request) -> Any:
        from cloud_orchestrator.agents import consent
        from cloud_orchestrator.agents.planner_agent.session import PLAN_TURN_ID

        text = body.message.strip()
        if not text:
            raise HTTPException(status_code=400, detail="message is empty")
        if secrecy.holds_key(text, [request.headers.get(name, "") for name in KEY_HEADERS]):
            # Before the lock, the log and the session, so it is kept nowhere.
            return JSONResponse({"error": {"code": "key_in_message", "message": KEY_IN_MESSAGE}}, status_code=400)
        key = own_key(request)
        code, project = own_code(request)
        visitor = must_be_here(request)
        visitor.count_message()
        if not visitor.proven:
            visitors.count_check(address_of(request))  # A message tries out the key too.
        chat = visitor.backend
        async with one_at_a_time(visitor):  # Nothing can change the plan between this check and the turn.
            before = await chat.state()
            from_button = body.plan_id is not None or body.plan_hash is not None
            is_yes = consent.reads_as_yes(text, before)
            if (from_button or is_yes) and not consent.is_waiting(before, body.plan_id or "", body.plan_hash or ""):
                snap = build_snapshot(before, visitor.hub, visitor.messages, book=visitor.ledger)
                return {**snap, "reply": PLAN_CHANGED, "plan_changed": True}
            logger.info("chat turn chars=%s", len(text))
            typed = None
            if is_yes and secret_box.wanted(consent.waiting_plan(before).steps):
                sent = {step: {k: v.get_secret_value() for k, v in fields.items()} for step, fields in (body.secrets or {}).items()}
                typed = secret_box.only_wanted(consent.waiting_plan(before).steps, sent)
                if wrong := secret_box.first_problem(consent.waiting_plan(before).steps, typed):
                    return JSONResponse({"error": {"code": "bad_password", "message": f"{wrong} Nothing was built."}}, status_code=400)
            # The turn wipes `typed`, so the values to hide in its answer are kept here until it is sent.
            hide = tuple(value for fields in (typed or {}).values() for value in fields.values())
            failed = False
            consent.CHECKED.set(is_yes)  # For this request only: the agents take over this answer.
            # When too many others are building, this stops here and the plan still waits.
            with visitors.building() if is_yes else nullcontext():
                try:
                    with visitor.working(key, code, project) as (held, google):
                        reply = await (chat.send(text) if typed is None else chat.send(text, typed))
                except Exception as exc:
                    logger.info("chat turn failed: %s", type(exc).__name__)
                    terminal.problem(f"That message failed: {scrub(str(exc) or type(exc).__name__, hide)}")
                    failed = True
                    then = "Try again in a moment." if is_public() else "Check the terminal for a redacted error, then try again."
                    reply = f"The orchestrator could not finish that turn. {then}"
            visitor.proven = visitor.proven or held.worked or bool(google.worked)
            if held.problem:
                raise key_refused(held.problem)  # The page gives the words back, so nothing is added to the chat.
            session_state = await chat.state()
            code_problem = "expired_token" if google.ran_out else ""
            if code_problem:
                if is_yes and (again := getattr(chat, "offer_again", None)):
                    await again(before)
                    session_state = await chat.state()
                if not is_yes or not _anything_started(session_state):
                    raise Refused(400, code_problem, google_code.WORDS[code_problem])
                reply = f"{reply}\n\n{google_code.GO_ON}"
            planned = session_state.get(PLAN_TURN_ID) != before.get(PLAN_TURN_ID)
            if not is_yes and not planned and consent.waiting_plan(session_state) and (off := getattr(chat, "withdraw", None)):
                await off()  # A change was asked for but never planned, so the old plan must not stay open.
                session_state = await chat.state()
            visitor.proven = visitor.proven or consent.waiting_plan(session_state) is not None
            secrets = (*hide, *secrecy.collect(session_state))
            safe_reply = str(scrub(reply or "", secrets) or "")
            # Read the same way as the agents did: a bare answer can be a password too.
            visitor.messages.append({"role": "user", "text": str(scrub(secrecy.hide_typed(text, before), secrets))})
            visitor.messages.append({"role": "assistant", "text": safe_reply})
            snap = build_snapshot(session_state, visitor.hub, visitor.messages, book=visitor.ledger)
            return {**scrub(snap, hide), "reply": safe_reply, "failed": failed, "code_problem": code_problem}

    @app.get("/dag")
    async def dag(request: Request) -> dict[str, Any]:
        visitor = who(request)
        if visitor is None:
            return _diagram({}, [], False)
        return _diagram(await visitor.backend.state(), visitor.hub.history(), visitor.busy)

    @app.get("/events")
    async def events_stream(request: Request) -> Response:
        visitor = who(request, use=False)
        if visitor is None:
            return Response(status_code=204)  # Tells the browser not to ask again by itself.
        hub = visitor.hub
        queue, past = hub.listen()

        async def generate() -> AsyncIterator[str]:
            try:
                hello = {"kind": "info", "agent": "orchestrator", "message": "event stream ready", "ts": time.time()}
                yield f"event: ready\ndata: {json.dumps(hello)}\n\n"
                for item in past:
                    yield f"data: {json.dumps(item)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    if item is None:
                        break  # This chat has ended.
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
        if is_public():
            raise HTTPException(status_code=404, detail="not found")
        return RedirectResponse(url="/dag-ui/")

    @app.get("/dag-ui/")
    @app.get("/dag-ui/{path:path}")
    async def dag_ui(path: str = "") -> Any:
        if is_public():
            raise HTTPException(status_code=404, detail="not found")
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


def open_port(host: str, port: int) -> socket.socket:
    """This port, or the next one that is free."""
    for number in range(port, min(port + 21, 65536)):
        try:
            return socket.create_server((host, number))
        except OSError:
            continue
    raise SystemExit(f"No free port from {port} on. Try another one: --port 9000")


def when_up(server: Any, url: str, open_page: bool) -> None:
    """Waits until the server answers, then says where it is."""
    while not server.started:
        if server.should_exit:
            return
        time.sleep(0.1)
    terminal.line("🚀", f"Started. Open {url} (Ctrl+C stops it)")
    if open_page and not is_public():
        webbrowser.open(url)
    terminal.google_login()


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Cloud Orchestrator local web app")
    parser.add_argument("--host", default=os.environ.get("UI_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.environ.get("UI_PORT", DEFAULT_PORT)))
    parser.add_argument("--open", action="store_true", help="open the page in the browser")
    parser.add_argument("--verbose", action="store_true", help="show the logs, without secrets")
    args = parser.parse_args(argv)
    if args.host not in LOCAL_HOSTS and not is_public():
        raise SystemExit("Not started: another --host lets other people build with your own Google login. Leave it out, or set PUBLIC=1 so that everybody brings their own.")
    import uvicorn

    terminal.set_up_logs(args.verbose)
    terminal.start()
    terminal.watch_exit()
    events.subscribe(terminal.progress)
    with open_port(args.host, args.port) as port:
        # log_config=None: uvicorn's lines go the same way as ours. A page that listens must not hold up Ctrl+C.
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=args.verbose, proxy_headers=False, timeout_graceful_shutdown=2))
        url = f"http://{args.host}:{port.getsockname()[1]}"
        threading.Thread(target=when_up, args=(server, url, args.open), daemon=True).start()
        try:
            server.run(sockets=[port])
        except KeyboardInterrupt:
            pass
    terminal.line("👋", "Stopped.")


if __name__ == "__main__":
    main()
