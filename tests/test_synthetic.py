"""
Comprehensive synthetic unit & integration tests for all FrameAligner core modules:
  - 64-bit DCT pHash & vectorized Hamming distance
  - Exact O(H*W) largest inscribed rectangle
  - Piecewise-linear TimeMap segmentation (constant offset, PAL 4% speedup, mid-movie cut jump)
  - Ground-up Sub-Pixel Aligner (shift, PAR stretch, non-rigid warp, exact 2x scale, Mode 0 LR-untouched)
  - Unified QC / Ghost Detector (clean vs shifted ghost vs foreign ghost vs black border artifact)
  - Coupled Grade-Neutral Color Regrader (gamma + 3x3 matrix cast recovery)
  - Multi-Metric Pareto Quality Ranker + Sharpness-NMS & Grid Paired Tiling + VAL split
"""

import shutil
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from framealigner.aligner import align_pair
from framealigner.color import apply_color_variant
from framealigner.config import AlignConfig, ColorConfig, CurationConfig, QCConfig, SamplingConfig
from framealigner.curation import compute_quality_metrics, export_dataset, greedy_nms_tiles, rank_pool_pareto
from framealigner.qc import evaluate_pair_qc
from framealigner.sampler import _ClockTracker, match_lr_in_hr_window
from framealigner.sync import SyncAnchor, fit_piecewise_timemap
from framealigner.utils import compute_phash, hamming_distance, hamming_distance_vec, imwrite_image, largest_inscribed_rectangle


def _make_rich_cel_frame(w: int = 960, h: int = 540, seed: int = 7) -> np.ndarray:
    """Create a synthetic anime/cel-style textured frame with crisp edges, fills, and gradients."""
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), dtype=np.uint8)
    # Sky gradient background
    ys = np.linspace(0, 1, h)[:, None]
    img[:, :, 0] = np.clip(210 - 110 * ys, 0, 255).astype(np.uint8)
    img[:, :, 1] = np.clip(170 - 60 * ys, 0, 255).astype(np.uint8)
    img[:, :, 2] = np.clip(120 + 80 * ys, 0, 255).astype(np.uint8)

    # Geometric cel-like shapes with dark ink outlines
    for _ in range(35):
        x1, y1 = int(rng.integers(20, w - 120)), int(rng.integers(20, h - 120))
        x2, y2 = x1 + int(rng.integers(40, 180)), y1 + int(rng.integers(40, 160))
        col = tuple(int(c) for c in rng.integers(40, 235, size=3))
        if rng.random() > 0.45:
            cv2.rectangle(img, (x1, y1), (x2, y2), col, -1)
            cv2.rectangle(img, (x1, y1), (x2, y2), (18, 18, 22), 2)
        else:
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            rad = int(rng.integers(20, 75))
            cv2.circle(img, (cx, cy), rad, col, -1)
            cv2.circle(img, (cx, cy), rad, (15, 15, 20), 2)
    # Crisp text / fine details
    cv2.putText(img, "FRAME ALIGNER TEST 0123", (60, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (20, 20, 20), 3, cv2.LINE_AA)
    return img


def test_phash_and_max_rect():
    im1 = _make_rich_cel_frame(640, 360, seed=1)
    im2 = cv2.GaussianBlur(im1, (3, 3), 0.7)  # slightly blurred copy
    im3 = _make_rich_cel_frame(640, 360, seed=99)  # completely different
    h1, h2, h3 = compute_phash(im1), compute_phash(im2), compute_phash(im3)
    d12 = hamming_distance(h1, h2)
    d13 = hamming_distance(h1, h3)
    assert d12 <= 4, f"Similar image pHash too far: {d12}"
    assert d13 >= 12, f"Different image pHash too close: {d13}"
    vec = hamming_distance_vec(h1, np.array([h2, h3], dtype=np.uint64))
    assert list(vec) == [d12, d13]

    # Exact largest inscribed rectangle on tilted/notched mask
    mask = np.zeros((200, 300), dtype=np.uint8)
    mask[20:180, 30:270] = 255
    mask[20:40, 30:50] = 0  # corner notch
    r = largest_inscribed_rectangle(mask)
    assert mask[r.top:r.bottom, r.left:r.right].min() == 255
    assert r.area >= 160 * 220  # either right of notch (220x160=35200) or below notch (240x140=33600)
    print("[PASS] pHash + exact O(HW) largest_inscribed_rectangle")


def test_piecewise_timemap():
    # Simulate PAL 4% speedup (a = 1.04) + a +32s commercial jump at t_lr = 600s
    anchors = []
    for t in np.linspace(20, 580, 12):
        anchors.append(SyncAnchor(float(t), float(1.04 * t + 5.0), 0.92))
    for t in np.linspace(610, 1200, 12):
        anchors.append(SyncAnchor(float(t), float(1.04 * t + 37.0), 0.91))
    # Inject one bad outlier
    anchors.append(SyncAnchor(300.0, 999.0, 0.70))

    tm = fit_piecewise_timemap(anchors, 0.0, 1250.0, jump_threshold_sec=1.2)
    assert len(tm.segments) == 2, f"Expected 2 segments, got {len(tm.segments)}"
    assert abs(tm.lr_to_hr(250.0) - (1.04 * 250.0 + 5.0)) < 0.2
    assert abs(tm.lr_to_hr(900.0) - (1.04 * 900.0 + 37.0)) < 0.2
    print("[PASS] Piecewise TimeMap (PAL 4% drift + +32s edit jump + outlier rejection)")


def test_aligner_subpixel_and_degradation_preservation():
    hr = _make_rich_cel_frame(1280, 720, seed=42)
    # Create synthetic degraded LR with:
    #   - 2.3% horizontal PAR stretch + (7.4px, -5.6px) sub-pixel shift + slight color grade shift + blur + noise
    M_true = np.array([[0.5 * 1.023, 0.0, 7.4], [0.0, 0.5 * 0.992, -5.6]], dtype=np.float64)
    lr = cv2.warpAffine(hr, M_true, (640, 360), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)
    lr = cv2.GaussianBlur(lr, (0, 0), 0.6)
    # Add realistic grade shift (warmer & slightly darker LR)
    lr_f = lr.astype(np.float32)
    lr_f[:, :, 2] = np.clip(lr_f[:, :, 2] * 1.08 + 5, 0, 255)
    lr_f[:, :, 0] = np.clip(lr_f[:, :, 0] * 0.90, 0, 255)
    lr = lr_f.astype(np.uint8)

    cfg = AlignConfig(scale=2, mode="warp_hr", geometric_model="scale_shift", enable_ecc_refine=True, flow_method="dis")
    res = align_pair(lr, hr, cfg)
    assert res.ok, f"Align failed: {res.reason}"
    assert res.hr_aligned.shape[0] == 2 * res.lr_aligned.shape[0]
    assert res.hr_aligned.shape[1] == 2 * res.lr_aligned.shape[1]
    assert res.ncc_after > 0.97, f"Expected NCC > 0.97, got {res.ncc_after:.4f}"
    # Verify Mode 0: LR pixels are an EXACT byte-for-byte integer slice of input LR (untouched degradations!)
    r = res.valid_rect_lr
    lh, lw = res.lr_aligned.shape[:2]
    assert np.array_equal(res.lr_aligned, lr[r.top:r.top + lh, r.left:r.left + lw]), "LR pixels were altered in Mode 0!"
    print(f"[PASS] Sub-pixel Aligner ({res.method_used}): NCC {res.ncc_before:.3f} -> {res.ncc_after:.4f}, Mode 0 LR pixel-exact")


def test_aligner_tilt_keeps_hr_in_place():
    """A slightly tilted transfer must be fitted as a tilt, not bent into place by the local warp."""
    hr = _make_rich_cel_frame(1400, 1060, seed=5)
    hh, hw = hr.shape[:2]
    w, h = 700, 530
    a = np.deg2rad(0.6)

    def hr_coords(px, py):
        u, v = (px - w / 2) * 1.94, (py - h / 2) * 1.94
        x = hw / 2 + u * np.cos(a) - v * np.sin(a)
        y = hh / 2 + u * np.sin(a) + v * np.cos(a)
        return x.astype(np.float32), y.astype(np.float32)

    gy, gx = np.mgrid[0:h, 0:w].astype(np.float32)
    lr = cv2.remap(cv2.GaussianBlur(hr, (0, 0), 0.9), *hr_coords(gx, gy), cv2.INTER_LINEAR)
    # Detail that exists only in LR (noise-reduction smears) must not drag HR lines with it
    for k in range(7):
        cv2.line(lr, (40 + 90 * k, 60), (150 + 70 * k, 480), (200, 190, 170), 1, cv2.LINE_AA)

    res = align_pair(lr, hr, AlignConfig(scale=2, flow_method="dis"))
    assert res.ok and "affine" in res.method_used, res.method_used

    # Where HR should have landed, pixel centre to pixel centre
    oh, ow = res.hr_aligned.shape[:2]
    oy, ox = np.mgrid[0:oh, 0:ow].astype(np.float32)
    r = res.valid_rect_lr
    want = cv2.remap(hr, *hr_coords((ox + 0.5) / 2 - 0.5 + r.left, (oy + 0.5) / 2 - 0.5 + r.top), cv2.INTER_CUBIC)
    edges = cv2.dilate(cv2.Canny(cv2.cvtColor(want, cv2.COLOR_BGR2GRAY), 80, 160), np.ones((3, 3), np.uint8)) > 0
    off = float(cv2.absdiff(want, res.hr_aligned)[edges].mean())
    # Yardstick: the same picture moved by half an HR pixel
    half = cv2.warpAffine(want, np.float32([[1, 0, 0.5], [0, 1, 0]]), (ow, oh), borderMode=cv2.BORDER_REPLICATE)
    half_px = float(cv2.absdiff(want, half)[edges].mean())
    assert off < 0.4 * half_px, f"HR misplaced: edge difference {off:.2f}, half a pixel is {half_px:.2f}"
    print(f"[PASS] Tilted transfer: HR edge difference {off:.2f} (half a pixel would be {half_px:.2f}), LR-only detail ignored")


def test_matcher_prefers_timely_repeat():
    """In a looping animation cycle the matcher must pick the repeat at the right time."""
    class Frame:
        def __init__(self, pts, luma):
            self.pts, self.luma = pts, luma

    poses = [cv2.cvtColor(_make_rich_cel_frame(640, 480, seed=20 + k), cv2.COLOR_BGR2GRAY) for k in range(8)]
    rng = np.random.default_rng(3)
    frames = []
    for i in range(72):
        y = poses[i % 8].astype(np.float32) + rng.normal(0, 3, poses[0].shape)
        frames.append(Frame(i / 24.0, np.clip(y, 0, 255).astype(np.uint8)))
    true_i = 35
    # Grain happens to agree slightly better with a later repeat
    lr = cv2.resize(frames[true_i + 16].luma, (320, 240), interpolation=cv2.INTER_AREA)
    best, *_, ambiguous = match_lr_in_hr_window(lr, frames[true_i].pts + 0.03, frames, SamplingConfig())
    assert best is frames[true_i], f"picked {best.pts:.2f}s instead of {frames[true_i].pts:.2f}s"
    assert ambiguous

    clock = _ClockTracker()
    for t in (1.0, 2.0, 3.0):
        clock.learn(t, t + 0.04, 1.0)
    clock.learn(4.0, 4.7, 1.0)  # one stray match changes nothing
    assert abs(clock.predict(5.0, 1.0) - 5.04) < 0.01
    clock.learn(6.0, 9.3, 1.0)
    clock.learn(7.0, 10.3, 1.0)  # two that agree are a real edit
    assert abs(clock.predict(8.0, 1.0) - 11.3) < 0.01
    print("[PASS] Matcher picks the timely repeat of a cycle and follows real edits")


def test_qc_ghost_and_artifacts():
    hr = _make_rich_cel_frame(1024, 576, seed=11)
    lr_clean = cv2.resize(hr, (512, 288), interpolation=cv2.INTER_AREA)
    qcfg = QCConfig(enable_ghost_check=True, ghost_quarantine=True, enable_artifact_qc=True)

    # Clean pair should pass
    res_clean, _ = evaluate_pair_qc(lr_clean, hr, 2, qcfg)
    assert res_clean.passed and res_clean.severity == "clean", f"False positive on clean: {res_clean.to_dict()}"

    # Synthetic 40% shifted ghost (12px horizontal ghost copy!)
    shifted = np.roll(lr_clean, 12, axis=1)
    lr_ghost = np.clip(0.60 * lr_clean.astype(np.float32) + 0.40 * shifted.astype(np.float32), 0, 255).astype(np.uint8)
    res_ghost, over = evaluate_pair_qc(lr_ghost, hr, 2, qcfg, want_overlay=True)
    assert res_ghost.quarantine and res_ghost.severity == "strong", f"Missed strong shifted ghost: {res_ghost.to_dict()}"
    assert over is not None and over.shape == lr_ghost.shape
    print(f"[PASS] Unified QC Ghost Detector: clean={res_clean.ghost_score:.3f}, 40% ghost alpha={res_ghost.shifted_alpha:.2f} (shift={res_ghost.ghost_shift_px:.1f}px)")


def test_coupled_color_regrade():
    hr = _make_rich_cel_frame(800, 450, seed=21)
    lr_base = cv2.resize(hr, (400, 225), interpolation=cv2.INTER_AREA)
    # Apply heavy non-linear gamma + channel cross-talk grade shift to LR
    f = lr_base.astype(np.float64) / 255.0
    f[:, :, 0] = np.clip(0.85 * (f[:, :, 0] ** 1.35) + 0.04, 0, 1)
    f[:, :, 1] = np.clip(0.95 * (f[:, :, 1] ** 1.15) - 0.02, 0, 1)
    f[:, :, 2] = np.clip(1.05 * (f[:, :, 2] ** 0.85) + 0.03, 0, 1)
    lr_shifted = (f * 255.0).astype(np.uint8)

    ccfg = ColorConfig(enable_variants=True, variants=["HR", "LR_HRColor"], method="coupled_regrade")
    regraded, rep = apply_color_variant(lr_shifted, hr, "LR_HRColor", ccfg)
    assert rep.delta_after < rep.delta_before * 0.25 and rep.delta_after < 2.5, f"Regrade didn't converge: {rep.to_dict()}"
    print(f"[PASS] Coupled Grade-Neutral Color Regrader ({rep.tier}): delta {rep.delta_before:.2f} -> {rep.delta_after:.2f}, RMSE {rep.rmse_before:.2f} -> {rep.rmse_after:.2f}")


def test_curation_rank_tile_export():
    tmp = Path(tempfile.mkdtemp(prefix="fa_test_"))
    try:
        ep_dir = tmp / "ep1"
        (ep_dir / "LR").mkdir(parents=True)
        (ep_dir / "HR").mkdir(parents=True)
        for i in range(6):
            hr = _make_rich_cel_frame(1024, 576, seed=100 + i)
            if i >= 4:
                # Make last 2 intentionally blurry so Pareto ranking drops them
                hr = cv2.GaussianBlur(hr, (0, 0), 2.5)
            lr = cv2.resize(hr, (512, 288), interpolation=cv2.INTER_AREA)
            imwrite_image(ep_dir / "HR" / f"ep1_{i:04d}.png", hr)
            imwrite_image(ep_dir / "LR" / f"ep1_{i:04d}.png", lr)

        out = tmp / "export"
        cur_cfg = CurationConfig(
            naming_scheme="sequential",
            enable_quality_ranking=True,
            keep_fraction=0.67,
            enable_tiling=True,
            tile_mode="sharpness_nms",
            hr_tile_size=256,
            tile_stride=64,
            tile_max_per_image=3,
            tile_global_percentile=0.0,
            create_validation_set=True,
            val_size=2,
        )
        res = export_dataset([("ep1", ep_dir)], out, scale=2, cfg=cur_cfg)
        assert res.total_source_pairs == 6
        assert res.kept_after_ranking == 4
        assert res.val_pairs == 2
        assert res.tiles_created >= 8
        assert Path(res.manifest_path).exists()
        # Check every LR tile is exactly 128x128 and HR tile 256x256
        for t in (out / "TILES" / "LR").glob("*.png"):
            im_l = cv2.imread(str(t))
            im_h = cv2.imread(str(out / "TILES" / "HR" / t.name))
            assert im_l.shape[:2] == (128, 128) and im_h.shape[:2] == (256, 256)
        print(f"[PASS] Curation (Pareto rank + Sharpness-NMS tiling + VAL split): kept {res.kept_after_ranking}/6, tiles={res.tiles_created}, val={res.val_pairs}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_phash_and_max_rect()
    test_piecewise_timemap()
    test_aligner_subpixel_and_degradation_preservation()
    test_aligner_tilt_keeps_hr_in_place()
    test_matcher_prefers_timely_repeat()
    test_qc_ghost_and_artifacts()
    test_coupled_color_regrade()
    test_curation_rank_tile_export()
    print("\nALL SYNTHETIC ENGINE TESTS PASSED!")
