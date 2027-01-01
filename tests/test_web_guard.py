"""Who may talk to the web server, and what a browser may do with its pages."""

from __future__ import annotations

import asyncio
import json
import re

import pytest
from fastapi.testclient import TestClient

from orchestrator_core import server
from orchestrator_core.server import PAGES, REPO_ROOT, create_app
from test_visitors import OWN_KEY
from test_web_ui import FakeChat, only_visitor

WEB = REPO_ROOT / "web"


def client(monkeypatch, public_host: str | None = None, base: str = "http://127.0.0.1:8080") -> TestClient:
    monkeypatch.delenv("PUBLIC_HOST", raising=False)
    if public_host is not None:
        monkeypatch.setenv("PUBLIC_HOST", public_host)
    return TestClient(create_app(FakeChat, load_env=False), base_url=base)


@pytest.mark.parametrize("host", ["127.0.0.1:8080", "localhost:8960", "LOCALHOST", "127.0.0.1"])
def test_this_computer_may_open_it(monkeypatch, host):
    assert client(monkeypatch).get("/", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "localhost.evil.example", "127.0.0.1.evil.example", "evil.example:8080", "", "localhost@evil.example"])
def test_any_other_name_is_refused(monkeypatch, host):
    """A web page elsewhere can point its own name at 127.0.0.1. That name gets nothing."""
    page = client(monkeypatch)
    for path in ("/", "/api/snapshot", "/api/config"):
        assert page.get(path, headers={"host": host}).status_code == 403, path
    assert page.post("/api/chat", json={"message": "hi"}, headers={"host": host}).status_code == 403


def test_online_only_the_public_names_work(monkeypatch):
    page = client(monkeypatch, "build.example.com, www.example.com", "https://build.example.com")
    assert page.get("/").status_code == 200
    assert page.get("/", headers={"host": "www.example.com"}).status_code == 200
    assert page.get("/", headers={"host": "localhost"}).status_code == 403
    assert page.get("/health", headers={"host": "10.0.0.7:10000"}).status_code == 200  # The hosting service asks by address.


@pytest.mark.parametrize("origin", ["https://evil.example", "http://127.0.0.1:9999", "http://localhost:8080", "null", ""])
def test_a_post_from_another_site_is_refused(monkeypatch, origin):
    page = client(monkeypatch)
    chat = only_visitor(page).backend
    for path in ("/api/chat", "/api/session/reset"):
        answer = page.post(path, json={"message": "hi"}, headers={"origin": origin})
        assert answer.status_code == 403, path
        assert answer.json()["error"]["message"]
    assert chat.sent == []


def test_a_post_from_our_own_page_or_the_terminal_works(monkeypatch):
    page = client(monkeypatch)
    assert page.post("/api/chat", json={"message": "hi"}, headers={"origin": "http://127.0.0.1:8080"}).status_code == 200
    assert page.post("/api/chat", json={"message": "hi"}).status_code == 200
    assert page.post("/api/chat", json={"message": "hi"}, headers={"sec-fetch-site": "cross-site"}).status_code == 403


@pytest.mark.parametrize("path", [*sorted(PAGES), "/assets/site.js", "/api/config", "/api/snapshot", "/nothing-here", "/dag-ui/"])
def test_every_answer_has_the_safety_headers(monkeypatch, path):
    headers = client(monkeypatch).get(path).headers
    policy = {part.split()[0]: part.split()[1:] for part in headers["content-security-policy"].split(";")}
    assert policy["default-src"] == ["'none'"]
    assert policy["frame-ancestors"] == ["'none'"]
    assert "'unsafe-inline'" not in policy["script-src"] and "'unsafe-eval'" not in policy["script-src"]
    if path != "/dag-ui/":
        assert policy["script-src"] == ["'self'"] == policy["connect-src"] == policy["font-src"]
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"


def test_a_refusal_has_the_headers_too(monkeypatch):
    headers = client(monkeypatch).get("/", headers={"host": "evil.example"}).headers
    assert "frame-ancestors 'none'" in headers["content-security-policy"]


def test_nothing_on_the_pages_loads_from_another_site():
    for path in [*WEB.glob("*.html"), *(WEB / "assets").glob("*.css")]:
        text = path.read_text(encoding="utf-8")
        loads = re.findall(r'<(?:link|script|img|source|iframe)\b[^>]*?(?:href|src)="([^"]+)"', text) + re.findall(r"url\(([^)]+)\)", text)
        assert all(re.match(r"""["']?(?:/assets/|data:,|#)""", link) for link in loads), (path.name, loads)


def test_the_fonts_come_with_their_licence():
    fonts = WEB / "assets" / "fonts"
    css = (WEB / "assets" / "style.css").read_text(encoding="utf-8")
    named = set(re.findall(r'url\("/assets/fonts/([^"]+)"\)', css))
    assert named == {p.name for p in fonts.glob("*.woff2")} and named
    for font in ("BricolageGrotesque", "Figtree"):
        assert any(name.startswith(font) for name in named)
        assert "SIL OPEN FONT LICENSE Version 1.1" in (fonts / f"{font}-OFL.txt").read_text(encoding="utf-8")


def test_the_diagram_page_stays_on_this_computer(monkeypatch):
    """It loads its drawing code from another site, so it is not served online."""
    monkeypatch.setenv("PUBLIC", "1")
    page = client(monkeypatch)
    for path in ("/dag-ui", "/dag-ui/", "/dag-ui/dag.js", "/docs", "/redoc", "/openapi.json"):
        assert page.get(path, follow_redirects=False).status_code == 404, path


# --- /api/config ---


def test_config_answers_whatever_happens_to_the_chat(monkeypatch):
    class Broken(FakeChat):
        async def start(self):
            raise RuntimeError("no")

        async def state(self):
            raise RuntimeError("no")

    monkeypatch.delenv("PUBLIC", raising=False)
    monkeypatch.delenv("PUBLIC_HOST", raising=False)
    with TestClient(create_app(Broken, load_env=False), base_url="http://localhost") as page:
        assert page.get("/api/config").json() == {
            "public": False, "needs_key": False, "needs_gcp": False,
            "limits": {"message": 8000},
            "features": {"cleanup": True, "keys": True, "google": True},
        }


def test_online_config_asks_for_the_visitors_own_accounts(monkeypatch):
    monkeypatch.setenv("PUBLIC", "1")
    config = client(monkeypatch).get("/api/config").json()
    assert (config["public"], config["needs_key"], config["needs_gcp"]) == (True, True, True)


def test_a_feature_is_on_when_its_route_exists(monkeypatch):
    page = client(monkeypatch)
    monkeypatch.setitem(server.FEATURES, "google", "/api/not-there-yet")
    assert page.get("/api/config").json()["features"] == {"cleanup": True, "keys": True, "google": False}


# --- plain errors ---


def test_a_message_that_is_too_long_says_so_and_is_not_repeated(monkeypatch):
    answer = client(monkeypatch).post("/api/chat", json={"message": "PLANTED " * 1100})
    assert answer.status_code == 422
    assert answer.json() == {"error": {"code": "too_long", "message": "That message is too long. Keep it under 8,000 characters."}}
    other = client(monkeypatch).post("/api/chat", json={"message": ["PLANTED"]})
    assert other.status_code == 422 and other.json()["error"]["message"] and "PLANTED" not in other.text


@pytest.mark.parametrize("public, words", [("", "Check the terminal"), ("1", "Try again in a moment")])
def test_only_a_local_visitor_is_sent_to_the_terminal(monkeypatch, public, words):
    monkeypatch.setenv("PUBLIC", public)
    page = client(monkeypatch, base=f"http{'s' if public else ''}://127.0.0.1:8080")  # Online the cookie needs https.

    async def broken(_text):
        raise RuntimeError("no")

    only_visitor(page).backend.send = broken
    body = page.post("/api/chat", json={"message": "photos"}, headers=OWN_KEY).json()
    assert words in body["reply"] and body["failed"] is True
    assert ("terminal" in body["reply"]) is (public == "")


# --- a body that is too big ---


@pytest.mark.parametrize("length", [True, False])
def test_a_body_that_is_too_big_is_refused_before_it_is_read(monkeypatch, length):
    """120 MB used to be read whole, before anything was checked."""
    app, read, sent = client(monkeypatch).app, [], []
    size = 1200 * 100_000

    async def receive():
        read.append(1)
        return {"type": "http.request", "body": b"a" * 100_000, "more_body": len(read) < 1200}

    async def send(message):
        sent.append(message)

    headers = [(b"host", b"127.0.0.1:8080"), (b"content-type", b"application/json")] + ([(b"content-length", str(size).encode())] if length else [])
    scope = {"type": "http", "method": "POST", "path": "/api/chat", "raw_path": b"/api/chat", "query_string": b"", "headers": headers, "client": ("127.0.0.1", 1)}
    asyncio.run(app(scope, receive, send))
    assert sent[0]["status"] == 413 and len(read) <= (0 if length else 2)
    assert json.loads(sent[1]["body"])["error"]["code"] == "too_big"
    assert (b"x-content-type-options", b"nosniff") in sent[0]["headers"]


def test_the_biggest_password_our_page_can_send_still_fits(monkeypatch):
    from orchestrator_core.web_guard import MAX_BODY

    body = {"message": "é" * server.MAX_MESSAGE, "plan_id": "a" * 32, "plan_hash": "a" * 64, "secrets": {"s1": {"value": "\n" * server.MAX_SECRET}}}
    sent = json.dumps(body, ensure_ascii=False).encode()
    assert len(sent) <= MAX_BODY < 200_000
    answer = client(monkeypatch).post("/api/chat", content=sent, headers={"Content-Type": "application/json"})
    assert answer.status_code == 200


def test_health_tells_no_version_online(monkeypatch):
    assert client(monkeypatch).get("/health").json()["adk"]
    monkeypatch.setenv("PUBLIC", "1")
    assert client(monkeypatch).get("/health").json() == {"ok": True}
