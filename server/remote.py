"""
Private settings for watching from other devices on your network, plus Discord and Telegram.

Stored in ~/.framealigner_remote.json — never inside a project folder or git repo.
Handles:
  - "Let other devices watch" preference (read by app.py on next start)
  - 6-digit pairing codes with short TTL (5 min) and attempt cap (5 tries)
  - Random session tokens for paired phones/tablets
  - LAN IP address discovery for building the phone URL & QR code
"""

from __future__ import annotations

import json
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Dict, Optional

from framealigner.utils import write_json

REMOTE_FILE = Path.home() / ".framealigner_remote.json"
PAIR_COOKIE = "fa_remote"
CODE_TTL_SEC = 300       # 5 minutes
MAX_CODE_ATTEMPTS = 5


def _default_data() -> dict:
    return {
        "allow_remote": False,
        "sessions": {},
        "discord_webhook": "",
        "discord_enabled": False,
        "telegram_token": "",
        "telegram_chat_id": "",
        "telegram_enabled": False,
    }


def detect_lan_ip() -> str:
    """Best-effort LAN IPv4 address for this PC (no packets leave the network)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


class RemoteManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._data: dict = _default_data()
        self._code: Optional[str] = None
        self._code_expires: float = 0.0
        self._code_attempts: int = 0
        self.load()

    def load(self) -> None:
        with self._lock:
            data = _default_data()
            try:
                with open(REMOTE_FILE, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    data.update({k: raw[k] for k in data if k in raw})
                    if not isinstance(data["sessions"], dict):
                        data["sessions"] = {}
            except (OSError, ValueError):
                pass
            self._data = data
            self._code = None
            self._code_expires = 0.0
            self._code_attempts = 0

    def _save(self) -> None:
        try:
            write_json(REMOTE_FILE, self._data)
        except OSError:
            pass

    @property
    def allow_remote(self) -> bool:
        with self._lock:
            return bool(self._data.get("allow_remote", False))

    def get_settings(self) -> dict:
        """Full private settings for the PC user (never served to remote devices)."""
        with self._lock:
            return {
                "allow_remote": bool(self._data.get("allow_remote")),
                "discord_webhook": str(self._data.get("discord_webhook") or ""),
                "discord_enabled": bool(self._data.get("discord_enabled")),
                "telegram_token": str(self._data.get("telegram_token") or ""),
                "telegram_chat_id": str(self._data.get("telegram_chat_id") or ""),
                "telegram_enabled": bool(self._data.get("telegram_enabled")),
                "paired_devices": [
                    {
                        "id": tok[:8],
                        "name": meta.get("name", "Device"),
                        "created_at": meta.get("created_at", 0),
                        "last_seen": meta.get("last_seen", 0),
                    }
                    for tok, meta in (self._data.get("sessions") or {}).items()
                ],
            }

    def update_settings(self, patch: dict) -> dict:
        with self._lock:
            for key in ("allow_remote", "discord_enabled", "telegram_enabled"):
                if key in patch:
                    self._data[key] = bool(patch[key])
            for key in ("discord_webhook", "telegram_token", "telegram_chat_id"):
                if key in patch:
                    self._data[key] = str(patch[key] or "").strip()
            self._save()
            return self.get_settings()

    # ---------------------------------------------------------------- pairing codes & sessions

    def current_code(self, force_new: bool = False) -> dict:
        """Return active 6-digit pairing code (creating/rotating one if expired)."""
        with self._lock:
            now = time.time()
            if force_new or not self._code or now >= self._code_expires:
                self._code = f"{secrets.randbelow(1_000_000):06d}"
                self._code_expires = now + CODE_TTL_SEC
                self._code_attempts = 0
            return {
                "code": self._code,
                "expires_at": self._code_expires,
                "ttl_sec": max(0, int(round(self._code_expires - now))),
            }

    def pair_with_code(self, code: str, device_name: str = "Phone") -> Optional[str]:
        """Verify the 6-digit code and mint a persistent random session token."""
        cleaned = "".join(c for c in str(code or "") if c.isdigit())
        with self._lock:
            now = time.time()
            if not self._code or now >= self._code_expires:
                self._code = None
                return None
            if len(cleaned) != 6 or not secrets.compare_digest(cleaned, self._code):
                self._code_attempts += 1
                if self._code_attempts >= MAX_CODE_ATTEMPTS:
                    # Rotate immediately after too many wrong guesses
                    self._code = None
                    self._code_expires = 0.0
                return None
            token = secrets.token_urlsafe(32)
            self._data.setdefault("sessions", {})[token] = {
                "name": (device_name or "Phone").strip()[:48],
                "created_at": now,
                "last_seen": now,
            }
            # Rotate code after a successful pair so a shoulder-surfed code can't be reused
            self._code = None
            self._code_expires = 0.0
            self._code_attempts = 0
            self._save()
            return token

    def is_valid_token(self, token: Optional[str]) -> bool:
        if not token:
            return False
        with self._lock:
            sessions = self._data.get("sessions") or {}
            if token in sessions:
                sessions[token]["last_seen"] = time.time()
                return True
            return False

    def revoke_all(self) -> int:
        with self._lock:
            n = len(self._data.get("sessions") or {})
            self._data["sessions"] = {}
            self._save()
            return n


def read_allow_remote_flag() -> bool:
    """Fast helper for app.py before importing FastAPI."""
    try:
        with open(REMOTE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return bool(isinstance(raw, dict) and raw.get("allow_remote"))
    except (OSError, ValueError):
        return False


remote_manager = RemoteManager()
