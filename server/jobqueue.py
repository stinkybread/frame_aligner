"""
The queue: jobs from any project, run one after another.

It is kept in a file next to the list of recent projects, so it outlives a closed browser, a
closed FrameAligner and a restarted PC. A job that was running when FrameAligner closed comes
back as "interrupted" and can carry on from its last saved frame.
"""

from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from framealigner.summary import write_run_summary
from framealigner.utils import write_json
from framealigner.workspace import ProjectWorkspace, norm_path_key

from . import messengers, notify

QUEUE_FILE = Path.home() / ".framealigner_queue.json"
KINDS = {"pipeline": "Full pipeline", "align": "Align only", "export": "Export", "ai_check": "AI visual check"}
KEEP_FINISHED = 12          # finished jobs still listed
RATE_WEIGHT = 0.5           # how much the newest run counts when learning speeds
EARLY = (0.03, 60.0)        # progress and seconds before progress alone is trusted for time left


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def outcome(result, error: Optional[str]) -> dict:
    """The few numbers worth showing for a finished job."""
    out = {"kept": None, "videos": 0, "failed": [], "exported": None, "tiles": None, "ai_checked": None, "ai_flagged": None, "error": error}
    if not isinstance(result, dict):
        return out
    pairs = result.get("pairs") or []
    if pairs:
        out["kept"] = sum((p.get("records") or {}).get("kept", 0) for p in pairs)
        out["videos"] = len(pairs)
    out["failed"] = [f.get("name", "") for f in result.get("failed") or []]
    exp = result.get("export") if "export" in result else (result if "kept_after_ranking" in result else None)
    if exp:
        out["exported"] = exp.get("kept_after_ranking")
        out["tiles"] = exp.get("tiles_created")
    if "checked" in result and "pass_rate" in result:
        out["ai_checked"] = result.get("checked")
        out["ai_flagged"] = result.get("flagged")
    return out


def describe(item: dict) -> str:
    """One line for an alert."""
    o = item.get("outcome") or {}
    if o.get("error"):
        return o["error"]
    bits = []
    if o.get("kept") is not None:
        bits.append(f"{_plural(o['kept'], 'frame')} kept from {_plural(o['videos'], 'video')}")
    if o.get("exported") is not None:
        bits.append(f"{_plural(o['exported'], 'pair')} exported" + (f" as {_plural(o['tiles'], 'tile')}" if o.get("tiles") else ""))
    if o.get("ai_checked") is not None:
        bits.append(f"{_plural(o['ai_checked'], 'pair')} checked by AI, {_plural(o.get('ai_flagged') or 0, 'pair')} flagged")
    if o.get("failed"):
        bits.append(f"{_plural(len(o['failed']), 'video')} failed: {', '.join(o['failed'][:4])}" + (" and more" if len(o["failed"]) > 4 else ""))
    took = item.get("active_sec")
    if took:
        bits.append(f"took {_duration(took)}")
    return ". ".join(b[0].upper() + b[1:] for b in bits) + "." if bits else "Finished."


def _duration(sec: float) -> str:
    m = int(round(sec / 60))
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min"


class JobQueue:
    """
    `build(item)` turns a queue item into (job type, label, task) for the runner, or raises with a
    reason the item can't run. `measure(item)` gives the minutes of video it covers, or None.
    """

    def __init__(self, runner, build: Callable[[dict], Tuple[str, str, Callable]], measure: Optional[Callable[[dict], Optional[float]]] = None):
        self.runner = runner
        self.build = build
        self.measure = measure
        self._lock = threading.RLock()
        self.items: List[dict] = []
        self.held = False
        self.alerts = True
        self.rates: dict = {}
        self.shutdown_armed = False      # never kept: off every time FrameAligner starts
        self.shutdown_at: Optional[float] = None
        self._resume_p0: Optional[float] = None
        self._last_alert_thread: Optional[threading.Thread] = None
        runner.listeners.append(self._on_event)
        runner.on_finished = self._on_finished
        self.load()

    # ---------------------------------------------------------------- keeping it

    def load(self) -> None:
        try:
            with open(QUEUE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        with self._lock:
            self.items = [i for i in data.get("items", []) if isinstance(i, dict) and i.get("kind") in KINDS]
            self.alerts = bool(data.get("alerts", True))
            self.rates = data.get("rates") if isinstance(data.get("rates"), dict) else {}
            self.held = bool(data.get("held", False))
            self.shutdown_armed, self.shutdown_at = False, None
            for i in self.items:
                if i.get("state") == "running":  # FrameAligner closed while it ran
                    i["state"] = "interrupted"
                    self.held = True

    def save(self) -> None:
        with self._lock:
            data = {"items": self.items, "held": self.held, "alerts": self.alerts, "rates": self.rates}
            try:
                write_json(QUEUE_FILE, data)
            except OSError:
                traceback.print_exc()  # the queue still works for this session

    def _expire_shutdown(self) -> None:
        """Clear a stale countdown if Windows shutdown was cancelled outside FrameAligner."""
        if self.shutdown_at is not None and time.time() > self.shutdown_at + 10.0:
            self.shutdown_at = None

    def snapshot(self) -> dict:
        with self._lock:
            self._expire_shutdown()
            return {
                "items": [dict(i) for i in self.items],
                "held": self.held,
                "alerts": self.alerts,
                "shutdown": {"armed": self.shutdown_armed, "at": self.shutdown_at},
                "eta": self.estimate(),
                "now": time.time(),
            }

    def publish(self) -> None:
        self.runner.broadcast({"type": "queue", "queue": self.snapshot()})

    def _find(self, item_id: Optional[str]) -> Optional[dict]:
        return next((i for i in self.items if i["id"] == item_id), None) if item_id else None

    # ---------------------------------------------------------------- changing it

    def add(self, project_dir: str, project_name: str, kind: str, pair_ids=None, export_dir: str = "", videos: int = 0) -> Tuple[dict, bool]:
        """Put a job at the end. Returns it and whether it started straight away."""
        if kind not in KINDS:
            raise ValueError(f"Unknown job: {kind}")
        if self.shutdown_at:
            self.cancel_shutdown()  # new work means the PC is still wanted
        with self._lock:
            same = next((i for i in self.items if i["state"] == "waiting" and i["kind"] == kind
                         and norm_path_key(i["project_dir"]) == norm_path_key(project_dir)
                         and i.get("pair_ids") == pair_ids and i.get("export_dir", "") == export_dir), None)
            if same:
                return same, False
            item = {
                "id": uuid.uuid4().hex[:10], "project_dir": project_dir, "project_name": project_name,
                "kind": kind, "label": KINDS[kind], "pair_ids": pair_ids, "export_dir": export_dir, "videos": videos,
                "state": "waiting", "added_at": time.time(), "started_at": None, "finished_at": None,
                "active_sec": None, "minutes": None, "outcome": None,
                "done_pairs": [], "current_pair": None, "resume": False,
            }
            self.items.append(item)
            # Asked for while nothing runs: it runs now, even if the queue is on hold after a Stop.
            # The jobs that were held stay held.
            force = self.held and not self.runner.is_running()
            if force:
                self.items.remove(item)
                at = next((k for k, i in enumerate(self.items) if i["state"] == "waiting"), len(self.items))
                self.items.insert(at, item)
            self.save()
        if self.measure and kind not in ("export", "ai_check"):
            threading.Thread(target=self._measure, args=(item,), daemon=True).start()
        self.kick(force=force)
        self.publish()
        return item, item["state"] == "running"

    def _measure(self, item: dict) -> None:
        try:
            minutes = self.measure(item)
        except Exception:
            minutes = None
        if minutes:
            with self._lock:
                item["minutes"] = round(minutes, 2)
                self.save()
            self.publish()

    def remove(self, item_id: str) -> bool:
        with self._lock:
            item = self._find(item_id)
            if not item or item["state"] == "running":
                return False
            self.items.remove(item)
            self.save()
        self.publish()
        return True

    def forget_project(self, project_dir: str) -> None:
        """A deleted project's jobs that haven't run yet go too."""
        key = norm_path_key(project_dir)
        with self._lock:
            self.items = [i for i in self.items if i["state"] == "running" or norm_path_key(i["project_dir"]) != key or i["state"] in ("done", "failed", "stopped")]
            self.save()
        self.publish()

    def move(self, item_id: str, to: int) -> bool:
        """Put a waiting job at position `to` among the waiting ones (0 = next)."""
        with self._lock:
            item = self._find(item_id)
            if not item or item["state"] != "waiting":
                return False
            waiting = [i for i in self.items if i["state"] == "waiting" and i is not item]
            waiting.insert(max(0, min(int(to), len(waiting))), item)
            self.items = [i for i in self.items if i["state"] != "waiting"] + waiting
            self.save()
        self.publish()
        return True

    def clear_finished(self) -> None:
        with self._lock:
            self.items = [i for i in self.items if i["state"] not in ("done", "failed", "stopped")]
            self.save()
        self.publish()

    def start(self) -> None:
        """Let a held queue carry on."""
        with self._lock:
            self.held = False
            self.save()
        self.kick()
        self.publish()

    def resume_interrupted(self) -> int:
        """Jobs cut short by FrameAligner closing carry on where they stopped, before anything else."""
        with self._lock:
            cut = [i for i in self.items if i["state"] == "interrupted"]
            for i in cut:
                i.update(state="waiting", resume=True)
            rest = [i for i in self.items if i not in cut]
            first_waiting = next((k for k, i in enumerate(rest) if i["state"] == "waiting"), len(rest))
            self.items = rest[:first_waiting] + cut + rest[first_waiting:]
            self.held = False
            self.save()
        self.kick()
        self.publish()
        return len(cut)

    def drop_interrupted(self) -> None:
        with self._lock:
            for i in self.items:
                if i["state"] == "interrupted":
                    i.update(state="stopped", finished_at=time.time())
            self.held = any(i["state"] == "interrupted" for i in self.items)
            self.save()
        self.publish()

    def set_alerts(self, on: bool) -> None:
        with self._lock:
            self.alerts = bool(on)
            self.save()
        self.publish()

    # ---------------------------------------------------------------- running it

    def kick(self, force: bool = False) -> None:
        """Start the next waiting job, if nothing is running and nothing is holding the queue (or `force`)."""
        while True:
            with self._lock:
                self._expire_shutdown()
                if self.runner.is_running() or (self.held and not force) or self.shutdown_at:
                    return
                item = next((i for i in self.items if i["state"] == "waiting"), None)
                if item is None:
                    return
                try:
                    job_type, label, task = self.build(item)
                except Exception as exc:
                    reason = getattr(exc, "detail", None) or str(exc) or type(exc).__name__
                    item.update(state="failed", finished_at=time.time(), outcome=outcome(None, reason))
                    self.save()
                    self._announce(item)
                    force = False  # only the job that was asked for jumps a held queue
                    continue
                if self.runner.start(job_type, task, item["project_dir"], label=label, item_id=item["id"]):
                    self._resume_p0 = None
                    item.update(state="running", started_at=time.time(), finished_at=None, outcome=None)
                    self.save()
                return

    def _on_event(self, event: dict) -> None:
        """Remember which videos of a queued job are done, so it can carry on after a crash."""
        if event.get("type") == "progress":
            with self._lock:
                item = self._find(self.runner.state.get("item_id"))
                if item and item.get("resume") and self._resume_p0 is None:
                    self._resume_p0 = float(event.get("progress") or 0.0)
            return
        if event.get("type") != "pair_state":
            return
        with self._lock:
            item = self._find(self.runner.state.get("item_id"))
            if not item:
                return
            pid, st = event.get("pair_id"), event.get("state")
            if st == "done" and pid not in item["done_pairs"]:
                item["done_pairs"].append(pid)
                item["current_pair"] = None
            elif st == "aligning":
                item["current_pair"] = pid
            else:
                return
            self.save()

    def _on_finished(self, state: dict) -> None:
        with self._lock:
            item = self._find(state.get("item_id"))
            if item:
                cancelled = state.get("message") == "Cancelled"
                item.update(
                    state="stopped" if cancelled else "failed" if state.get("error") else "done",
                    finished_at=state.get("finished_at") or time.time(),
                    active_sec=round(self.runner.active_seconds(), 1),
                    outcome=outcome(state.get("result"), state.get("error")),
                )
                if item["state"] == "done" and not item.get("resume"):
                    self._learn(item)
                item["resume"] = False
                self._resume_p0 = None
                if item["state"] == "done":
                    try:
                        ws_done = ProjectWorkspace(item["project_dir"])
                        if ws_done.exists():
                            item["summary"] = write_run_summary(
                                ws_done, item["kind"], state.get("result"), item.get("active_sec") or 0.0
                            )
                    except Exception:
                        traceback.print_exc()
                if cancelled:
                    self.held = True  # Stop means stop, not "skip to the next one"
                finished = [i for i in self.items if i["state"] in ("done", "failed", "stopped")]
                for old in finished[:-KEEP_FINISHED]:
                    self.items.remove(old)
                self.save()
        if item and item["state"] != "stopped":
            self._announce(item)
        self.kick()
        with self._lock:
            idle = not self.runner.is_running() and not self.held
            nothing_left = not any(i["state"] in ("waiting", "interrupted") for i in self.items)
            end_of_queue = bool(item) and item["state"] != "stopped" and idle and nothing_left
        if end_of_queue and self.shutdown_armed:
            # Give external Discord/Telegram alerts a few seconds to send before Windows shuts down
            if self._last_alert_thread is not None:
                self._last_alert_thread.join(timeout=5.0)
            self._begin_shutdown()
        self.publish()

    def _learn(self, item: dict) -> None:
        """Remember how fast this kind of job went, for time left next time."""
        took = item.get("active_sec") or 0
        if took <= 0:
            return
        if item["kind"] in ("export", "ai_check"):
            new = took
        elif item.get("minutes"):
            new = took / item["minutes"]
        else:
            return
        old = self.rates.get(item["kind"])
        self.rates[item["kind"]] = round(new if old is None else RATE_WEIGHT * new + (1 - RATE_WEIGHT) * old, 2)

    def _expected(self, item: dict) -> Optional[float]:
        rate = self.rates.get(item["kind"])
        if rate is None:
            return None
        if item["kind"] in ("export", "ai_check"):
            return rate
        return item["minutes"] * rate if item.get("minutes") else None

    def estimate(self) -> dict:
        """Seconds left for the running job and for everything queued. None where it can't be told yet."""
        st = self.runner.state
        current = None
        if st.get("running"):
            active = self.runner.active_seconds()
            p = float(st.get("progress") or 0.0)
            item = self._find(st.get("item_id"))
            p0 = self._resume_p0 if (item and item.get("resume") and self._resume_p0 is not None) else 0.0
            dp = p - p0
            by_progress = active * (1 - p) / dp if dp >= EARLY[0] and active >= EARLY[1] else None
            expect = self._expected(item) if item and not item.get("resume") else None
            by_rate = max(0.0, expect - active) if expect is not None else None
            if by_progress is not None and by_rate is not None:
                w = min(1.0, p / 0.3)  # trust progress more as it grows
                current = w * by_progress + (1 - w) * by_rate
            else:
                current = by_progress if by_progress is not None else by_rate
        waiting = [i for i in self.items if i["state"] == "waiting"]
        known = [self._expected(i) for i in waiting]
        rest = sum(k for k in known if k is not None)
        unknown = sum(k is None for k in known)
        total = None if (st.get("running") and current is None) else (current or 0.0) + rest
        return {
            "current": None if current is None else round(current),
            "total": None if total is None or (not st.get("running") and not waiting) else round(total),
            "unknown": unknown,
        }

    # ---------------------------------------------------------------- telling you

    def _announce(self, item: dict) -> None:
        more = sum(i["state"] == "waiting" for i in self.items)
        name = item["project_name"]
        if item["state"] == "failed":
            title, tone = f"{name}: {item['label'].lower()} failed", "error"
        elif more:
            title, tone = f"{name}: {item['label'].lower()} done", "ok"
        else:
            title, tone = "The queue is done", "ok"
        body = describe(item) + (f" {_plural(more, 'job')} still in the queue." if more else "")
        if not more and item["state"] != "failed":
            body = f"{name} was last: {body[0].lower()}{body[1:]}"
        summary_png = Path(item["project_dir"]) / "summary.png" if item.get("project_dir") else None
        if summary_png and not summary_png.is_file():
            summary_png = None
        self.alert(title, body, tone, image_path=summary_png)

    def alert(self, title: str, body: str, tone: str = "ok", force: bool = False, image_path: Optional[Path] = None) -> None:
        if not (self.alerts or force):
            return
        self.runner.broadcast({"type": "alert", "title": title, "body": body, "tone": tone, "ts": time.time()})
        notify.windows_notification(f"FrameAligner: {title}", body)
        t = messengers.dispatch_external_alerts(title, body, image_path=image_path)
        if t is not None:
            self._last_alert_thread = t

    # ---------------------------------------------------------------- shutting down

    def arm_shutdown(self, on: bool) -> None:
        with self._lock:
            self.shutdown_armed = bool(on)
        self.publish()

    def _begin_shutdown(self) -> None:
        ok = notify.schedule_shutdown("FrameAligner finished the queue. Open FrameAligner to cancel the shutdown.")
        with self._lock:
            self.shutdown_armed = False  # one shutdown per switch-on
            self.shutdown_at = time.time() + notify.SHUTDOWN_DELAY if ok else None
        if ok:
            self.alert("Shutting down in 2 minutes", "The queue is done. Open FrameAligner and press Cancel shutdown to keep the PC on.", force=True)
        else:
            self.runner.broadcast({"type": "log", "level": "error", "message": "The queue is done, but Windows didn't accept the shutdown, so the PC stays on."})

    def cancel_shutdown(self) -> bool:
        with self._lock:
            pending = self.shutdown_at is not None
            self.shutdown_at = None
        ok = notify.cancel_shutdown() if pending else False
        self.publish()
        self.kick()
        return ok or pending

    # ---------------------------------------------------------------- ticking

    def tick_forever(self, every: float = 5.0) -> None:
        """While something runs, send time left to every page now and then."""
        while True:
            time.sleep(every)
            try:
                if self.runner.is_running():
                    self.publish()
            except Exception:
                traceback.print_exc()
