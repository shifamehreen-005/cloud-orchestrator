#!/usr/bin/env python
"""Live smoke test: one real chat turn through the orchestrator agent.

This is the fast way to reproduce what `adk web cloud_orchestrator/agents` does,
without a browser. It calls real Vertex AI and, for a create prompt, real Google
Cloud. Keep the prompt plan-only unless you mean it.

Usage (from the repository root):

    python scripts/live_smoke.py
    python scripts/live_smoke.py "make me a bucket for photos in us-central1"
    python scripts/live_smoke.py --model-only
"""

from __future__ import annotations

import argparse
import asyncio
import os
import pathlib
import sys
import traceback

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from cloud_orchestrator.load_env import load_repo_env
from orchestrator_core import terminal

DEFAULT_PROMPT = "I need a storage bucket for photos in us-central1. Just plan it, do not create anything."


def _check_model() -> int:
    """One bare Vertex call. Separates 'bad model id' from 'bad agent wiring'."""
    from google import genai

    project = os.getenv("GOOGLE_CLOUD_PROJECT")
    location = os.getenv("GOOGLE_CLOUD_LOCATION") or "global"
    from cloud_orchestrator.models import model_name

    model = model_name()
    print(f"project={project} location={location} model={model}")
    client = genai.Client(vertexai=True, project=project, location=location)
    response = client.models.generate_content(model=model, contents="Say OK.")
    print(f"model replied: {response.text!r}")
    return 0


STATE_KEYS = (
    "needs_clarification",
    "create_resources",
    "guard_status",
    "planned_tool_calls",
    "worker_results",
    "created_resources",
)


async def _run_turns(prompts: list[str]) -> int:
    from google.genai import types

    from cloud_orchestrator.adk_runtime import make_runner
    from cloud_orchestrator.agents.orchestrator.agent import root_agent
    from orchestrator_core import secrecy, secret_box

    runner = make_runner(root_agent, "cloud_orchestrator")
    session = await runner.session_service.create_session(
        app_name="cloud_orchestrator", user_id="smoke"
    )

    state: dict = {}
    for prompt in prompts:
        print(f"\n--- user ---\n{secrecy.hide_typed(prompt, state)}\n")
        typed = secret_box.ask_in_terminal(prompt, state)
        message = types.Content(role="user", parts=[types.Part(text=prompt)])
        with secret_box.holding(typed or {}):
            async for event in runner.run_async(
                user_id="smoke", session_id=session.id, new_message=message
            ):
                author = getattr(event, "author", "?")
                parts = (getattr(event.content, "parts", None) or []) if event.content else []
                for part in parts:
                    if getattr(part, "function_call", None):
                        call = part.function_call
                        print(f"[{author}] -> tool {call.name}({dict(call.args or {})})")
                    if getattr(part, "function_response", None):
                        response = part.function_response
                        print(f"[{author}] <- {response.name} returned {response.response}")
                    if getattr(part, "text", None):
                        print(f"[{author}] {part.text}")
                if getattr(event, "error_message", None):
                    print(f"[{author}] ERROR {event.error_code}: {event.error_message}")

        final = await runner.session_service.get_session(
            app_name="cloud_orchestrator", user_id="smoke", session_id=session.id
        )
        state = final.state or {}
        print("\n--- session state ---")
        for key in STATE_KEYS:
            if key in state:
                print(f"  {key} = {state[key]}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "prompt",
        nargs="*",
        help="One or more turns. Each is sent to the same session, in order.",
    )
    parser.add_argument(
        "--model-only",
        action="store_true",
        help="Only check that MODEL answers on Vertex, then stop.",
    )
    args = parser.parse_args()

    load_repo_env()
    try:
        if args.model_only:
            return _check_model()
        terminal.start()
        terminal.watch_exit()
        return asyncio.run(_run_turns(args.prompt or [DEFAULT_PROMPT]))
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
