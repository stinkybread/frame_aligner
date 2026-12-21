"""
Discord webhook and Telegram bot notifications (zero external dependencies).

Always sends with a strict timeout on a background thread so an offline PC never stalls the queue
or delays an armed shutdown. Only the summary picture and text numbers are sent.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Optional

from .remote import remote_manager

HTTP_TIMEOUT = 10.0


def _multipart(fields: dict, file_field: str, filename: str, file_bytes: bytes, mime: str = "image/png") -> tuple[bytes, str]:
    boundary = f"----FrameAligner{uuid.uuid4().hex}"
    parts = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n".encode("utf-8")
        )
    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
        f"Content-Type: {mime}\r\n\r\n".encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _http_post(url: str, body: bytes, content_type: str, timeout: float = HTTP_TIMEOUT) -> tuple[bool, str]:
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": content_type, "User-Agent": "FrameAligner/1.4"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return False, f"HTTP {exc.code}: {detail}"
    except Exception as exc:
        return False, str(exc)


def send_discord(webhook_url: str, title: str, body: str, image_path: Optional[Path] = None) -> tuple[bool, str]:
    """Send a Discord webhook message, attaching summary.png when present."""
    url = (webhook_url or "").strip()
    if not url:
        return False, "No Discord webhook link is set."
    content = f"**{title}**\n{body}" if title else body
    if image_path and image_path.is_file():
        payload = json.dumps({"content": content})
        raw, ctype = _multipart(
            {"payload_json": payload},
            "files[0]",
            image_path.name,
            image_path.read_bytes(),
            "image/png",
        )
        return _http_post(url, raw, ctype)
    raw = json.dumps({"content": content}).encode("utf-8")
    return _http_post(url, raw, "application/json")


def detect_telegram_chat(token: str) -> tuple[Optional[str], str]:
    """Read getUpdates to find the user's chat ID after they message their bot once."""
    tok = (token or "").strip()
    if not tok:
        return None, "Paste your Telegram bot token first."
    url = f"https://api.telegram.org/bot{tok}/getUpdates?limit=20"
    req = urllib.request.Request(url, headers={"User-Agent": "FrameAligner/1.4"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        return None, f"Could not reach Telegram: {exc}"
    if not data.get("ok"):
        return None, data.get("description") or "Telegram rejected the token."
    results = data.get("result") or []
    for upd in reversed(results):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if chat.get("id") is not None:
            return str(chat["id"]), chat.get("username") or chat.get("first_name") or str(chat["id"])
    return None, "No messages found yet. Open your bot in Telegram, send it 'hi', then click Find chat again."


def send_telegram(token: str, chat_id: str, title: str, body: str, image_path: Optional[Path] = None) -> tuple[bool, str]:
    """Send a Telegram photo (with summary.png) or text message."""
    tok = (token or "").strip()
    cid = str(chat_id or "").strip()
    if not tok or not cid:
        return False, "Set both your Telegram bot token and chat ID first."
    text = f"{title}\n{body}" if title else body
    if image_path and image_path.is_file():
        url = f"https://api.telegram.org/bot{tok}/sendPhoto"
        raw, ctype = _multipart(
            {"chat_id": cid, "caption": text[:1000]},
            "photo",
            image_path.name,
            image_path.read_bytes(),
            "image/png",
        )
        return _http_post(url, raw, ctype)
    url = f"https://api.telegram.org/bot{tok}/sendMessage"
    raw = json.dumps({"chat_id": cid, "text": text[:4000]}).encode("utf-8")
    return _http_post(url, raw, "application/json")


def dispatch_external_alerts(title: str, body: str, image_path: Optional[Path] = None) -> Optional[threading.Thread]:
    """Send enabled Discord/Telegram alerts in a background thread so callers never block."""
    cfg = remote_manager.get_settings()
    want_discord = cfg["discord_enabled"] and bool(cfg["discord_webhook"])
    want_telegram = cfg["telegram_enabled"] and bool(cfg["telegram_token"]) and bool(cfg["telegram_chat_id"])
    if not (want_discord or want_telegram):
        return None

    def _run():
        if want_discord:
            send_discord(cfg["discord_webhook"], title, body, image_path)
        if want_telegram:
            send_telegram(cfg["telegram_token"], cfg["telegram_chat_id"], title, body, image_path)

    t = threading.Thread(target=_run, daemon=True, name="external-alerts")
    t.start()
    return t
