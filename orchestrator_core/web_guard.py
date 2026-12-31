"""Who may talk to the web server, and the safety headers on everything it sends."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})

_PAGE_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
# The developer's diagram page loads its drawing code from here. It is not served online.
_DIAGRAM_POLICY = (
    "default-src 'none'; script-src 'self' https://cdn.jsdelivr.net; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def is_public() -> bool:
    """True when the site is online for anyone (PUBLIC=1)."""
    return (os.environ.get("PUBLIC") or "").strip().lower() in {"1", "true", "yes", "on"}


def allowed_hosts() -> frozenset[str]:
    """The names in PUBLIC_HOST (split by commas), or this computer's own when it is not set."""
    named = frozenset(name.strip().lower() for name in (os.environ.get("PUBLIC_HOST") or "").split(",")) - {""}
    return named or LOCAL_HOSTS


def _host_name(host: str) -> str:
    name, _, port = host.strip().lower().partition(":")
    return name if not port or port.isdigit() else ""


def cookie_name(headers: Headers) -> str:
    """Browsers keep one cookie jar for all ports of a computer, so two local servers need two names."""
    if is_public():
        return "__Host-chat"  # Browsers take this name only from the site itself, over https.
    port = headers.get("host", "").rpartition(":")[2]
    return f"chat_{port}" if port.isdigit() else "chat"


def _cookie(name: str, headers: Headers) -> str:
    return f"{cookie_name(headers)}={name}; Path=/; HttpOnly; SameSite=Strict{'; Secure' if is_public() else ''}"


class WebGuard:
    """Refuses unknown Host names and changes asked for by another site."""

    def __init__(self, app: Any, hosts: frozenset[str]) -> None:
        self.app, self.hosts = app, hosts

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]

        headers_in = Headers(scope=scope)

        async def send_with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = _DIAGRAM_POLICY if path.startswith("/dag-ui/") else _PAGE_POLICY
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                if path == "/dag" or path.startswith("/api/"):
                    headers["Cache-Control"] = "no-store"  # It is about one visitor.
                if name := scope.get("state", {}).get("new_visitor"):
                    headers.append("Set-Cookie", _cookie(name, headers_in))
            await send(message)

        refusal = self._refusal(scope["method"], path, headers_in)
        if refusal:
            answer = JSONResponse({"error": {"code": "refused", "message": refusal}}, status_code=403)
            return await answer(scope, receive, send_with_headers)
        return await self.app(scope, receive, send_with_headers)

    def _refusal(self, method: str, path: str, headers: Headers) -> str:
        host = headers.get("host", "")
        # /health tells nothing about a visitor, and a hosting service asks for it by address.
        if path != "/health" and _host_name(host) not in self.hosts:
            return "This address is not allowed. Set PUBLIC_HOST to the name of the site."
        if method in {"GET", "HEAD", "OPTIONS"}:
            return ""
        origin = headers.get("origin")  # Browsers always send it with a change. A terminal sends none.
        if (origin is not None and urlsplit(origin).netloc.lower() != host.strip().lower()) or headers.get("sec-fetch-site") == "cross-site":
            return "Another website asked for this, so nothing was done."
        return ""
