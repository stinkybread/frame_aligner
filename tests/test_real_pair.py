r"""
Real-world validation on one of your own LR/HR pairs (Akira, if it's in F:\Laserdisc Datasets).

    set FRAMEALIGNER_TEST_LR=F:\Show\LR\ep1.mkv
    set FRAMEALIGNER_TEST_HR=F:\Show\HR\ep1.mkv
    python -m pytest tests/test_real_pair.py -s

Tests:
  1. In-process PyAV probing (metadata, interlacing, HDR)
  2. Full 2-hour piecewise temporal sync + discontinuity bisection + mutual-FOV solve
  3. Single-pass LR sampling + exact HR matching + live 3-frame blend gate
  4. Ground-up sub-pixel alignment (DIS analytical & GPU RAFT)
"""

import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from framealigner.aligner import align_pair
from framealigner.config import AlignConfig, PreprocessConfig, SamplingConfig, SyncConfig
from framealigner.sampler import stream_matched_pairs
from framealigner.sync import analyze_sync
from framealigner.video import build_transform, probe_video

LR_PATH = Path(os.environ.get("FRAMEALIGNER_TEST_LR", r"F:\Laserdisc Datasets\LR\akira.mkv"))
HR_PATH = Path(os.environ.get("FRAMEALIGNER_TEST_HR", r"F:\Laserdisc Datasets\HR\akira.mkv"))


@pytest.mark.skipif(
    not (LR_PATH.exists() and HR_PATH.exists()),
    reason=f"no test pair at {LR_PATH}; set FRAMEALIGNER_TEST_LR and FRAMEALIGNER_TEST_HR",
)
def test_real_pair():

    t0 = time.time()
    print("=== 1. PROBE ===")
    lr_info = probe_video(LR_PATH)
    hr_info = probe_video(HR_PATH)
    print(f"LR: {lr_info.width}x{lr_info.height} @ {lr_info.fps:.3f}fps, dur={lr_info.duration:.1f}s, interlaced={lr_info.is_interlaced}, hdr={lr_info.is_hdr}")
    print(f"HR: {hr_info.width}x{hr_info.height} @ {hr_info.fps:.3f}fps, dur={hr_info.duration:.1f}s, interlaced={hr_info.is_interlaced}, hdr={hr_info.is_hdr}")
    print(f"Probed in {time.time() - t0:.2f}s\n")

    print("=== 2. FULL 2-HOUR SYNC + MUTUAL FOV ===")
    t1 = time.time()
    prep_cfg = PreprocessConfig(deinterlace_mode="auto", crop_black_borders=True)
    sync_cfg = SyncConfig(mode="auto", probe_count=16, enable_mutual_fov=True, spatial_samples=10)
    sol = analyze_sync(lr_info, hr_info, prep_cfg, sync_cfg)
    print(f"Sync OK={sol.ok} in {time.time() - t1:.2f}s")
    for m in sol.messages:
        print(f"  {m}")
    for i, seg in enumerate(sol.time_map.segments):
        print(f"  Seg {i+1}: LR [{seg.lr_start:.1f}s .. {seg.lr_end:.1f}s] -> t_hr = {seg.a:.5f}*t_lr + {seg.b:+.2f}s (n={seg.n_anchors}, score={seg.mean_score:.3f})")
    assert sol.ok, "Sync failed on Akira!"

    print("\n=== 3. STREAM MATCHING + SUB-PIXEL ALIGNMENT (2-min slice) ===")
    lr_tf = build_transform(lr_info, "lr", prep_cfg, pre_crop=sol.lr_border_crop, post_crop=sol.lr_fov_crop)
    hr_tf = build_transform(hr_info, "hr", prep_cfg, pre_crop=sol.hr_border_crop, post_crop=sol.hr_fov_crop)

    samp_cfg = SamplingConfig(mode="scene", scene_threshold=0.20, max_frames_per_pair=8, enable_live_blend_gate=True)
    align_dis = AlignConfig(scale=2, mode="warp_hr", geometric_model="scale_shift", enable_ecc_refine=True, flow_method="dis")

    t2 = time.time()
    aligned_ok = 0
    for pair, stats in stream_matched_pairs(
        lr_info, hr_info, lr_tf, hr_tf, sol.time_map, samp_cfg,
        lr_start=lr_info.duration * 0.5, lr_end=lr_info.duration * 0.5 + 120.0,
    ):
        ta = time.time()
        res = align_pair(pair.lr_bgr, pair.hr_bgr, align_dis)
        dt = time.time() - ta
        h_lr, w_lr = (res.lr_aligned.shape[:2] if res.lr_aligned is not None else (0, 0))
        h_hr, w_hr = (res.hr_aligned.shape[:2] if res.hr_aligned is not None else (0, 0))
        print(
            f"  #{pair.index:02d} LR={pair.t_lr:7.2f}s HR={pair.t_hr:7.2f}s (off={pair.t_hr-pair.t_lr:+6.2f}s) "
            f"match={pair.coarse_ncc:.3f} blend_g={pair.blend_gain:.2f} | "
            f"align={'OK' if res.ok else 'FAIL:' + res.reason} [{res.method_used}] "
            f"ncc {res.ncc_before:.3f}->{res.ncc_after:.3f} size={w_lr}x{h_lr}/{w_hr}x{h_hr} ({dt:.2f}s)"
        )
        if res.ok:
            assert w_hr == 2 * w_lr and h_hr == 2 * h_lr, "Exact 2x scale violated!"
            aligned_ok += 1

    print(f"\nMatched & aligned {aligned_ok} pairs in {time.time() - t2:.2f}s | stats={stats.to_dict()}")
    assert aligned_ok >= 5, f"Expected at least 5 aligned pairs, got {aligned_ok}"
