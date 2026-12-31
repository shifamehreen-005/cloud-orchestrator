"""The public pages: served correctly, self-contained, and careful with keys."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from orchestrator_core.server import PAGES, REPO_ROOT, create_app
from test_web_ui import FakeChat

WEB = REPO_ROOT / "web"
ASSETS = WEB / "assets"
SCRIPTS = sorted(ASSETS.glob("*.js"))
TYPES = {".js": "text/javascript", ".css": "text/css", ".json": "application/json"}


@pytest.fixture()
def client():
    with TestClient(create_app(FakeChat(), load_env=False)) as test_client:
        yield test_client


@pytest.mark.parametrize("path", sorted(PAGES))
def test_page_is_served_and_self_contained(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    html = response.text
    assert len(re.findall(r"<h1\b", html)) == 1
    assert html.count('aria-current="page"') == 1

    scripts = re.findall(r"<script\b[^>]*>", html)
    assert scripts == ['<script type="module" src="/assets/site.js">']
    sheets = re.findall(r'<link rel="stylesheet" href="([^"]+)"', html)
    assert [s for s in sheets if not s.startswith("https://fonts.googleapis.com/")] == ["/assets/style.css"]
    assert not re.search(r"<(iframe|img|object|embed)\b", html)
    assert not re.search(r"\son\w+=", html)

    for link in re.findall(r'<a [^>]*href="(/[^"]*)"', html):
        assert client.get(link).status_code == 200, link


@pytest.mark.parametrize("name", sorted(p.name for p in ASSETS.iterdir()))
def test_asset_is_served_with_the_right_type(client, name):
    response = client.get(f"/assets/{name}")
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == TYPES["." + name.rsplit(".", 1)[1]]


def test_only_the_assets_folder_is_public(client):
    for path in ("/static/index.html", "/assets/../index.html", "/assets/%2e%2e/tests/index.js", "/web/tests/index.js"):
        assert client.get(path).status_code == 404, path


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_never_store_or_log_or_inject(script):
    code = script.read_text(encoding="utf-8")
    for banned in (
        "localStorage", "sessionStorage", "indexedDB", "document.cookie",
        "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
    ):
        assert banned not in code, banned
    # The address https://console.cloud.google.com is fine; logging is not.
    assert not re.search(r"(?<!//)console\s*[.\[]", code)
    for source in re.findall(r"""(?:\bfrom\s+|\bimport\s+|\bimport\s*\(\s*)["']([^"']+)["']""", code):
        assert source.startswith("./"), source


def test_messages_from_describe_can_never_start_a_build():
    """The page promises "This only makes a plan", so the planner must obey its note."""
    from cloud_orchestrator.agents.planner_agent import planner

    line = re.search(r'PLAN_ONLY_NOTE = "([^"]+)"', (ASSETS / "steps.js").read_text(encoding="utf-8"))
    note = line.group(1).replace("\\n", "\n")
    for text in ("Create a bucket now", "build it", "yes", "please create it"):
        message = text + note
        assert planner._decide_create_resources(message, planner._create_intent(message, ""), True, True) is False
    assert planner._decide_create_resources("yes", planner._create_intent("yes", ""), True, False) is True


def test_results_file_has_every_part():
    data = json.loads((ASSETS / "results.json").read_text(encoding="utf-8"))
    assert data["summary"]
    assert [p["name"] for p in data["parts"]] == [
        "Real chats", "Planner", "Guard", "Worker", "Cloud services", "Your keys", "Website", "Whole journey",
    ]
    for part in data["parts"]:
        assert all(part[key] for key in ("tag", "how", "what", "gap"))
