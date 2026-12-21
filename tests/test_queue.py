"""The queue across projects, pausing, carrying on after FrameAligner closed, time left, alerts and shutdown."""

import threading
import time

import pytest
from conftest import names
from test_video import job, show  # noqa: F401 - the fixture

from framealigner.config import VideoPairSpec
from framealigner.pipeline import run_align_for_pair
from framealigner.utils import JobCancelled
from server import jobqueue, notify
from server.jobqueue import JobQueue, describe
from server.runner import JobRunner


# ---------------------------------------------------------------- with quick made-up jobs

class Jobs:
    """A builder whose jobs take a few steps and can be held open, paused and stopped."""

    def __init__(self):
        self.ran = []
        self.gate = {}          # project -> Event that lets its job finish
        self.broken = set()     # projects whose jobs can't start

    def build(self, item):
        name = item["project_name"]
        if name in self.broken:
            raise ValueError(f"{name} can't run")
        gate = self.gate.setdefault(name, threading.Event())

        def task(emit, is_cancelled):
            self.ran.append((name, item.get("resume"), list(item.get("done_pairs") or [])))
            for step in range(1000):
                if is_cancelled():
                    return {"stopped": True, "pairs": [], "failed": []}
                emit({"type": "progress", "progress": min(0.99, step / 50), "message": name})
                if gate.wait(0.01) and step >= 2:
                    break
            emit({"type": "pair_state", "pair_id": "v1", "pair_name": "v1", "state": "aligning"})
            emit({"type": "pair_state", "pair_id": "v1", "state": "done"})
            return {"stopped": False, "pairs": [{"records": {"kept": 7}}], "failed": []}

        return item["kind"], name, task


def wait(cond, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    raise AssertionError("never happened")


@pytest.fixture
def q(tmp_path, monkeypatch):
    monkeypatch.setattr(jobqueue, "QUEUE_FILE", tmp_path / "q.json")
    jobs = Jobs()
    runner = JobRunner()
    queue = JobQueue(runner, jobs.build, measure=lambda item: 20.0)
    alerts = []
    monkeypatch.setattr(queue, "alert", lambda title, body, tone="ok", force=False: alerts.append((title, body)))
    queue.jobs, queue.alerts_sent = jobs, alerts
    yield queue
    for g in jobs.gate.values():
        g.set()
    runner.cancel()
    wait(lambda: not runner.is_running())


def states(q):
    return [(i["project_name"], i["state"]) for i in q.items]


def test_jobs_from_two_projects_run_one_after_another(q):
    _, started = q.add("/p/A", "A", "pipeline")
    _, second = q.add("/p/B", "B", "export")
    assert started and not second
    assert states(q) == [("A", "running"), ("B", "waiting")]
    q.jobs.gate["A"].set()
    wait(lambda: states(q) == [("A", "done"), ("B", "running")])
    q.jobs.gate["B"].set()
    wait(lambda: states(q) == [("A", "done"), ("B", "done")])
    assert [r[0] for r in q.jobs.ran] == ["A", "B"]
    assert q.alerts_sent[0][0] == "A: full pipeline done" and "1 job still in the queue" in q.alerts_sent[0][1]
    assert q.alerts_sent[-1] == ("The queue is done", "B was last: 7 frames kept from 1 video. Took 0 min.") or q.alerts_sent[-1][1].startswith("B was last: 7 frames kept from 1 video")


def test_the_same_job_twice_is_one_job(q):
    q.add("/p/A", "A", "pipeline")
    a, _ = q.add("/p/B", "B", "pipeline")
    b, _ = q.add("/p/B", "B", "pipeline")
    assert a is b and len(q.items) == 2


def test_reorder_and_remove_waiting_jobs(q):
    q.add("/p/A", "A", "pipeline")
    b, _ = q.add("/p/B", "B", "pipeline")
    c, _ = q.add("/p/C", "C", "align")
    assert q.move(c["id"], 0)
    assert [n for n, _ in states(q)] == ["A", "C", "B"]
    assert q.remove(b["id"]) and not q.remove(q.items[0]["id"])  # the running one can't be taken out
    assert [n for n, _ in states(q)] == ["A", "C"]


def test_stop_holds_the_rest_until_asked(q):
    q.add("/p/A", "A", "pipeline")
    q.add("/p/B", "B", "pipeline")
    q.runner.cancel()
    wait(lambda: states(q)[0] == ("A", "stopped"))
    time.sleep(0.2)
    assert q.held and states(q)[1] == ("B", "waiting") and not q.runner.is_running()
    assert not q.alerts_sent  # you pressed Stop, so you know
    # Something asked for now runs straight away; what was held stays held
    q.add("/p/C", "C", "export")
    wait(lambda: ("C", "running") in states(q))
    q.jobs.gate["C"].set()
    wait(lambda: ("C", "done") in states(q))
    time.sleep(0.2)
    assert ("B", "waiting") in states(q)
    q.start()
    wait(lambda: ("B", "running") in states(q))


def test_a_job_that_cant_start_is_failed_and_the_next_one_runs(q):
    q.jobs.broken.add("A")
    q.add("/p/A", "A", "pipeline")
    q.add("/p/B", "B", "pipeline")
    wait(lambda: states(q) == [("A", "failed"), ("B", "running")])
    assert q.items[0]["outcome"]["error"] == "A can't run"
    assert q.alerts_sent[0][0] == "A: full pipeline failed"


def test_pause_holds_the_job_and_isnt_counted_as_time(q):
    q.add("/p/A", "A", "pipeline")
    wait(lambda: q.runner.state["progress"] > 0.05)
    assert q.runner.pause()
    wait(lambda: q.runner.state["paused"])
    at = q.runner.state["progress"]
    time.sleep(0.6)
    assert q.runner.state["progress"] == at  # nothing happened while paused
    worked = q.runner.active_seconds()
    time.sleep(0.4)
    assert abs(q.runner.active_seconds() - worked) < 0.05
    assert q.runner.resume()
    wait(lambda: q.runner.state["progress"] > at and not q.runner.state["paused"])
    assert q.runner.state["paused_total"] >= 0.9


def test_stop_while_paused(q):
    q.add("/p/A", "A", "pipeline")
    q.runner.pause()
    wait(lambda: q.runner.state["paused"])
    q.runner.cancel()
    wait(lambda: states(q)[0] == ("A", "stopped"))


def test_a_job_cut_short_by_closing_carries_on(q):
    q.add("/p/A", "A", "pipeline")
    q.add("/p/B", "B", "align")
    wait(lambda: q.items[0]["done_pairs"] == [] and q.runner.state["progress"] > 0)
    q.items[0]["done_pairs"] = ["v0"]
    q.items[0]["current_pair"] = "v1"
    q.save()

    # FrameAligner closes with A running; the next start finds it in the file
    again = JobQueue(JobRunner(), q.jobs.build)
    assert [(i["project_name"], i["state"]) for i in again.items] == [("A", "interrupted"), ("B", "waiting")]
    assert again.held and not again.runner.is_running()
    again.resume_interrupted()
    wait(lambda: again.runner.is_running())
    assert q.jobs.ran[-1] == ("A", True, ["v0"])
    q.jobs.gate["A"].set()
    wait(lambda: [i["state"] for i in again.items] == ["done", "running"], 15)
    again.runner.cancel()


def test_time_left_learns_from_finished_jobs(q):
    assert q.estimate() == {"current": None, "total": None, "unknown": 0}
    a, _ = q.add("/p/A", "A", "pipeline")
    q.add("/p/B", "B", "pipeline")
    wait(lambda: all(i["minutes"] for i in q.items))
    est = q.estimate()
    assert est["current"] is None and est["total"] is None and est["unknown"] == 1  # nothing learned yet
    time.sleep(0.3)
    q.jobs.gate["A"].set()
    wait(lambda: states(q)[0] == ("A", "done"))
    assert q.rates["pipeline"] == pytest.approx(a["active_sec"] / 20.0, abs=0.01)
    est = q.estimate()
    assert est["current"] is not None and est["total"] >= est["current"]


def test_shutdown_only_when_the_whole_queue_ends(q, monkeypatch):
    calls = []
    monkeypatch.setattr(notify, "WINDOWS", True)
    monkeypatch.setattr(notify, "_run", lambda cmd, wait=False: calls.append(cmd) or True)
    q.arm_shutdown(True)
    q.add("/p/A", "A", "pipeline")
    q.add("/p/B", "B", "pipeline")
    q.jobs.gate["A"].set()
    wait(lambda: states(q)[1] == ("B", "running"))
    assert not calls
    q.jobs.gate["B"].set()
    wait(lambda: calls)
    assert calls == [["shutdown", "/s", "/t", "120", "/c", calls[0][-1]]]
    assert q.shutdown_at and not q.shutdown_armed
    assert q.cancel_shutdown() and calls[-1] == ["shutdown", "/a"] and q.shutdown_at is None


def test_no_shutdown_after_stop(q, monkeypatch):
    calls = []
    monkeypatch.setattr(notify, "WINDOWS", True)
    monkeypatch.setattr(notify, "_run", lambda cmd, wait=False: calls.append(cmd) or True)
    q.arm_shutdown(True)
    q.add("/p/A", "A", "pipeline")
    q.runner.cancel()
    wait(lambda: states(q)[0] == ("A", "stopped"))
    time.sleep(0.2)
    assert not calls and q.shutdown_armed


def test_new_work_cancels_a_pending_shutdown(q, monkeypatch):
    calls = []
    monkeypatch.setattr(notify, "WINDOWS", True)
    monkeypatch.setattr(notify, "_run", lambda cmd, wait=False: calls.append(cmd) or True)
    q.arm_shutdown(True)
    q.add("/p/A", "A", "pipeline")
    q.jobs.gate["A"].set()
    wait(lambda: q.shutdown_at)
    q.add("/p/B", "B", "pipeline")
    assert calls[-1] == ["shutdown", "/a"]
    wait(lambda: ("B", "running") in states(q))


def test_windows_notification_text_is_escaped():
    script = notify.toast_script("Ep's <done> & ready", "It's \"fine\"")
    assert "Ep''s &lt;done&gt; &amp; ready" in script and "It''s \"fine\"" in script
    assert script.count("$x.LoadXml('") == 1


def test_alert_lines():
    item = {"outcome": {"kept": 1200, "videos": 26, "failed": ["ep02", "ep14"], "exported": 900, "tiles": 4000, "error": None}, "active_sec": 3900}
    assert describe(item) == "1,200 frames kept from 26 videos. 900 pairs exported as 4,000 tiles. 2 videos failed: ep02, ep14. Took 1 h 5 min."


# ---------------------------------------------------------------- with real videos

def test_carry_on_from_the_last_saved_frame(show, client):
    ws, cfg = show
    cfg.pairs = [p for p in cfg.pairs if p.name == "ep01"]
    ws.save_config(cfg)
    full = job(client, "/api/jobs/run", cfg)["result"]["pairs"][0]["records"]["total"]
    assert full >= 6
    unbroken = [r["t_lr"] for r in ws.load_records("ep01")]

    pair = cfg.pairs[0]
    calls = {"n": 0}

    def stop_halfway():
        calls["n"] += 1
        return len(ws.load_records("ep01")) >= full // 2 + 1 if calls["n"] > 50 else False

    ws.archive_frames("ep01")
    try:
        run_align_for_pair(ws, pair, cfg, cancel_check=stop_halfway)
    except JobCancelled:
        pass
    first = ws.load_records("ep01")
    assert 0 < len(first) < full
    previous = names(ws.pair_dir("ep01") / "previous")

    run_align_for_pair(ws, pair, cfg, resume=True)
    recs = ws.load_records("ep01")
    files = [r["filename"] for r in recs]
    assert recs[:len(first)] == first                      # what was done stays as it was
    assert len(files) == len(set(files))                   # no frame written over
    assert names(ws.pair_dir("ep01") / "previous") == previous  # nothing moved away
    later = recs[len(first):]
    assert later and min(r["t_lr"] for r in later) > max(r["t_lr"] for r in first)
    assert [r["t_lr"] for r in recs] == unbroken  # the same frames as a run that was never cut short


def test_queue_over_the_api(show, client):
    ws, cfg = show
    r = client.post("/api/jobs/sync", json={"config": cfg.model_dump()}).json()
    assert r["started"]
    # Added while the sync runs: waits, then starts by itself
    r = client.post("/api/jobs/run", json={"config": cfg.model_dump()}).json()
    assert r["queued"] and not r["started"] and r["position"] == 1
    snap = client.get("/api/queue").json()
    assert [i["state"] for i in snap["items"]] == ["waiting"] and snap["items"][0]["project_name"] == "Show"
    wait(lambda: client.get("/api/queue").json()["items"][0]["state"] in ("done", "failed"), 120)
    item = client.get("/api/queue").json()["items"][0]
    assert item["state"] == "done" and item["outcome"]["failed"] == ["ep02"] and item["outcome"]["kept"] > 0
    assert client.post("/api/queue/shutdown", json={"on": True}).json()["shutdown"]["armed"]
    assert client.post("/api/queue/clear-finished").json()["items"] == []


def test_resumed_eta_uses_delta_progress(q):
    q.add("/p/A", "A", "pipeline")
    q.items[0]["resume"] = True
    q._resume_p0 = 0.80
    q.runner.state.update(started_at=time.time() - 100.0, progress=0.85, paused_total=0.0)
    # Moved 0.05 in 100s -> 0.15 left should be ~300s (not 100 * 0.15 / 0.85 = 18s)
    est = q.estimate()["current"]
    assert est is not None and 270 <= est <= 330


def test_expired_shutdown_clears_automatically(q):
    q.shutdown_at = time.time() - 30.0
    snap = q.snapshot()
    assert snap["shutdown"]["at"] is None
    q.add("/p/A", "A", "pipeline")
    wait(lambda: states(q)[0] == ("A", "running"))
    q.jobs.gate["A"].set()
    wait(lambda: states(q)[0] == ("A", "done"))


def test_interval_mode_resume_respects_interval_sec(show, client):
    ws, cfg = show
    cfg.pairs = [p for p in cfg.pairs if p.name == "ep01"]
    cfg.sampling.mode = "interval"
    cfg.sampling.interval_sec = 2.0
    cfg.sampling.min_scene_gap_sec = 0.2
    ws.save_config(cfg)
    pair = cfg.pairs[0]
    run_align_for_pair(ws, pair, cfg)
    full_recs = ws.load_records("ep01")
    assert len(full_recs) >= 4
    # Keep first 2 records and resume; next frame must be at least ~interval_sec later
    first_two = full_recs[:2]
    ws.update_records("ep01", lambda recs: recs.__setitem__(slice(None), list(first_two)))
    run_align_for_pair(ws, pair, cfg, resume=True)
    resumed = ws.load_records("ep01")
    assert len(resumed) > 2
    assert resumed[2]["t_lr"] - first_two[-1]["t_lr"] >= 1.9
    assert all("phash" in r for r in resumed)
