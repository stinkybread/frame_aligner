"""Step 4 (v1.5.0): In-process OP/ED audio+visual repeat detection & cross-episode export dedupe."""

from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np
from conftest import picture

from framealigner.config import ColorConfig, CurationConfig, PipelineConfig, VideoPairSpec
from framealigner.curation import ExportSource, export_dataset
from framealigner.repeats import (
    RepeatConfig,
    detect_repeated_sections,
    skip_ranges_for_pair,
    toggle_repeat_band,
)
from framealigner.utils import imwrite_image, write_json
from framealigner.workspace import ProjectWorkspace


def _synth_melody(dur_sec: float, sr: int, seed: int) -> np.ndarray:
    """Rich multi-tone melody with distinct spectral envelope per second (strong log-mel fingerprint)."""
    rng = np.random.default_rng(seed)
    n = int(round(dur_sec * sr))
    t = np.arange(n, dtype=np.float32) / sr
    out = np.zeros(n, dtype=np.float32)
    step = sr // 2  # change chord every 0.5s
    for i in range(0, n, step):
        seg_t = t[i:i + step]
        f1 = float(rng.choice([220, 261.6, 293.7, 329.6, 392.0, 440.0, 523.3, 659.3]))
        f2 = f1 * float(rng.choice([1.25, 1.5, 2.0, 2.5]))
        f3 = f1 * float(rng.choice([3.0, 3.5, 4.0]))
        out[i:i + step] = 0.25 * np.sin(2 * np.pi * f1 * seg_t) + 0.2 * np.sin(2 * np.pi * f2 * seg_t) + 0.15 * np.sin(2 * np.pi * f3 * seg_t)
    return np.clip(out * 28000.0, -32000, 32000).astype(np.int16)


def _write_av_episode(path: Path, video_secs: list[tuple[float, int]], audio_pcm: np.ndarray, fps: int = 8, sr: int = 16000):
    """Write a small MKV containing both H.264 video and AAC audio in-process via PyAV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), "w") as out:
        vs = out.add_stream("libx264", rate=Fraction(fps, 1))
        vs.width, vs.height, vs.pix_fmt = 160, 120, "yuv420p"
        vs.options = {"crf": "20", "preset": "ultrafast", "g": str(fps)}

        as_ = out.add_stream("aac", rate=sr)
        as_.layout = "mono"

        for dur, seed in video_secs:
            img = picture(160, 120, seed=seed)
            for _ in range(int(round(dur * fps))):
                for pk in vs.encode(av.VideoFrame.from_ndarray(img, format="bgr24")):
                    out.mux(pk)
        for pk in vs.encode():
            out.mux(pk)

        # Encode audio in 1024-sample chunks
        chunk = 1024
        pts = 0
        for i in range(0, len(audio_pcm), chunk):
            seg = audio_pcm[i:i + chunk]
            if len(seg) < chunk:
                seg = np.pad(seg, (0, chunk - len(seg)))
            af = av.AudioFrame.from_ndarray(seg.reshape(1, -1), format="s16", layout="mono")
            af.sample_rate = sr
            af.pts = pts
            pts += len(seg)
            for pk in as_.encode(af):
                out.mux(pk)
        for pk in as_.encode():
            out.mux(pk)


def test_detect_repeated_op_with_visual_version_split(tmp_path):
    sr = 16000
    op_audio = _synth_melody(8.0, sr, seed=777)

    # ep01 & ep02 share BOTH the OP song AND the OP visuals (seeds 10, 11)
    # ep03 shares the OP song but has DIFFERENT visuals (seeds 90, 91) -> must NOT be skipped!
    eps = [
        ("ep01", [(4.0, 10), (4.0, 11), (10.0, 20)], np.concatenate([op_audio, _synth_melody(10.0, sr, seed=101)])),
        ("ep02", [(4.0, 10), (4.0, 11), (10.0, 30)], np.concatenate([op_audio, _synth_melody(10.0, sr, seed=202)])),
        ("ep03", [(4.0, 90), (4.0, 91), (10.0, 40)], np.concatenate([op_audio, _synth_melody(10.0, sr, seed=303)])),
    ]
    ws = ProjectWorkspace(tmp_path / "proj")
    pairs = []
    for name, v_secs, pcm in eps:
        p = tmp_path / "LR" / f"{name}.mkv"
        _write_av_episode(p, v_secs, pcm, fps=8, sr=sr)
        pairs.append(VideoPairSpec(id=name, name=name, lr_path=str(p), hr_path=str(p)))
    cfg = PipelineConfig(project_name="Anime", pairs=pairs)
    ws.save_config(cfg)

    rcfg = RepeatConfig(probe_len=3.0, probe_step=1.0, min_segment=5.0, match_thresh=0.68, edge_thresh=0.45, max_extend=6.0, visual_points=6)
    report = detect_repeated_sections(ws, pairs, cfg=rcfg)

    assert len(report["groups"]) >= 1
    g = report["groups"][0]
    assert g["role"] == "OP"
    # ep01 kept, ep02 skipped, ep03 kept (not in skip ranges because its visuals differed!)
    assert skip_ranges_for_pair(ws, "ep01") == []
    ep02_skips = skip_ranges_for_pair(ws, "ep02")
    assert len(ep02_skips) == 1 and ep02_skips[0][1] - ep02_skips[0][0] >= 5.0
    assert skip_ranges_for_pair(ws, "ep03") == []

    # User can toggle ep02's band back on (skip=False)
    band_id = report["bands_by_pair"]["ep02"][0]["id"]
    toggle_repeat_band(ws, band_id, skip=False)
    assert skip_ranges_for_pair(ws, "ep02") == []


def test_cross_episode_export_dedupe_keeps_sharpest(tmp_path):
    ws = ProjectWorkspace(tmp_path / "proj")
    shared_hr = picture(256, 256, seed=555)
    # ep1 has a sharper HR copy; ep2 has a slightly blurred HR copy of the exact same scene
    blur_hr = cv2.GaussianBlur(shared_hr, (5, 5), 1.5)
    shared_lr = cv2.resize(shared_hr, (128, 128), interpolation=cv2.INTER_AREA)

    for ep, hr_copy, unique_seed in (("ep1", shared_hr, 10), ("ep2", blur_hr, 20)):
        d = ws.aligned_dir(ep)
        # 1 shared scene + 3 unique scenes per episode
        recs = []
        imwrite_image(d / "HR" / f"{ep}_00001.png", hr_copy)
        imwrite_image(d / "LR" / f"{ep}_00001.png", shared_lr)
        recs.append({"filename": f"{ep}_00001.png", "pair_name": ep, "status": "kept"})
        for k in range(2, 5):
            u_hr = picture(256, 256, seed=unique_seed * 100 + k)
            u_lr = cv2.resize(u_hr, (128, 128), interpolation=cv2.INTER_AREA)
            imwrite_image(d / "HR" / f"{ep}_{k:05d}.png", u_hr)
            imwrite_image(d / "LR" / f"{ep}_{k:05d}.png", u_lr)
            recs.append({"filename": f"{ep}_{k:05d}.png", "pair_name": ep, "status": "kept"})
        write_json(ws.records_file(ep), recs)

    sources = [ExportSource(ep, ws.aligned_dir(ep), ws.kept_records(ep)) for ep in ("ep1", "ep2")]
    ccfg = CurationConfig(
        enable_quality_ranking=True,
        keep_fraction=1.0,
        dedupe_across_videos=True,
        enable_tiling=False,
        create_validation_set=False,
    )
    res = export_dataset(sources, tmp_path / "EXPORT", ccfg, ColorConfig(enable_variants=False))
    assert res.total_source_pairs == 8
    assert res.cross_video_dupes_removed == 1
    assert res.kept_after_ranking == 7
    # Verify the sharper copy (ep1_00001.png) survived and ep2_00001.png was dropped
    exported_names = {p.name for p in (tmp_path / "EXPORT" / "HR").glob("*.png")}
    assert "ep1_00001.png" in exported_names
    assert "ep2_00001.png" not in exported_names
