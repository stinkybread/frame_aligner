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
from typing import Any, Callable, Deque, Dict, List, Optional, Set

from fastapi import WebSocket

from framealigner.utils import JobCancelled


def _fresh_state(**over) -> Dict[str, Any]:
    return {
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
        "label": "",            # the project's name, for the tab title and alerts
        "item_id": None,        # the queue item this job runs, if any
        "pair_id": None,
        "pair_name": "",
        "pairs": {},
        "pause_requested": False,
        "paused": False,
        "paused_at": None,
        "paused_total": 0.0,    # seconds spent paused, left out of time taken and time left
        **over,
    }


class JobRunner:
    """Manages one background pipeline/sync/export job and broadcasts live events."""

    def __init__(self):
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._cancel_event = threading.Event()
        self._resume = threading.Event()   # cleared while paused
        self._resume.set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._clients: Set[WebSocket] = set()
        self._logs: Deque[dict] = deque(maxlen=250)
        self.listeners: List[Callable[[dict], None]] = []          # see every event, in the job's thread
        self.on_finished: Optional[Callable[[dict], None]] = None  # called after each job, in its thread
        self.state: Dict[str, Any] = _fresh_state()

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
        if event["type"] == "pair_state" and event.get("pair_name") and event.get("state") in ("syncing", "aligning"):
            self.state["pair_name"] = event["pair_name"]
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
        for listen in list(self.listeners):
            try:
                listen(event)
            except Exception:
                traceback.print_exc()
        self.broadcast(event)

    def broadcast(self, event: dict) -> None:
        """Send to every open page, from any thread."""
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

    def _checkpoint(self) -> bool:
        """What a job calls between steps: waits here while paused, then says whether to stop."""
        if self._resume.is_set():
            return self._cancel_event.is_set()
        with self._lock:
            self.state.update(paused=True, paused_at=time.time())
        self._broadcast_sync({"type": "paused", "state": dict(self.state)})
        while not self._resume.wait(0.25):
            if self._cancel_event.is_set():
                break
        with self._lock:
            self.state["paused_total"] += time.time() - (self.state["paused_at"] or time.time())
            self.state.update(paused=False, paused_at=None, pause_requested=False)
        self._broadcast_sync({"type": "resumed", "state": dict(self.state)})
        return self._cancel_event.is_set()

    def pause(self) -> bool:
        """Hold the job at its next step. Memory stays in use; Stop frees it."""
        with self._lock:
            if not self.state["running"] or self.state["pause_requested"]:
                return False
            self.state["pause_requested"] = True
            self._resume.clear()
        self._broadcast_sync({"type": "pausing", "state": dict(self.state)})
        return True

    def resume(self) -> bool:
        with self._lock:
            if not self.state["pause_requested"]:
                return False
            if not self.state["paused"]:  # pressed again before the job reached a step
                self.state["pause_requested"] = False
            self._resume.set()
        if not self.state["paused"]:
            self._broadcast_sync({"type": "resumed", "state": dict(self.state)})
        return True

    def active_seconds(self, now: Optional[float] = None) -> float:
        """Time the current or last job has spent working, without pauses."""
        st = self.state
        if not st.get("started_at"):
            return 0.0
        now = now or time.time()
        end = st["finished_at"] or now
        paused = st.get("paused_total") or 0.0
        if st.get("paused") and st.get("paused_at"):
            paused += end - st["paused_at"]
        return max(0.0, end - st["started_at"] - paused)

    def cancel(self) -> bool:
        with self._lock:
            if not self.state["running"]:
                return False
            self._cancel_event.set()
            self._resume.set()  # a paused job has to wake up to stop
        self._broadcast_sync({"type": "log", "message": "Cancellation requested..."})
        return True

    def start(
        self,
        job_type: str,
        target_fn: Callable[[Callable[[dict], None], Callable[[], bool]], Any],
        output_dir: str = "",
        label: str = "",
        item_id: Optional[str] = None,
    ) -> bool:
        with self._lock:
            if self.state["running"]:
                return False
            self._cancel_event.clear()
            self._resume.set()
            self.state = _fresh_state(
                running=True, job_type=job_type, stage=job_type, message=f"Starting {job_type}...",
                started_at=time.time(), output_dir=output_dir, label=label, item_id=item_id,
            )

        self._broadcast_sync({"type": "job_started", "job_type": job_type, "state": dict(self.state)})

        def _worker():
            try:
                # "stopped" means work was left undone. Pressing Stop as the last step finishes doesn't count.
                try:
                    result = target_fn(self._broadcast_sync, self._checkpoint)
                    cancelled = isinstance(result, dict) and bool(result.get("stopped"))
                except JobCancelled:
                    result, cancelled = None, True
                with self._lock:
                    self.state["running"] = False
                    self.state["progress"] = 1.0 if not cancelled else self.state["progress"]
                    self.state["finished_at"] = time.time()
                    self.state["result"] = result
                    self.state["message"] = "Cancelled" if cancelled else "Completed"
                    self.state.update(pause_requested=False, paused=False, paused_at=None)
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
                    self.state.update(pause_requested=False, paused=False, paused_at=None)
                self._broadcast_sync({
                    "type": "error",
                    "job_type": job_type,
                    "error": str(exc),
                    "traceback": tb,
                    "state": dict(self.state),
                })
            if self.on_finished:
                try:
                    self.on_finished(dict(self.state))
                except Exception:
                    traceback.print_exc()

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()
        return True
