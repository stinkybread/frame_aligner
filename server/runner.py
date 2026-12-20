"""
Background job execution manager with thread-safe cancel control
and real-time async WebSocket event broadcasting.
"""

from __future__ import annotations

import asyncio
import threading
import time
import traceback
from collections import deque
from typing import Any, Callable, Deque, Dict, Optional, Set

from fastapi import WebSocket

from framealigner.utils import JobCancelled


class JobRunner:
    """Manages one background pipeline/sync/export job and broadcasts live events."""

    def __init__(self):
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._cancel_event = threading.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._clients: Set[WebSocket] = set()
        self._logs: Deque[dict] = deque(maxlen=250)
        self.state: Dict[str, Any] = {
            "running": False,
            "job_type": None,
            "stage": "",
            "progress": 0.0,
            "message": "Idle",
            "started_at": None,
            "finished_at": None,
            "result": None,
            "error": None,
            "output_dir": "",
            "pair_id": None,
            "pairs": {},
        }

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        # Send immediate snapshot so UI catches up after reconnect/refresh
        await ws.send_json({"type": "snapshot", "state": self.state, "logs": list(self._logs)})

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    def _track_pair(self, event: dict) -> None:
        """Keep per-video status so a refreshed browser can rebuild the whole queue."""
        pid = event.get("pair_id")
        if not pid or event.get("type") not in ("progress", "pair_item", "pair_state"):
            return
        patch = {k: event[k] for k in ("counts", "sampling", "state", "error") if event.get(k)}
        if event["type"] == "progress":
            self.state["pair_id"] = pid
        if patch:
            # Replace rather than mutate: other threads may be serialising the old dict
            pairs = self.state.get("pairs") or {}
            self.state["pairs"] = {**pairs, pid: {**pairs.get(pid, {}), **patch}}

    def _broadcast_sync(self, event: dict) -> None:
        event.setdefault("ts", round(time.time(), 3))
        if event.get("type") in ("log", "error", "done"):
            self._logs.append(event)
        if event.get("type") == "progress":
            self.state["stage"] = event.get("stage", self.state["stage"])
            self.state["progress"] = event.get("progress", self.state["progress"])
            self.state["message"] = event.get("message", self.state["message"])

        self._track_pair(event)

        loop = self._loop
        if loop is None or loop.is_closed():
            return

        async def _send_all():
            dead = []
            for ws in list(self._clients):
                try:
                    await ws.send_json(event)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self._clients.discard(ws)

        try:
            asyncio.run_coroutine_threadsafe(_send_all(), loop)
        except Exception:
            pass

    def is_running(self) -> bool:
        with self._lock:
            return bool(self.state["running"])

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def cancel(self) -> bool:
        with self._lock:
            if not self.state["running"]:
                return False
            self._cancel_event.set()
        self._broadcast_sync({"type": "log", "message": "Cancellation requested..."})
        return True

    def start(
        self,
        job_type: str,
        target_fn: Callable[[Callable[[dict], None], Callable[[], bool]], Any],
        output_dir: str = "",
    ) -> bool:
        with self._lock:
            if self.state["running"]:
                return False
            self._cancel_event.clear()
            self.state = {
                "running": True,
                "job_type": job_type,
                "stage": job_type,
                "progress": 0.0,
                "message": f"Starting {job_type}...",
                "started_at": time.time(),
                "finished_at": None,
                "result": None,
                "error": None,
                "output_dir": output_dir,
                "pair_id": None,
                "pairs": {},
            }

        self._broadcast_sync({"type": "job_started", "job_type": job_type, "state": dict(self.state)})

        def _worker():
            try:
                # "stopped" means work was left undone. Pressing Stop as the last step finishes doesn't count.
                try:
                    result = target_fn(self._broadcast_sync, self.is_cancelled)
                    cancelled = isinstance(result, dict) and bool(result.get("stopped"))
                except JobCancelled:
                    result, cancelled = None, True
                with self._lock:
                    self.state["running"] = False
                    self.state["progress"] = 1.0 if not cancelled else self.state["progress"]
                    self.state["finished_at"] = time.time()
                    self.state["result"] = result
                    self.state["message"] = "Cancelled" if cancelled else "Completed"
                self._broadcast_sync({
                    "type": "done",
                    "job_type": job_type,
                    "cancelled": cancelled,
                    "result": result,
                    "state": dict(self.state),
                })
            except Exception as exc:
                tb = traceback.format_exc()
                with self._lock:
                    self.state["running"] = False
                    self.state["finished_at"] = time.time()
                    self.state["error"] = str(exc)
                    self.state["message"] = f"Error: {exc}"
                self._broadcast_sync({
                    "type": "error",
                    "job_type": job_type,
                    "error": str(exc),
                    "traceback": tb,
                    "state": dict(self.state),
                })

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()
        return True
