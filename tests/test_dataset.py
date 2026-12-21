"""What ends up in an export, and what happens to frames from earlier runs."""

import json

import cv2
import numpy as np
import pytest
from conftest import add_frames, names, picture

from framealigner.color import coupled_regrade
from framealigner.config import ColorConfig, CurationConfig
from framealigner.curation import export_dataset, free_export_dir, rank_pool_pareto
from framealigner.pipeline import export_project
from framealigner.utils import JobCancelled, imread_bgr, imwrite_image, write_json


def pixels(folder):
    return {imread_bgr(p).tobytes() for p in folder.iterdir()}


def test_validation_frames_are_not_in_training(make_project, tmp_path):
    ws, cfg = make_project(frames=30)
    cfg.curation = CurationConfig(keep_fraction=1.0, val_size=6, hr_tile_size=256)
    res = export_project(ws, cfg, cfg.pairs, tmp_path / "out")
    assert res.val_pairs == 6 and res.train_pairs == 24
    out = tmp_path / "out"
    assert not pixels(out / "VAL" / "LR") & pixels(out / "LR")
    manifest = json.loads((out / "manifest.json").read_text())
    used_twice = {v["original_name"] for v in manifest["validation"].values()} & {v["original_name"] for v in manifest["files"].values()}
    assert not used_twice
    assert {p.split("_tile")[0].rsplit("_", 2)[0] + ".png" for p in names(out / "TILES" / "LR")} <= set(manifest["files"])


def test_small_datasets_keep_most_frames_for_training(make_project, tmp_path):
    ws, cfg = make_project(frames=10)
    cfg.curation = CurationConfig(keep_fraction=1.0, val_size=12, enable_tiling=False)
    assert export_project(ws, cfg, cfg.pairs, tmp_path / "out").val_pairs == 2


def test_only_frames_recorded_as_kept_are_exported(make_project, tmp_path):
    """Folders from before this version can hold leftovers of an older run."""
    ws, cfg = make_project(frames=6)
    imwrite_image(ws.aligned_dir("ep1") / "LR" / "ep1_00099.png", picture(256, 256, 999))
    imwrite_image(ws.aligned_dir("ep1") / "HR" / "ep1_00099.png", picture(512, 512, 999))
    ws.update_records("ep1", lambda recs: recs[0].update(status="quarantined"))  # its old copy is still in aligned
    cfg.curation = CurationConfig(enable_quality_ranking=False, create_validation_set=False, enable_tiling=False)
    export_project(ws, cfg, cfg.pairs, tmp_path / "out")
    assert names(tmp_path / "out" / "LR") == [f"ep1_{i:05d}.png" for i in range(2, 7)]


def test_scale_comes_from_the_images_not_the_setting(make_project, tmp_path):
    ws, cfg = make_project(frames=4)
    cfg.align.scale = 4  # changed after aligning at 2x
    cfg.curation = CurationConfig(hr_tile_size=256, create_validation_set=False, keep_fraction=1.0)
    res = export_project(ws, cfg, cfg.pairs, tmp_path / "out")
    assert res.scale == 2 and res.tiles_created
    for name in names(tmp_path / "out" / "TILES" / "LR"):
        lr = imread_bgr(tmp_path / "out" / "TILES" / "LR" / name)
        hr = imread_bgr(tmp_path / "out" / "TILES" / "HR" / name)
        assert hr.shape[0] == 2 * lr.shape[0] == 256
        assert cv2.absdiff(cv2.resize(hr, (128, 128), interpolation=cv2.INTER_AREA), lr).mean() < 1


def test_mixed_scales_are_refused_with_the_names(make_project, tmp_path):
    ws, cfg = make_project(videos=("ep1", "ep2"), frames=3)
    add_frames(ws, "ep2", 3, scale=4, size=128)
    with pytest.raises(ValueError, match="ep1 at 2x; ep2 at 4x"):
        export_project(ws, cfg, cfg.pairs, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_every_frame_gets_every_image_set_that_is_on(make_project, tmp_path):
    ws, cfg = make_project(videos=("ep1", "ep2"), frames=5)
    for p in (ws.aligned_dir("ep2") / "LR").iterdir():  # only ep2 was regraded, and by another method
        imwrite_image(ws.aligned_dir("ep2") / "LR_HRColor" / p.name, np.zeros((256, 256, 3), np.uint8))
    ws.update_records("ep2", lambda recs: [r.update(color={"LR_HRColor": {"method": "reinhard"}}) for r in recs])
    imwrite_image(ws.aligned_dir("ep1") / "HR_LRColor" / "ep1_00001.png", picture(512, 512))  # switched off now
    cfg.curation = CurationConfig(create_validation_set=False, keep_fraction=1.0, hr_tile_size=256)
    out = tmp_path / "out"
    res = export_project(ws, cfg, cfg.pairs, out)
    assert res.variants == ["HR", "LR", "LR_HRColor"]
    assert names(out / "LR_HRColor") == names(out / "LR") == names(out / "HR") and len(names(out / "LR")) == 10
    assert names(out / "TILES" / "LR_HRColor") == names(out / "TILES" / "HR")
    assert all(imread_bgr(p).mean() > 20 for p in (out / "LR_HRColor").iterdir())


def test_identical_frames_do_not_overwrite_each_other(make_project, tmp_path):
    ws, cfg = make_project(videos=("ep1", "ep2"), frames=3)
    add_frames(ws, "ep2", 3)  # the same pictures as ep1
    cfg.curation = CurationConfig(naming_scheme="hash", create_validation_set=False, keep_fraction=1.0, enable_tiling=False, dedupe_across_videos=False)
    export_project(ws, cfg, cfg.pairs, tmp_path / "out")
    assert len(names(tmp_path / "out" / "LR")) == 6


def test_export_never_mixes_into_an_older_one(make_project, tmp_path):
    ws, cfg = make_project(frames=3)
    out = tmp_path / "out"
    assert free_export_dir(out) == out
    export_project(ws, cfg, cfg.pairs, out)
    assert free_export_dir(out).name == "out_2"
    with pytest.raises(ValueError, match="already has files"):
        export_project(ws, cfg, cfg.pairs, out)
    assert (out / "manifest.json").is_file()


def test_stopped_or_failed_export_leaves_nothing_behind(make_project, tmp_path, monkeypatch):
    ws, cfg = make_project(frames=8)
    out, calls = tmp_path / "out", []
    with pytest.raises(JobCancelled):
        export_project(ws, cfg, cfg.pairs, out, progress_cb=lambda m, f: calls.append(m), cancel_check=lambda: "Writing tiles" in calls)
    assert not out.exists()

    def disk_full(*_):
        raise OSError("No space left on device")
    monkeypatch.setattr("framealigner.curation.imwrite_image", disk_full)
    with pytest.raises(OSError, match="No space"):
        export_project(ws, cfg, cfg.pairs, out)
    assert not out.exists()
    assert len(ws.kept_records("ep1")) == 8


def test_an_image_that_cannot_be_saved_is_an_error(tmp_path):
    (tmp_path / "file").write_text("")
    with pytest.raises(OSError):
        imwrite_image(tmp_path / "file" / "x.png", np.zeros((8, 8, 3), np.uint8))


def test_new_run_moves_the_old_frames_aside(make_project):
    ws, _ = make_project(frames=3)
    add_frames(ws, "ep1", 3)
    ws.set_quarantined("ep1", ["ep1_00002.png"], True)
    moved = ws.archive_frames("ep1")
    assert moved.parent.name == "previous"
    assert names(moved / "aligned" / "LR") == ["ep1_00001.png", "ep1_00003.png"]
    assert names(moved / "quarantine" / "LR") == ["ep1_00002.png"]
    assert (moved / "records.json").is_file()
    assert ws.load_records("ep1") == [] and not ws.aligned_dir("ep1").exists()
    assert ws.archive_frames("ep1") is None  # nothing there now
    ws.restore_archive("ep1", moved)
    assert len(ws.kept_records("ep1")) == 2 and not moved.exists()


def test_ranking_puts_unmeasurable_frames_last():
    """As in SRDC9: a blank frame has no edges to measure and must not get an average rank."""
    good = dict(edge_sharpness=0.5, detail=0.5, blockiness=0.1, ringing=0.1, noise=0.01)
    pool = [{**good, "edge_sharpness": 0.5 - i * 0.05, "detail": 0.5 - i * 0.05} for i in range(6)]
    blank = {**good, "edge_sharpness": float("nan"), "detail": float("nan"), "ringing": float("nan")}
    assert rank_pool_pareto([blank, *pool], CurationConfig()).argmin() == 0


def test_regrade_falls_back_when_a_frame_has_too_few_colours():
    """SRDC9's rule: a frame in one tint can't pin down a full colour matrix."""
    rng = np.random.default_rng(0)
    grey = cv2.GaussianBlur(rng.integers(40, 200, (256, 256)).astype(np.float32), (0, 0), 6)
    grey = cv2.normalize(grey, None, 40, 200, cv2.NORM_MINMAX)
    lr = np.clip(np.dstack([grey * 0.8, grey * 0.9, grey]) + rng.normal(0, 1, (256, 256, 3)), 0, 255).astype(np.uint8)
    hr = np.clip(lr * 1.05 + 4, 0, 255).astype(np.uint8)
    _, rep = coupled_regrade(lr, hr, lr, hr)
    assert rep.tier == "curves_offset"
    colourful = cv2.GaussianBlur(picture(256, 256), (0, 0), 1)
    assert coupled_regrade(colourful, colourful, colourful, colourful)[1].tier == "full"


def test_export_without_kept_frames_explains_itself(make_project, tmp_path):
    ws, cfg = make_project(frames=2)
    write_json(ws.records_file("ep1"), [])
    with pytest.raises(ValueError, match="No kept frames"):
        export_project(ws, cfg, cfg.pairs, tmp_path / "out")
    with pytest.raises(ValueError, match="No kept frames"):
        export_dataset([], tmp_path / "out2", CurationConfig(), ColorConfig())
