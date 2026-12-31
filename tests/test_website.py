"""The public pages: served correctly, self-contained, and careful with keys."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from orchestrator_core.server import PAGES, REPO_ROOT, create_app
from orchestrator_core.testing import fake_runner
from test_web_ui import BUCKET_PLAN, FakeChat, _happy_cloud, scripted_server, yes_to

WEB = REPO_ROOT / "web"
ASSETS = WEB / "assets"
SCRIPTS = sorted(ASSETS.glob("*.js"))
TYPES = {".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".woff2": "font/woff2", ".txt": "text/plain"}


@pytest.fixture()
def client():
    with TestClient(create_app(FakeChat, load_env=False)) as test_client:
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
    assert sheets == ["/assets/style.css"]
    assert not re.search(r"<(iframe|img|object|embed)\b", html)
    assert not re.search(r"\son\w+=", html)

    for link in re.findall(r'<a [^>]*href="(/[^"]*)"', html):
        assert client.get(link).status_code == 200, link


@pytest.mark.parametrize("name", sorted(p.relative_to(ASSETS).as_posix() for p in ASSETS.rglob("*") if p.is_file()))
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
        "localStorage", "indexedDB", "document.cookie",
        "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
    ):
        assert banned not in code, banned
    # Only the list of pieces may be saved, and only for this tab. web/tests/memory.test.js checks what goes in.
    assert ("sessionStorage" in code) is (script.name == "memory.js")
    # The address https://console.cloud.google.com is fine; logging is not.
    assert not re.search(r"(?<!//)console\s*[.\[]", code)
    for source in re.findall(r"""(?:\bfrom\s+|\bimport\s+|\bimport\s*\(\s*)["']([^"']+)["']""", code):
        assert source.startswith("./"), source


@pytest.mark.parametrize("text", ["yes", "build it", "Create a bucket now", "yes, I accept the cost", "sí"])
def test_the_first_message_never_builds(monkeypatch, text):
    chat = scripted_server(monkeypatch, [BUCKET_PLAN])
    with fake_runner() as cloud, TestClient(chat) as client:
        _happy_cloud(cloud)
        first = client.post("/api/chat", json={"message": text}).json()
        assert first["results"] == []
        assert not [c for c in cloud.commands if "create" in c]
        if first["plan_steps"]:
            assert first["agree_text"] == "yes"
            built = client.post("/api/chat", json=yes_to(first)).json()
            assert [r["status"] for r in built["results"]] == ["created"]
            assert built["agree_text"] == ""


def test_only_the_yes_button_sends_an_approval():
    """Describe holds back every word the server could read as a yes. The button sends agree_text."""
    from cloud_orchestrator.agents import consent

    build = (ASSETS / "build.js").read_text(encoding="utf-8")
    steps = (ASSETS / "steps.js").read_text(encoding="utf-8")
    assert "PLAN_ONLY_NOTE" not in build + steps
    assert build.count("api.chat(") == 1
    assert re.findall(r"\bturn\((.+), S\.plan, secrets\);", build) == ["S.plan.agree_text"]
    assert re.findall(r"^ +turn\((.+)\);", build, re.M) == ["text, null", "S.plan.agree_text, S.plan, secrets"]
    known = set(re.search(r'YES_WORDS = new Set\("([^"]+)"', steps).group(1).split())
    said = re.findall(r"[a-z]+", re.sub(r"\(\?:|\?", " ", f"{consent._YES} {consent._POLITE}"))
    # "approved?" and "costs?" have an optional last letter.
    said += "approve approved i we accept the cost costs acepto el los coste autorizo apruebo all everything todo todos todas".split()
    assert set(said) <= known


def test_results_file_has_every_part():
    data = json.loads((ASSETS / "results.json").read_text(encoding="utf-8"))
    assert data["summary"]
    assert [p["name"] for p in data["parts"]] == [
        "Real chats", "Your yes", "Planner", "Guard", "Worker", "Chat replies", "Cloud services", "Website", "Real browser",
        "Secrets", "Whole journey", "Upkeep", "Real builds", "Your keys",
    ]
    for part in data["parts"]:
        assert all(part[key] for key in ("tag", "how", "what", "gap"))


def test_the_sources_page_promises_no_test_against_one_agent():
    assert "one agent" not in (ASSETS.parent / "sources.html").read_text(encoding="utf-8").lower()
