"""A transfer that stretches the same part of every frame, like Angel Cop's LaserDisc."""

import cv2
import numpy as np
import pytest
from conftest import picture, write_video
from test_synthetic import _make_rich_cel_frame

from framealigner.aligner import align_pair, fit_whole_frame
from framealigner.config import AlignConfig, PipelineConfig, VideoPairSpec
from framealigner.distortion import Distortion, local_shifts, measure
from framealigner.pipeline import run_align_for_pair
from framealigner.qc import check_lines_up
from framealigner.workspace import ProjectWorkspace

W, H = 480, 360


def stretch(lr, size=7.0, reach=90.0):
    """Move the left of the picture sideways: `size` pixels at the edge, fading out over `reach`."""
    x, y = np.meshgrid(np.arange(lr.shape[1], dtype=np.float32), np.arange(lr.shape[0], dtype=np.float32))
    return cv2.remap(lr, x + size * np.clip(1 - x / reach, 0, 1) ** 1.5, y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def pair(seed, **kw):
    hr = cv2.GaussianBlur(_make_rich_cel_frame(2 * W, 2 * H, seed=seed), (0, 0), 0.8)
    lr = cv2.resize(hr, (W, H), interpolation=cv2.INTER_AREA)
    return (stretch(lr, **kw) if kw.get("size", 1) else lr), hr


def left_error(lr, hr):
    g = [cv2.cvtColor(i, cv2.COLOR_BGR2GRAY).astype(np.float32) for i in (lr, cv2.resize(hr, lr.shape[1::-1], interpolation=cv2.INTER_AREA))]
    s = local_shifts(*g)
    s = s[s[:, 0] < 100]
    return float(np.mean(np.hypot(s[:, 2], s[:, 3])))


@pytest.fixture(scope="module")
def found():
    return measure([pair(s) for s in range(20)], fit_whole_frame)[0]


def test_the_stretch_is_measured(found):
    assert found is not None and found.frames >= 10
    dx, dy = found.field(W, H)
    x = np.arange(W)
    want = 7.0 * np.clip(1 - x / 90.0, 0, 1) ** 1.5
    assert np.abs(dx[40:-40].mean(axis=0) - want)[20:-20].max() < 0.8
    assert np.abs(dy).max() < 0.8


@pytest.mark.parametrize("mode", ["warp_hr", "warp_lr"])
@pytest.mark.parametrize("flow", ["none", "dis"])
def test_frames_line_up_once_it_is_known(found, mode, flow):
    lr, hr = pair(77)
    cfg = AlignConfig(mode=mode, flow_method=flow)
    before, after = align_pair(lr, hr, cfg), align_pair(lr, hr, cfg, found)
    assert before.ok and after.ok and "tape" in after.method_used
    assert after.hr_aligned.shape[0] == 2 * after.lr_aligned.shape[0] and after.hr_aligned.shape[1] == 2 * after.lr_aligned.shape[1]
    was, now = left_error(before.lr_aligned, before.hr_aligned), left_error(after.lr_aligned, after.hr_aligned)
    assert now < 0.5 and now < was / 2
    if mode == "warp_hr":  # LR pixels are never touched
        assert cv2.matchTemplate(lr, after.lr_aligned, cv2.TM_SQDIFF).min() == 0


def test_a_normal_video_is_left_alone():
    got, info = measure([pair(s, size=0) for s in range(16)], fit_whole_frame)
    assert got is None and info["frames"] >= 10


def test_a_wobble_that_changes_every_frame_is_not_mistaken_for_a_stretch():
    rng = np.random.default_rng(1)
    got, _ = measure([pair(s, size=float(rng.uniform(-7, 7))) for s in range(24)], fit_whole_frame)
    assert got is None


def test_too_few_frames_prove_nothing():
    assert measure([pair(s) for s in range(5)], fit_whole_frame)[0] is None
    assert measure([], fit_whole_frame)[0] is None


def test_survives_being_saved(found):
    again = Distortion.from_dict(found.to_dict())
    assert np.abs(again.dx - found.dx).max() < 0.001 and again.width == W
    assert Distortion.from_dict(None) is None


def test_a_shifted_side_does_not_pass():
    lr, hr = pair(5)
    good = cv2.resize(hr, (W, H), interpolation=cv2.INTER_AREA)
    assert check_lines_up(lr, hr)[0]
    assert not check_lines_up(good, hr)[0]
    assert not check_lines_up(np.roll(good, 1, axis=1), hr)[0]
    assert check_lines_up(np.zeros_like(good), hr) == (False, 0.0)


def test_whole_run_measures_once_and_corrects(tmp_path):
    def frames(k):
        for s in range(14):
            hr = picture(2 * W, 2 * H, seed=200 + s)
            for f in range(24):
                moved = np.roll(hr, f, axis=1)
                yield moved if k else stretch(cv2.resize(moved, (W, H), interpolation=cv2.INTER_AREA))
    paths = [str(write_video(tmp_path / n / "ep.mkv", frames(k))) for k, n in enumerate(("LR", "HR"))]
    spec = VideoPairSpec(id="p", name="ep", lr_path=paths[0], hr_path=paths[1])
    cfg = PipelineConfig(pairs=[spec])
    ws = ProjectWorkspace(tmp_path / "project")
    ws.save_config(cfg)

    events = []
    res = run_align_for_pair(ws, spec, cfg, emit=events.append)
    assert res["counts"]["kept"] >= 10, res
    recs = [r for r in ws.load_records("ep") if r["status"] == "kept"]
    assert all("tape" in r["align"]["method_used"] for r in recs)
    saved = ws.load_sync(spec, cfg)["distortion"]
    assert saved["grid"]["largest_px"] > 3
    shown = [e["progress"] for e in events if e["type"] == "progress" and e["stage"] in ("measure", "process")]
    assert shown == sorted(shown)

    # The second run reuses it, and switching it off leaves the frames as they were
    events.clear()
    run_align_for_pair(ws, spec, cfg, emit=events.append)
    assert not [e for e in events if e.get("stage") == "measure"]
    cfg.align.correct_distortion = False
    run_align_for_pair(ws, spec, cfg, emit=events.append)
    assert not any("tape" in r["align"]["method_used"] for r in ws.load_records("ep"))
