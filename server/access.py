"""
Keeps the app private to this computer, and enforces a strict watch/control boundary for paired
remote devices (phones/tablets on your LAN).

PC (loopback) clients:
  - Protected against DNS rebinding and cross-origin website CSRF.
  - Full control over projects, files, settings, presets, review, and export.

Remote (non-loopback) clients:
  - Must pair once with the 6-digit code shown on the PC (HttpOnly SameSite=Strict cookie).
  - Strictly limited to an explicit allowlist: status, queue, thumbnails, run summaries,
    live WebSocket updates, pause/resume, Stop, and Cancel shutdown.
  - Every PC-only route (files, paths, settings, presets, delete, review, export) is refused
    on the server itself with HTTP 403.
"""

from __future__ import annotations

import ipaddress
import json
import os
import socket
from http.cookies import SimpleCookie
from typing import Optional, Tuple
from urllib.parse import urlsplit

from .remote import PAIR_COOKIE, remote_manager

LOOPBACK = {"localhost", "127.0.0.1", "::1"}
LOOPBACK_IPS = {"127.0.0.1", "::1", "testclient"}
DEV_PAGE = {"http://localhost:5173", "http://127.0.0.1:5173"}  # npm run dev
HOST_ENV = "FRAMEALIGNER_HOST"  # set by app.py from --host

# Routes a remote device may call WITHOUT pairing yet
REMOTE_PUBLIC_API = {
    ("GET", "/api/remote/status"),
    ("POST", "/api/remote/pair"),
}

# Routes a PAIRED remote device may call (everything else is PC-only -> 403)
REMOTE_ALLOWED_API = {
    ("GET", "/api/health"),
    ("GET", "/api/queue"),
    ("GET", "/api/preview/thumb"),
    ("GET", "/api/projects/summary"),
    ("GET", "/api/projects/summary/image"),
    ("GET", "/api/remote/status"),
    ("POST", "/api/remote/pair"),
    ("POST", "/api/jobs/pause"),
    ("POST", "/api/jobs/resume"),
    ("POST", "/api/jobs/cancel"),
    ("POST", "/api/shutdown/cancel"),
}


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
        own = socket.gethostname().lower()
        return _is_ip(name) or name in (own, f"{own}.local")
    return name == served


def is_loopback_client(scope) -> bool:
    """True when the TCP peer is this PC itself (or TestClient's default loopback peer)."""
    client = scope.get("client")
    if not client or not client[0]:
        return True
    ip = str(client[0]).strip().lower()
    if ip in LOOPBACK_IPS:
        return True
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def extract_remote_token(headers: dict) -> Optional[str]:
    """Read paired device token from HttpOnly cookie (or X-Remote-Token header)."""
    if headers.get("x-remote-token"):
        return headers["x-remote-token"].strip()
    raw_cookie = headers.get("cookie")
    if not raw_cookie:
        return None
    jar = SimpleCookie()
    try:
        jar.load(raw_cookie)
    except Exception:
        return None
    morsel = jar.get(PAIR_COOKIE)
    return morsel.value.strip() if morsel else None


def refusal_with_status(scope) -> Optional[Tuple[int, str]]:
    """Return (http_status, reason) if refused, or None if allowed."""
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    host = headers.get("host", "").lower()
    if not _known_host(_hostname(host)):
        return 403, "FrameAligner only answers on this computer's own address."

    path = scope["path"]
    is_api_or_ws = path.startswith(("/api", "/ws"))
    if is_api_or_ws:
        origin = headers.get("origin", "").lower()
        if origin and origin not in DEV_PAGE and urlsplit(origin).netloc != host:
            return 403, "Requests from other websites are blocked."
        if not origin and headers.get("sec-fetch-site", "none") not in ("same-origin", "none"):
            return 403, "Requests from other websites are blocked."

    # Loopback PC gets full access
    if is_loopback_client(scope):
        return None

    # Non-loopback (phone/tablet on LAN): static SPA assets are served so it can show pairing/watch UI
    if not is_api_or_ws:
        return None

    method = str(scope.get("method", "GET")).upper() if scope["type"] == "http" else "WS"
    if scope["type"] == "http" and (method, path) in REMOTE_PUBLIC_API:
        return None

    tok = extract_remote_token(headers)
    if not remote_manager.is_valid_token(tok):
        return 401, "Enter the 6-digit code shown on your PC to connect."

    if scope["type"] == "websocket" and path == "/ws":
        return None

    if scope["type"] == "http" and (method, path) in REMOTE_ALLOWED_API:
        return None

    return 403, "This action is only allowed on the computer running FrameAligner."


def refusal(scope) -> Optional[str]:
    """Why this request is refused, or None if it's fine (backward-compatible helper)."""
    res = refusal_with_status(scope)
    return res[1] if res else None


class LocalOnly:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        res = refusal_with_status(scope) if scope["type"] in ("http", "websocket") else None
        if res is None:
            return await self.app(scope, receive, send)
        status, reason = res
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008, "reason": reason})
        body = json.dumps({"detail": reason}).encode()
        await send({
            "type": "http.response.start", "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        })
        await send({"type": "http.response.body", "body": body})
