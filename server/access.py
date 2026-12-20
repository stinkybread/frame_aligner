"""
Keeps the app private to this computer.

FrameAligner can read images, move files and open folders, so only its own page may ask it to.
Without this, any website open in the same browser could send it requests.
"""

from __future__ import annotations

import ipaddress
import json
import os
import socket
from urllib.parse import urlsplit

LOOPBACK = {"localhost", "127.0.0.1", "::1"}
DEV_PAGE = {"http://localhost:5173", "http://127.0.0.1:5173"}  # npm run dev
HOST_ENV = "FRAMEALIGNER_HOST"  # set by app.py from --host


def _hostname(netloc: str) -> str:
    try:
        return (urlsplit(f"//{netloc}").hostname or "").lower()
    except ValueError:
        return ""


def _is_ip(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def _known_host(name: str) -> bool:
    if name in LOOPBACK:
        return True
    served = os.environ.get(HOST_ENV, "").lower()
    if not served or served in LOOPBACK:
        return False
    if served in ("0.0.0.0", "::"):
        # Opened to the network on purpose: reachable by address or by this computer's own name.
        # A hostile site can only point a name of its own here, and that name is refused.
        own = socket.gethostname().lower()
        return _is_ip(name) or name in (own, f"{own}.local")
    return name == served


def refusal(scope) -> str | None:
    """Why this request is refused, or None if it's fine."""
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    host = headers.get("host", "").lower()
    if not _known_host(_hostname(host)):
        return "FrameAligner only answers on this computer's own address."
    if not scope["path"].startswith(("/api", "/ws")):
        return None
    origin = headers.get("origin", "").lower()
    if origin and origin not in DEV_PAGE and urlsplit(origin).netloc != host:
        return "Requests from other websites are blocked."
    if not origin and headers.get("sec-fetch-site", "none") not in ("same-origin", "none"):
        return "Requests from other websites are blocked."
    return None


class LocalOnly:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        reason = refusal(scope) if scope["type"] in ("http", "websocket") else None
        if reason is None:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008, "reason": reason})
        body = json.dumps({"detail": reason}).encode()
        await send({
            "type": "http.response.start", "status": 403,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        })
        await send({"type": "http.response.body", "body": body})
