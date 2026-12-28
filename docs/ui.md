# Web UI

Cloud Orchestrator has two local chat surfaces. Both run on your machine, against your own Google Cloud login. Neither is a public hosted app.

## Results and progress app

This is the day-to-day UI: chat on the left, live run details on the right.

```bash
python -m pip install -r requirements.txt
python -m pip install -e .
python -m orchestrator_core.server
```

Open [http://127.0.0.1:8080](http://127.0.0.1:8080).

Optional flags:

```bash
python -m orchestrator_core.server --host 127.0.0.1 --port 8080
```

`UI_HOST` and `UI_PORT` set the same values.

The first screen says what to type and offers three example prompts. After you send a message:

| Tab | What it shows |
| --- | --- |
| Progress | Live timeline of planner, guard, and worker events from the event bus. |
| Diagram | Interactive diagram from `web/dag/` (`/dag-ui/`, which reads `GET /dag`). If no plan exists yet, the tab shows an empty state. |
| Results | One card per resource: name, purpose, status, cost badge, console link, copy buttons. |
| Cleanup | `python scripts/cleanup.py --prefix <prefix>` once a plan has a name prefix. The script asks before it deletes. |

The backend is FastAPI. It wraps the installed ADK runner (`google.adk.runners.InMemoryRunner.run_async` in google-adk 2.17.1) and streams `orchestrator_core.events` on `GET /events` as Server-Sent Events. The chat reply is the orchestrator speak node only. A paid or destructive tool pause sets `awaiting_confirmation` and the page shows Approve and Decline.

Useful routes:

| Route | Role |
| --- | --- |
| `GET /` | The single page. |
| `POST /api/chat` | Send one user message. |
| `GET /api/snapshot` | Current chat, progress, results, diagram, cleanup. |
| `GET /events` | SSE stream of the event bus. |
| `GET /dag` | Diagram payload. Degrades if `orchestrator_core.dag` is missing. |
| `POST /api/session/reset` | Start a fresh in-memory session. |

The server binds to localhost by default. Replies, snapshots, events, and logs go through secret redaction. Do not paste real passwords into screenshots.

## Developer UI (`adk web`)

`adk web` stays available for inspecting agents:

```bash
adk web cloud_orchestrator/agents
```

ADK 2.17.1 serves that UI at [http://127.0.0.1:8000](http://127.0.0.1:8000) by default. The app list shows only `orchestrator`. Chat through that workflow. Use this when you need the raw ADK session view. Use `python -m orchestrator_core.server` when you want progress, results cards, and the cleanup command. For an offline smoke check, set `FAKE_LLM=1` in the process environment. Do not put `FAKE_LLM` in `.env`.

The two servers use different default ports, so they can run together.

## Manual UI check

Playwright is not installed in this environment, so there is no headless browser smoke test. After the server starts:

1. Open `http://127.0.0.1:8080`. Confirm the empty state, the “what to type” copy, and three example prompts.
2. Click an example. Confirm it fills the chat box.
3. Send a plan-only message. Confirm a reply appears on the left and Progress updates if events were emitted.
4. Open Diagram. With no `web/dag/` install, confirm the empty state or Mermaid text, and no crash. After U3 is merged, confirm the interactive graph loads in the Diagram tab.
5. After a create turn, open Results. Confirm resource cards, cost badges, console links, and copy buttons.
6. Open Cleanup. Confirm the cleanup command uses the plan prefix and the copy button works.
7. Confirm no password or secret value appears in the chat, tabs, or browser network responses.
8. Start `adk web cloud_orchestrator/agents` and confirm the developer UI still loads.

## Tests

```bash
python -m pytest -q tests/test_web_ui.py
```

These tests use a fake chat backend and fake events. They do not call Gemini or Google Cloud.
