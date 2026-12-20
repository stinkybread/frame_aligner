"""Reading video correctly, and whole jobs run through the same API the page uses."""

import subprocess
import time

import av
import cv2
import numpy as np
import pytest
from conftest import names, picture, write_video

from framealigner.config import PipelineConfig, PreprocessConfig, SamplingConfig, SyncConfig, VideoPairSpec
from framealigner.sampler import stream_matched_pairs
from framealigner.sync import SyncAnchor, TimeMap, SyncSegment, analyze_sync, fit_piecewise_timemap
from framealigner.utils import imread_bgr
from framealigner.video import FrameTransform, SlidingVideoReader, _tonemap_to_sdr, grab_frame_at, probe_borders, probe_video
from framealigner.workspace import ProjectWorkspace
from server.api import runner


def test_deinterlaced_frames_keep_their_time(tmp_path):
    """bwdif halves the time base; reading it with the stream's own put every frame at twice its time."""
    still = picture(320, 240)
    p = write_video(
        tmp_path / "i.mkv", (np.roll(still, i, axis=1) for i in range(25 * 8)), fps=25,
        options={"x264-params": "interlaced=1:tff=1"}, setup=lambda st: setattr(st.codec_context, "flags", st.codec_context.flags | 0x40000),
    )
    with SlidingVideoReader(str(p), FrameTransform(deinterlace=True)) as r:
        for centre in (2.0, 5.0):
            got = [f.pts for f in r.get_window(centre, 0.5)]
            assert 22 <= len(got) <= 28 and abs(np.mean(got) - centre) < 0.06, got


def test_memory_budget_shortens_the_buffer(tmp_path):
    p = write_video(tmp_path / "v.mkv", (picture(640, 360, i % 3) for i in range(24 * 12)))
    with SlidingVideoReader(str(p), FrameTransform(), max_buffer_sec=10, memory_budget=1e7) as small, \
            SlidingVideoReader(str(p), FrameTransform(), max_buffer_sec=10) as normal:
        assert small.max_window_sec == 2.5 and normal.max_window_sec > 8
        assert len(small.get_window(5.0, 1.0)) == len(normal.get_window(5.0, 1.0))


@pytest.mark.parametrize("size, matrix", [((1280, 720), "bt709"), ((640, 480), "smpte170m")])
def test_untagged_colour_follows_the_picture_size(tmp_path, size, matrix):
    """Files without a colour tag: HD is BT.709, SD is BT.601, the way players read them."""
    colours = [(40, 40, 200), (40, 170, 60), (190, 60, 40), (150, 190, 225)]
    w, h = size
    img = np.zeros((h, w, 3), np.uint8)
    for i, c in enumerate(colours):
        img[:, i * w // 4:(i + 1) * w // 4] = c
    p = tmp_path / "c.mkv"
    with av.open(str(p), "w") as out:
        st = out.add_stream("libx264", rate=24)
        st.width, st.height, st.pix_fmt, st.options = w, h, "yuv420p", {"crf": "6"}
        for _ in range(6):
            f = av.VideoFrame.from_ndarray(img, format="bgr24").reformat(
                format="yuv420p", dst_colorspace="ITU709" if matrix == "bt709" else "ITU601")
            f.colorspace = 2  # unspecified
            for pk in st.encode(f):
                out.mux(pk)
        for pk in st.encode():
            out.mux(pk)
    _, got = grab_frame_at(str(p), 0.1)
    worst = max(int(np.abs(got[h // 2, i * w // 4 + w // 8].astype(int) - c).max()) for i, c in enumerate(colours))
    assert worst <= 4


def test_dark_scenes_are_not_mistaken_for_borders(tmp_path):
    bright = picture(640, 480)
    night = bright.copy()
    night[:, :140] = 0
    p = write_video(tmp_path / "n.mkv", (night if (i // 8) % 3 == 0 else bright for i in range(120)), fps=4, options={"g": "1"})
    r = probe_borders(probe_video(p, check_interlacing=False), PreprocessConfig())
    assert r is None or (r.left <= 4 and r.right >= 636)
    boxed = cv2.copyMakeBorder(bright[:, 80:560], 0, 0, 80, 80, cv2.BORDER_CONSTANT)  # real side bars
    r = probe_borders(probe_video(write_video(tmp_path / "b.mkv", (boxed for _ in range(60)), fps=4), check_interlacing=False), PreprocessConfig())
    assert abs(r.left - 80) <= 4 and abs(r.right - 560) <= 4


def test_hdr_curves_and_colours():
    half = np.full((1, 1, 3), 0.5, np.float32)
    pq, hlg = (float(_tonemap_to_sdr(half, t)[0, 0, 0]) for t in ("pq", "hlg"))
    assert abs(pq - hlg) > 0.05  # two different curves, not one used for both
    grey = _tonemap_to_sdr(np.full((1, 1, 3), 0.6, np.float32))[0, 0]
    assert np.ptp(grey) < 0.01  # the wide-gamut conversion keeps greys grey
    red = _tonemap_to_sdr(np.float32([[[0.6, 0.4, 0.4]]]))[0, 0]
    assert red[0] > red[1] and red[0] > red[2]


# ---------------------------------------------------------------- timelines

def test_small_edits_split_the_timeline_and_strays_do_not():
    """Offsets like those of a real LaserDisc and Blu-ray pair: about 3.3 s, then 2.75 s, then 2 s."""
    def off(t):
        return 0.0 if t < 96 else 3.35 if t < 789 else 2.75 if t < 1041 else 2.0
    anchors = [SyncAnchor(float(t), t + off(t), 0.92) for t in range(20, 1500, 45)]
    anchors += [SyncAnchor(363.0, 364.25, 0.9), SyncAnchor(449.0, 450.63, 0.9)]  # repeats matched by mistake
    tm = fit_piecewise_timemap(anchors, 0.0, 1500.0, jump_threshold_sec=SyncConfig().bisect_jump_threshold_sec)
    assert len(tm.segments) == 4
    for t in (50, 400, 900, 1300):
        assert abs(tm.lr_to_hr(t) - t - off(t)) < 0.1


@pytest.fixture(scope="module")
def edited(tmp_path_factory):
    """HR has an 8-second scene that LR lacks."""
    d = tmp_path_factory.mktemp("edited")
    shots = [picture(640, 480, seed=300 + s) for s in range(40)]
    lr_order = [s for s in range(40) if not 10 <= s < 18]

    def play(order, size):
        for s in order:
            for f in range(24):
                yield cv2.resize(np.roll(shots[s], f, axis=1), size, interpolation=cv2.INTER_AREA)
    return probe_video(write_video(d / "lr.mkv", play(lr_order, (320, 240)))), probe_video(write_video(d / "hr.mkv", play(range(40), (640, 480))))


def test_sync_finds_an_edit(edited):
    sol = analyze_sync(*edited, PreprocessConfig(), SyncConfig())
    assert sol.ok
    assert abs(sol.time_map.lr_to_hr(5.0) - 5.0) < 0.2 and abs(sol.time_map.lr_to_hr(25.0) - 33.0) < 0.2


def test_matcher_recovers_when_the_timeline_is_wrong(edited):
    """A trick from SRDC9: after a run of misses, search much further away instead of giving up."""
    wrong = TimeMap(segments=[SyncSegment(0.0, 32.0, 1.0, 0.0, 9, 0.9)])
    cfg = SamplingConfig(min_scene_gap_sec=0.2, enable_low_info_filter=False)
    got = [(m.t_lr, m.t_hr) for m, _ in stream_matched_pairs(*edited, FrameTransform(), FrameTransform(), wrong, cfg)]
    late = [(a, b) for a, b in got if a > 21]
    assert len(late) >= 8 and all(abs(b - a - 8.0) < 0.2 for a, b in late), got


# ---------------------------------------------------------------- whole jobs

@pytest.fixture
def show(tmp_path, clips):
    ws = ProjectWorkspace(tmp_path / "projects" / "Show")
    cfg = PipelineConfig(project_name="Show", pairs=[
        VideoPairSpec(id=n, name=n, lr_path=str(clips / "LR" / f"{n}.mkv"), hr_path=str(clips / "HR" / f"{n}.mkv"))
        for n in ("ep01", "ep02")
    ])
    cfg.curation.hr_tile_size = 256
    cfg.curation.val_size = 1
    ws.save_config(cfg)
    return ws, cfg


def job(client, url, cfg, stop_when=None, **body):
    r = client.post(url, json={"config": cfg.model_dump(), **body})
    assert r.status_code == 200, r.text
    asked = False
    for _ in range(2400):
        state = runner.state
        if not state["running"]:
            return state
        if stop_when and not asked and stop_when(state):
            asked = client.post("/api/jobs/cancel").json()["cancelled"]
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_full_pipeline_skips_the_broken_video_and_exports(show, client):
    ws, cfg = show
    state = job(client, "/api/jobs/pipeline", cfg)
    res = state["result"]
    assert state["error"] is None and not res["stopped"]
    assert [f["name"] for f in res["failed"]] == ["ep02"]
    kept = len(ws.kept_records("ep01"))
    assert kept >= 6 and res["export"]["total_source_pairs"] == kept
    assert res["export"]["variants"] == ["HR", "LR", "LR_HRColor"]
    for r in ws.kept_records("ep01").values():
        assert abs(r["t_hr"] - r["t_lr"]) < 0.17  # a slow pan matches equally well a few frames either way
        lr, hr = (imread_bgr(ws.aligned_dir("ep01") / s / r["filename"]) for s in ("LR", "HR"))
        assert hr.shape[0] == 2 * lr.shape[0] and hr.shape[1] == 2 * lr.shape[1]

    # Again: the first run is kept apart, and the second export gets its own folder
    again = job(client, "/api/jobs/pipeline", cfg)["result"]
    assert again["export"]["export_dir"].endswith("EXPORT_DATASET_2")
    old = list((ws.pair_dir("ep01") / "previous").iterdir())
    assert len(old) == 1 and len(names(old[0] / "aligned" / "LR")) == kept
    assert len(ws.kept_records("ep01")) == kept


def test_queue_exports_to_the_chosen_folder(show, client, tmp_path):
    ws, cfg = show
    cfg.pairs = cfg.pairs[:1]
    cfg.export_dir = "just a name"
    r = client.post("/api/jobs/pipeline", json={"config": cfg.model_dump()})
    assert r.status_code == 400 and "full path" in r.json()["detail"]  # said now, not after hours of aligning
    cfg.export_dir = str(tmp_path / "datasets" / "show")
    res = job(client, "/api/jobs/pipeline", cfg)["result"]
    assert res["export"]["export_dir"] == cfg.export_dir and (tmp_path / "datasets" / "show" / "manifest.json").is_file()
    assert ws.load_config().export_dir == cfg.export_dir


def test_stop_is_honest(show, client):
    ws, cfg = show
    state = job(client, "/api/jobs/sync", cfg, stop_when=lambda s: True)
    assert state["message"] == "Cancelled" and not (ws.sync_dir.is_dir() and names(ws.sync_dir))

    state = job(client, "/api/jobs/pipeline", cfg, stop_when=lambda s: s["stage"] == "export" and s["progress"] > 0.9)
    if state["message"] == "Cancelled":
        assert state["result"]["export"] is None and not (ws.root / "EXPORT_DATASET").exists()
    else:  # it finished before Stop took effect, and says so
        assert (ws.root / "EXPORT_DATASET" / "manifest.json").is_file()
    assert ws.kept_records("ep01")


def test_a_run_that_makes_nothing_gives_the_old_frames_back(show, client):
    ws, cfg = show
    cfg.pairs = cfg.pairs[:1]
    job(client, "/api/jobs/run", cfg)
    before = ws.load_records("ep01")
    cfg.sampling.match_min_ncc = 1.01  # nothing can match
    state = job(client, "/api/jobs/run", cfg)
    assert state["result"]["pairs"][0]["counts"]["matched"] == 0
    assert ws.load_records("ep01") == before and len(ws.kept_records("ep01")) >= 6
    assert names(ws.pair_dir("ep01") / "previous") == []


def test_scan_names_the_files_left_over(clips, client, tmp_path):
    for side, files in (("LR", ("a.mkv", "b.mkv")), ("HR", ("a.mkv", "c.mkv"))):
        (tmp_path / side).mkdir()
        for f in files:
            (tmp_path / side / f).write_bytes(b"")
    d = client.post("/api/scan-folders", json={"lr_folder": str(tmp_path / "LR"), "hr_folder": str(tmp_path / "HR")}).json()
    assert [p["name"] for p in d["pairs"]] == ["a"]
    assert d["unmatched"] == {"lr": ["b.mkv"], "hr": ["c.mkv"]}


def test_preview_follows_settings(show, client):
    ws, cfg = show
    job(client, "/api/jobs/sync", cfg, pair_ids=["ep01"])
    q = {"output_dir": str(ws.root), "pair_id": "ep01", "t_lr": 5.0, "apply_align": True}
    first = client.get("/api/preview/sync-meta", params=q).json()
    assert first["aligned"] and first["match_ncc"] > 0.9
    cfg.align.min_post_align_ncc = 1.01
    ws.save_config(cfg)
    assert not client.get("/api/preview/sync-meta", params=q).json()["aligned"]


def test_launcher_picks_a_free_port_and_knows_itself(monkeypatch, capsys):
    import json
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    import app

    class Other(BaseHTTPRequestHandler):
        answer = {"hello": "another program"}

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(self.answer).encode())

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port, started = server.server_address[1], []
    monkeypatch.setattr(app, "PORT", port)
    monkeypatch.setattr(app.uvicorn, "run", lambda *a, **k: started.append(k["port"]))
    monkeypatch.setattr("sys.argv", ["app.py", "--no-browser"])
    try:
        app.main()
        assert len(started) == 1 and started[0] != port  # taken by something else: use the next one
        Other.answer = {"status": "ok", "job": {}}
        app.main()
        assert len(started) == 1 and "already running" in capsys.readouterr().out
    finally:
        server.shutdown()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert not app.is_free("127.0.0.1", s.getsockname()[1])


def test_server_starts_from_the_command_line():
    code = "import app, uvicorn; uvicorn.run = lambda *a, **k: print('would serve', k['host'], k['port']); app.main()"
    import sys
    from conftest import ROOT
    out = subprocess.run([sys.executable, "-c", code, "--no-browser", "--port", "9999"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert "would serve 127.0.0.1 9999" in out.stdout, out.stderr
