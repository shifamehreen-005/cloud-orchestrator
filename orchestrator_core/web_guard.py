"""Who may talk to the web server, and the safety headers on everything it sends."""

from __future__ import annotations

import os
from ipaddress import ip_address, ip_network
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})
_READS = frozenset({"GET", "HEAD", "OPTIONS"})
# The most our own page sends: one password of 65,536 signs, which can take two bytes each, and the longest message.
MAX_BODY = 160 * 1024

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


def address_of(request: Any) -> str:
    """Where the visitor is, to count what comes from one place. It is never a proof of who somebody is.

    Render puts Cloudflare in front of every site, and a site there can't be reached in another way:
    https://render.com/docs/ddos-protection and https://render.com/docs/web-services#port-binding
    Cloudflare writes CF-Connecting-IP itself. X-Forwarded-For can start with anything the visitor sent, so it is not used.
    https://developers.cloudflare.com/fundamentals/reference/http-headers/
    The header counts only online (PUBLIC=1). At a host without Cloudflare a visitor can make it up. Then only
    the limits for the whole site are left.
    """
    connected = request.client.host if request.client else ""
    try:
        address = ip_address(request.headers.get("cf-connecting-ip", "") if is_public() else "")
    except ValueError:
        return connected
    return str(address) if address.version == 4 else str(ip_network((address, 64), strict=False))  # One home has a whole block.


async def _small_body(headers: Headers, receive: Callable[[], Any]) -> Optional[bytes]:
    """The whole body, or None as soon as it is too big. A body does not have to say how long it is."""
    length = headers.get("content-length", "")
    if length.isdigit() and int(length[:20]) > MAX_BODY:
        return None
    body = bytearray()
    while True:
        message = await receive()
        body += message.get("body", b"")
        if message["type"] != "http.request" or len(body) > MAX_BODY:
            return None  # The visitor left, or it is too much.
        if not message.get("more_body"):
            return bytes(body)


def _once_more(body: bytes, receive: Callable[[], Any]) -> Callable[[], Any]:
    """Gives the body that was read to the app. After it comes only the news that the visitor left."""
    unread = [{"type": "http.request", "body": body, "more_body": False}]

    async def read() -> Any:
        return unread.pop() if unread else await receive()

    return read


def _cookie(name: str, headers: Headers) -> str:
    return f"{cookie_name(headers)}={name}; Path=/; HttpOnly; SameSite=Strict{'; Secure' if is_public() else ''}"


class WebGuard:
    """Refuses unknown Host names, changes asked for by another site, and bodies that are too big."""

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
        if scope["method"] not in _READS:
            body = await _small_body(headers_in, receive)
            if body is None:
                answer = JSONResponse({"error": {"code": "too_big", "message": "That is too much at once. Make it shorter and send it again."}}, status_code=413)
                return await answer(scope, receive, send_with_headers)
            receive = _once_more(body, receive)
        return await self.app(scope, receive, send_with_headers)

    def _refusal(self, method: str, path: str, headers: Headers) -> str:
        host = headers.get("host", "")
        # /health tells nothing about a visitor, and a hosting service asks for it by address.
        if path != "/health" and _host_name(host) not in self.hosts:
            return "This address is not allowed. Set PUBLIC_HOST to the name of the site."
        if method in _READS:
            return ""
        origin = headers.get("origin")  # Browsers always send it with a change. A terminal sends none.
        if (origin is not None and urlsplit(origin).netloc.lower() != host.strip().lower()) or headers.get("sec-fetch-site") == "cross-site":
            return "Another website asked for this, so nothing was done."
        return ""
