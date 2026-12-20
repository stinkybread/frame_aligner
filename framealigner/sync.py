"""
3-Layer Piecewise Temporal Synchronization & Pooled Spatial Mutual-FOV Solver.

Solves cross-source alignment without assuming shared clocks or frame numbers:
  - Layer 1A: Fast Anchor Sweep (probes LR evenly, expanding local HR search)
  - Layer 1B: Automatic Blind Global Acquisition (multi-frame LR bursts matched
              against a cached coarse HR timeline across offsets & PAL/NTSC rates)
  - Layer 1C: O(log N) Discontinuity Bisection (pinpoints LD side breaks,
              commercial insertions, and edited scenes -> piecewise-linear TimeMap)
  - Layer 1.5: Pooled ORB/SIFT + 2D RANSAC Spatial Registration -> Mutual-FOV crops
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import av
import cv2
import numpy as np

from .config import PreprocessConfig, SyncConfig
from .utils import JobCancelled, Rect, even_clamp
from .video import (
    FrameTransform,
    VideoInfo,
    build_transform,
    extract_luma_plane,
    probe_borders,
)


# ============================================================================
# DATA MODELS
# ============================================================================

@dataclass
class SyncAnchor:
    t_lr: float
    t_hr: float
    score: float
    method: str = "fast"
    # LR thumbnail, kept while solving so the anchor can be tested at another time; never saved
    luma: Optional[np.ndarray] = field(default=None, repr=False, compare=False)

    @property
    def offset(self) -> float:
        return self.t_hr - self.t_lr

    def to_dict(self) -> dict:
        return {
            "t_lr": round(self.t_lr, 3),
            "t_hr": round(self.t_hr, 3),
            "offset": round(self.offset, 3),
            "score": round(self.score, 4),
            "method": self.method,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SyncAnchor":
        return cls(float(d["t_lr"]), float(d["t_hr"]), float(d["score"]), str(d.get("method", "fast")))


@dataclass
class SyncSegment:
    """Linear segment mapping t_hr = a * t_lr + b over [lr_start, lr_end]."""
    lr_start: float
    lr_end: float
    a: float = 1.0
    b: float = 0.0
    n_anchors: int = 0
    mean_score: float = 0.0

    def lr_to_hr(self, t_lr: float) -> float:
        return self.a * t_lr + self.b

    def to_dict(self) -> dict:
        return {
            "lr_start": round(self.lr_start, 3),
            "lr_end": round(self.lr_end, 3),
            "a": round(self.a, 6),
            "b": round(self.b, 3),
            "n_anchors": self.n_anchors,
            "mean_score": round(self.mean_score, 4),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SyncSegment":
        return cls(
            float(d["lr_start"]),
            float(d["lr_end"]),
            float(d["a"]),
            float(d["b"]),
            int(d.get("n_anchors", 0)),
            float(d.get("mean_score", 0.0)),
        )


@dataclass
class TimeMap:
    """Piecewise-linear mapping from LR timeline to HR timeline."""
    segments: List[SyncSegment] = field(default_factory=list)
    anchors: List[SyncAnchor] = field(default_factory=list)
    mode_used: str = "fast"
    confidence: float = 0.0

    def lr_to_hr(self, t_lr: float) -> float:
        if not self.segments:
            return t_lr
        # Find enclosing segment
        for seg in self.segments:
            if seg.lr_start <= t_lr <= seg.lr_end:
                return seg.lr_to_hr(t_lr)
        # Before first / after last / in a tiny gap between segments: pick nearest segment boundary
        best_seg = min(
            self.segments,
            key=lambda s: min(abs(t_lr - s.lr_start), abs(t_lr - s.lr_end)),
        )
        return best_seg.lr_to_hr(t_lr)

    def segment_at(self, t_lr: float) -> Optional[SyncSegment]:
        if not self.segments:
            return None
        for seg in self.segments:
            if seg.lr_start <= t_lr <= seg.lr_end:
                return seg
        return min(self.segments, key=lambda s: min(abs(t_lr - s.lr_start), abs(t_lr - s.lr_end)))

    def to_dict(self) -> dict:
        return {
            "mode_used": self.mode_used,
            "confidence": round(self.confidence, 4),
            "segments": [s.to_dict() for s in self.segments],
            "anchors": [a.to_dict() for a in self.anchors],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TimeMap":
        return cls(
            segments=[SyncSegment.from_dict(s) for s in d.get("segments", [])],
            anchors=[SyncAnchor.from_dict(a) for a in d.get("anchors", [])],
            mode_used=str(d.get("mode_used", "fast")),
            confidence=float(d.get("confidence", 0.0)),
        )


@dataclass
class SyncSolution:
    ok: bool = False
    time_map: TimeMap = field(default_factory=TimeMap)
    lr_border_crop: Optional[Rect] = None
    hr_border_crop: Optional[Rect] = None
    lr_fov_crop: Optional[Rect] = None
    hr_fov_crop: Optional[Rect] = None
    spatial_scale_x: float = 0.0
    spatial_scale_y: float = 0.0
    spatial_overlap: float = 0.0
    spatial_inliers: int = 0
    spatial_method: str = ""
    messages: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "time_map": self.time_map.to_dict(),
            "lr_border_crop": self.lr_border_crop.to_dict() if self.lr_border_crop else None,
            "hr_border_crop": self.hr_border_crop.to_dict() if self.hr_border_crop else None,
            "lr_fov_crop": self.lr_fov_crop.to_dict() if self.lr_fov_crop else None,
            "hr_fov_crop": self.hr_fov_crop.to_dict() if self.hr_fov_crop else None,
            "spatial_scale_x": round(self.spatial_scale_x, 5),
            "spatial_scale_y": round(self.spatial_scale_y, 5),
            "spatial_overlap": round(self.spatial_overlap, 4),
            "spatial_inliers": self.spatial_inliers,
            "spatial_method": self.spatial_method,
            "messages": self.messages,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SyncSolution":
        return cls(
            ok=bool(d.get("ok", False)),
            time_map=TimeMap.from_dict(d.get("time_map", {})),
            lr_border_crop=Rect.from_dict(d.get("lr_border_crop")),
            hr_border_crop=Rect.from_dict(d.get("hr_border_crop")),
            lr_fov_crop=Rect.from_dict(d.get("lr_fov_crop")),
            hr_fov_crop=Rect.from_dict(d.get("hr_fov_crop")),
            spatial_scale_x=float(d.get("spatial_scale_x", 0.0)),
            spatial_scale_y=float(d.get("spatial_scale_y", 0.0)),
            spatial_overlap=float(d.get("spatial_overlap", 0.0)),
            spatial_inliers=int(d.get("spatial_inliers", 0)),
            spatial_method=str(d.get("spatial_method", "")),
            messages=list(d.get("messages", [])),
        )


# ============================================================================
# FAST SHIFT-TOLERANT VISUAL SCORING PRIMITIVES
# ============================================================================

_SYNC_WH = (96, 54)


def _prep_sync_luma(y: np.ndarray, wh: Tuple[int, int] = _SYNC_WH) -> np.ndarray:
    small = cv2.resize(y, wh, interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(small, (0, 0), 1.0)


def _ncc_shift(a: np.ndarray, b: np.ndarray, pad_y: int = 3, pad_x: int = 6) -> float:
    """Shift-tolerant normalized cross-correlation (immune to color grade & minor framing)."""
    if float(a.std()) < 6.0 or float(b.std()) < 6.0:
        return 0.0
    ap = cv2.copyMakeBorder(a, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_REPLICATE)
    val = float(cv2.matchTemplate(ap, b, cv2.TM_CCOEFF_NORMED).max())
    return val if np.isfinite(val) else 0.0


def _compact_descriptor(y: np.ndarray, crop_frac: float = 0.78) -> np.ndarray:
    """
    Crop-tolerant, grade-invariant unit-norm descriptor (32x18 = 576 floats)
    for fast blind matrix-multiply burst search.
    """
    h, w = y.shape
    mh, mw = int(h * (1.0 - crop_frac) * 0.5), int(w * (1.0 - crop_frac) * 0.5)
    sub = y[mh:h - mh, mw:w - mw] if (h - 2 * mh > 16 and w - 2 * mw > 16) else y
    small = cv2.resize(sub, (32, 18), interpolation=cv2.INTER_AREA).astype(np.float32)
    small = cv2.GaussianBlur(small, (3, 3), 0.8)
    std = float(small.std())
    if std < 7.0:
        return np.zeros(32 * 18, dtype=np.float32)
    vec = ((small - float(small.mean())) / (std + 1e-6)).ravel()
    norm = float(np.linalg.norm(vec))
    return (vec / norm) if norm > 1e-6 else np.zeros(32 * 18, dtype=np.float32)


# ============================================================================
# LOW-LEVEL PYAV SEEK / PROBE HELPERS
# ============================================================================

def _grab_nonflat_luma(
    container: av.container.InputContainer,
    stream: av.video.stream.VideoStream,
    target_sec: float,
    transform: FrameTransform,
    max_scan_sec: float = 4.0,
) -> Tuple[Optional[float], Optional[np.ndarray]]:
    """Seek near target_sec and grab the first textured (std >= 8) luma frame."""
    tb = float(stream.time_base)
    container.seek(int(max(0.0, target_sec) / tb), stream=stream, backward=True, any_frame=False)
    best_t, best_y = None, None
    best_std = 0.0
    for f in container.decode(stream):
        if f.pts is None:
            continue
        ft = float(f.pts * tb)
        if ft < target_sec - 0.5:
            continue
        y = transform.apply(extract_luma_plane(f))
        s = _prep_sync_luma(y)
        std = float(s.std())
        if std >= 10.0:
            return ft, s
        if std > best_std:
            best_std, best_t, best_y = std, ft, s
        if ft > target_sec + max_scan_sec:
            break
    return (best_t, best_y) if best_std >= 6.0 else (None, None)


def _search_hr_window(
    hr_container: av.container.InputContainer,
    hr_stream: av.video.stream.VideoStream,
    lr_luma: np.ndarray,
    center_hr: float,
    half_win: float,
    hr_transform: FrameTransform,
    hr_min_t: float,
    hr_max_t: float,
    step_sec: float = 0.25,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Tuple[float, float]:
    """
    Search HR within [center_hr - half_win, center_hr + half_win] at `step_sec`
    granularity, then refine around peak at full frame rate.
    Returns (best_hr_ts, best_score).
    """
    tb = float(hr_stream.time_base)
    t_lo = max(hr_min_t, center_hr - half_win)
    t_hi = min(hr_max_t, center_hr + half_win)
    if t_hi <= t_lo:
        return center_hr, 0.0

    hr_container.seek(int(t_lo / tb), stream=hr_stream, backward=True, any_frame=False)
    best_score, best_t = -1.0, center_hr
    next_t = t_lo
    for f in hr_container.decode(hr_stream):
        if f.pts is None:
            continue
        ft = float(f.pts * tb)
        if ft > t_hi:
            break
        if ft < next_t:
            continue
        if cancel_check and cancel_check():
            return center_hr, 0.0
        next_t = ft + step_sec
        hg = _prep_sync_luma(hr_transform.apply(extract_luma_plane(f)))
        sc = _ncc_shift(lr_luma, hg)
        if sc > best_score:
            best_score, best_t = sc, ft
            if best_score >= 0.96:
                # Very strong hit; still scan 0.6s past peak to avoid hitting a hold edge
                t_hi = min(t_hi, ft + 0.6)

    # Fine pass +-0.35s around peak at full frame rate
    if best_score >= 0.55 and step_sec > 0.08:
        f_lo = max(hr_min_t, best_t - 0.35)
        f_hi = min(hr_max_t, best_t + 0.35)
        hr_container.seek(int(f_lo / tb), stream=hr_stream, backward=True, any_frame=False)
        for f in hr_container.decode(hr_stream):
            if f.pts is None:
                continue
            ft = float(f.pts * tb)
            if ft > f_hi:
                break
            if ft < f_lo:
                continue
            hg = _prep_sync_luma(hr_transform.apply(extract_luma_plane(f)))
            sc = _ncc_shift(lr_luma, hg)
            if sc > best_score:
                best_score, best_t = sc, ft

    return best_t, max(0.0, best_score)


# Two HR moments whose scores differ by less than this are treated as the same drawing shown twice
REPEAT_MARGIN = 0.06


def _no_tick() -> None:
    pass


class _HrProber:
    """
    Finds where an LR thumbnail sits in HR, preferring the time its neighbours predict.

    Animation holds and loops drawings, so the best-scoring moment in a wide search is often a
    repeat a fraction of a second or more away. A repeat only wins when it is clearly better
    than the moment that agrees with the surrounding anchors.
    """

    def __init__(self, container, stream, transform: FrameTransform, t_min: float, t_max: float, min_ncc: float):
        self._c, self._s, self._tf = container, stream, transform
        self._t_min, self._t_max, self.min_ncc = t_min, t_max, min_ncc

    def wide(self, luma: np.ndarray, center: float, half: float, step: float = 0.25) -> Tuple[float, float]:
        return _search_hr_window(self._c, self._s, luma, center, half, self._tf, self._t_min, self._t_max, step)

    def near(self, luma: np.ndarray, t: float) -> Tuple[float, float]:
        """Best frame within a few frames of `t`."""
        if not (self._t_min - 0.2 <= t <= self._t_max + 0.2):
            return t, 0.0
        return self.wide(luma, t, 0.2, step=0.0)


def _settle_repeats(anchors: List[SyncAnchor], prober: _HrProber, rate: float, tick: Callable[[], None]) -> None:
    """Move anchors that landed on a repeated drawing to the time their neighbours point to."""
    for _ in range(2):
        moved = False
        for i, a in enumerate(anchors):
            if a.luma is None:
                continue
            preds = [n.t_hr + rate * (a.t_lr - n.t_lr) for n in anchors[max(0, i - 2):i + 3] if n is not a]
            agree = sum(abs(a.t_hr - p) <= 0.2 for p in preds)
            if not preds or 2 * agree >= len(preds):
                continue
            preds = [p for p in preds if abs(a.t_hr - p) > 0.2]
            tick()
            best = max((prober.near(a.luma, p) for p in preds), key=lambda r: r[1])
            if best[1] >= max(prober.min_ncc, a.score - REPEAT_MARGIN):
                a.t_hr, a.score = best
                moved = True
        if not moved:
            return


def _base_rate(anchors: List[SyncAnchor]) -> float:
    """HR seconds per LR second, ignoring edits. Exactly 1 unless the sources clearly run apart."""
    if len(anchors) < 2:
        return 1.0
    dts = np.diff([a.t_lr for a in anchors])
    dhs = np.diff([a.t_hr for a in anchors])
    valid = dts > 5.0
    if not valid.any():
        return 1.0
    rate = float(np.clip(np.median(dhs[valid] / dts[valid]), 0.94, 1.06))
    return 1.0 if abs(rate - 1.0) < 0.002 else rate


def find_lr_frame_in_hr(
    hr_info: VideoInfo,
    hr_transform: FrameTransform,
    lr_luma: np.ndarray,
    t_guess: float,
    reach: float,
    t_min: float,
    t_max: float,
    min_ncc: float,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Optional[float]:
    """Search far from the expected time for one LR frame. Slow; for when the matcher is lost."""
    with av.open(hr_info.path) as c:
        s = c.streams.video[0]
        s.codec_context.thread_type = "AUTO"
        t, score = _search_hr_window(
            c, s, _prep_sync_luma(lr_luma), t_guess, reach, hr_transform, t_min, t_max, step_sec=0.25, cancel_check=cancel_check,
        )
    return t if score >= min_ncc else None


# ============================================================================
# LAYER 1B: BLIND GLOBAL MULTI-BURST ACQUISITION (ZERO CLOCK ASSUMPTION)
# ============================================================================

def _cache_key(path: str, hr_start: float, hr_end: float, step_sec: float, pre_crop: Optional[Rect]) -> str:
    p = Path(path)
    st = p.stat()
    raw = f"{p.resolve()}|{st.st_size}|{st.st_mtime_ns}|{hr_start:.2f}|{hr_end:.2f}|{step_sec:.2f}|{pre_crop}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _build_or_load_hr_index(
    hr_info: VideoInfo,
    hr_transform: FrameTransform,
    hr_start: float,
    hr_end: float,
    step_sec: float,
    cache_dir: Optional[Path],
    progress_cb: Optional[Callable[[str, float], None]] = None,
    tick: Callable[[], None] = _no_tick,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Build (or load cached) compact visual timeline of HR sampled every `step_sec`.
    Uses sparse keyframe seeking + short burst read when step_sec <= 2.5s so each
    disk seek yields multiple frames cheaply.
    """
    cache_file = None
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / f"hr_index_{_cache_key(hr_info.path, hr_start, hr_end, step_sec, hr_transform.pre_crop)}.npz"
        if cache_file.exists():
            try:
                data = np.load(cache_file)
                return data["times"], data["descs"]
            except Exception:
                pass

    times: List[float] = []
    descs: List[np.ndarray] = []

    with av.open(hr_info.path) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_type = "AUTO"
        tb = float(stream.time_base)

        # Read 16 s at a time: one disk seek covers several samples
        chunk_sec = 16.0
        cur = hr_start
        total_span = max(1.0, hr_end - hr_start)
        while cur < hr_end:
            tick()
            c_end = min(hr_end, cur + chunk_sec)
            container.seek(int(cur / tb), stream=stream, backward=True, any_frame=False)
            next_t = cur
            for f in container.decode(stream):
                if f.pts is None:
                    continue
                ft = float(f.pts * tb)
                if ft > c_end:
                    break
                if ft >= next_t:
                    y = hr_transform.apply(extract_luma_plane(f))
                    times.append(ft)
                    descs.append(_compact_descriptor(y))
                    next_t = ft + step_sec
            cur = c_end
            if progress_cb:
                progress_cb("Indexing HR timeline for blind sync", min(1.0, (cur - hr_start) / total_span))

    t_arr = np.array(times, dtype=np.float64)
    d_arr = np.stack(descs, axis=0) if descs else np.zeros((0, 32 * 18), dtype=np.float32)

    if cache_file is not None and len(t_arr) > 0:
        try:
            np.savez_compressed(cache_file, times=t_arr, descs=d_arr)
        except Exception:
            pass
    return t_arr, d_arr


def _blind_global_acquire(
    lr_info: VideoInfo,
    hr_info: VideoInfo,
    lr_transform: FrameTransform,
    hr_transform: FrameTransform,
    lr_start: float,
    lr_end: float,
    hr_start: float,
    hr_end: float,
    cfg: SyncConfig,
    cache_dir: Optional[Path],
    progress_cb: Optional[Callable[[str, float], None]] = None,
    tick: Callable[[], None] = _no_tick,
) -> List[SyncAnchor]:
    """
    Zero-clock-assumption matcher:
    Extracts short multi-frame bursts (e.g., 6 frames @ 1s) at N places across LR,
    matches each burst against the HR descriptor timeline across all offsets and
    rates (0.94..1.06 covering PAL 4% speedup), then refines each hit to exact frame.
    """
    hr_t, hr_d = _build_or_load_hr_index(
        hr_info, hr_transform, hr_start, hr_end,
        cfg.blind_hr_index_step_sec, cache_dir, progress_cb=progress_cb, tick=tick,
    )
    if len(hr_t) < cfg.blind_burst_frames:
        return []

    # Sample M bursts across LR
    span = max(1.0, lr_end - lr_start)
    margin = min(15.0, span * 0.05)
    burst_starts = np.linspace(
        lr_start + margin,
        max(lr_start + margin, lr_end - margin - cfg.blind_burst_frames * cfg.blind_burst_step_sec),
        cfg.blind_burst_count,
    )

    anchors: List[SyncAnchor] = []
    step_hr = cfg.blind_hr_index_step_sec
    rates = np.linspace(cfg.blind_rate_min, cfg.blind_rate_max, 13)

    with av.open(lr_info.path) as c_lr, av.open(hr_info.path) as c_hr:
        s_lr = c_lr.streams.video[0]; s_lr.codec_context.thread_type = "AUTO"; tb_lr = float(s_lr.time_base)
        s_hr = c_hr.streams.video[0]; s_hr.codec_context.thread_type = "AUTO"

        for b_idx, bt0 in enumerate(burst_starts):
            tick()
            # Decode burst from LR
            c_lr.seek(int(bt0 / tb_lr), stream=s_lr, backward=True, any_frame=False)
            b_times, b_descs, b_lumas = [], [], []
            next_t = bt0
            for f in c_lr.decode(s_lr):
                if f.pts is None:
                    continue
                ft = float(f.pts * tb_lr)
                if ft >= next_t:
                    y = lr_transform.apply(extract_luma_plane(f))
                    d = _compact_descriptor(y)
                    if np.linalg.norm(d) > 0.1:
                        b_times.append(ft)
                        b_descs.append(d)
                        b_lumas.append(_prep_sync_luma(y))
                    next_t = ft + cfg.blind_burst_step_sec
                if len(b_times) >= cfg.blind_burst_frames or ft > bt0 + cfg.blind_burst_frames * cfg.blind_burst_step_sec + 4.0:
                    break

            if len(b_descs) < 3:
                continue

            B = np.stack(b_descs, axis=0)  # (K, 576)
            S = B @ hr_d.T                 # (K, N_hr)
            rel_dt = np.array(b_times) - b_times[0]

            # Score every HR start index j across candidate rates
            best_seq_score = -1.0
            best_hr_est = 0.0
            n_hr = len(hr_t)
            for rate in rates:
                # Expected index offsets in hr_t for each burst frame
                idx_offs = np.round((rel_dt * rate) / step_hr).astype(np.int32)
                max_off = int(idx_offs.max())
                if max_off >= n_hr:
                    continue
                valid_len = n_hr - max_off
                seq_scores = np.zeros(valid_len, dtype=np.float32)
                for k, off in enumerate(idx_offs):
                    # Allow +-1 index jitter by taking max over [off-1, off, off+1]
                    s_k = S[k, off:off + valid_len]
                    if off > 0:
                        s_k = np.maximum(s_k, S[k, off - 1:off - 1 + valid_len])
                    if off + valid_len < n_hr:
                        s_k = np.maximum(s_k, S[k, off + 1:off + 1 + valid_len])
                    seq_scores += s_k
                seq_scores /= len(idx_offs)
                j_best = int(seq_scores.argmax())
                if float(seq_scores[j_best]) > best_seq_score:
                    best_seq_score = float(seq_scores[j_best])
                    best_hr_est = float(hr_t[j_best])

            if best_seq_score >= 0.58:
                # Refine exact timestamp using shift-tolerant NCC in +-4s window around best_hr_est
                mid = len(b_times) // 2
                hr_pred = best_hr_est + (b_times[mid] - b_times[0])
                ht, ncc = _search_hr_window(
                    c_hr, s_hr, b_lumas[mid], hr_pred, half_win=4.5,
                    hr_transform=hr_transform, hr_min_t=hr_start, hr_max_t=hr_end,
                    step_sec=0.20,
                )
                if ncc >= cfg.min_anchor_ncc:
                    anchors.append(SyncAnchor(b_times[mid], ht, ncc, method="blind", luma=b_lumas[mid]))

            if progress_cb:
                progress_cb("Matching blind LR bursts", (b_idx + 1) / len(burst_starts))

    return anchors


# ============================================================================
# LAYER 1C: DISCONTINUITY BISECTION & PIECEWISE-LINEAR SEGMENTATION
# ============================================================================

def _bisect_discontinuities(
    anchors: List[SyncAnchor],
    lr_container: av.container.InputContainer,
    lr_stream: av.video.stream.VideoStream,
    lr_transform: FrameTransform,
    prober: _HrProber,
    rate: float,
    cfg: SyncConfig,
    tick: Callable[[], None] = _no_tick,
) -> List[SyncAnchor]:
    """
    Whenever two adjacent anchors disagree on offset by > bisect_jump_threshold_sec,
    recursively bisect between them to pinpoint the exact side-break / edit jump.
    """
    anchors = sorted(anchors, key=lambda a: a.t_lr)
    extra: List[SyncAnchor] = []

    def _probe(a1: SyncAnchor, a2: SyncAnchor) -> Optional[SyncAnchor]:
        """Anchor somewhere inside the gap. Tries several spots: one blank or busy frame proves nothing."""
        span = a2.t_lr - a1.t_lr
        unsure = None
        for frac in (0.5, 0.4, 0.6, 0.3, 0.7):
            tick()
            lt, lg = _grab_nonflat_luma(lr_container, lr_stream, a1.t_lr + frac * span, lr_transform)
            if lt is None or lg is None or lt <= a1.t_lr + 1.0 or lt >= a2.t_lr - 1.0:
                continue
            # Predictions from BOTH sides (left segment continuation and right segment continuation)
            left = prober.near(lg, a1.t_hr + rate * (lt - a1.t_lr))
            right = prober.near(lg, a2.t_hr - rate * (a2.t_lr - lt))
            best = max(left, right, key=lambda r: r[1])
            if best[1] < 0.95:
                tick()
                # Perhaps a third offset lives in between
                for side in (left, right):
                    w = prober.wide(lg, side[0], 4.0)
                    if w[1] > best[1] + REPEAT_MARGIN:
                        best = w
            if best[1] < prober.min_ncc:
                continue
            found = SyncAnchor(lt, best[0], best[1], method="bisect", luma=lg)
            if best in (left, right) and abs(left[1] - right[1]) < REPEAT_MARGIN:
                # Fits both sides equally (held drawing): keep looking for a frame that can tell
                if unsure is None or found.score > unsure.score:
                    unsure = found
                continue
            return found
        return unsure

    def _bisect(a1: SyncAnchor, a2: SyncAnchor, depth: int) -> None:
        if depth <= 0 or (a2.t_lr - a1.t_lr) < 8.0:
            return
        if abs(a2.t_hr - a1.t_hr - rate * (a2.t_lr - a1.t_lr)) <= cfg.bisect_jump_threshold_sec:
            return
        mid = _probe(a1, a2)
        if mid is None:
            return
        extra.append(mid)
        _bisect(a1, mid, depth - 1)
        _bisect(mid, a2, depth - 1)

    for a1, a2 in zip(anchors, anchors[1:]):
        # Enough halvings to get within 8 s whatever the gap, e.g. 6 min between probes on a film
        need = math.ceil(math.log2(max(2.0, (a2.t_lr - a1.t_lr) / 8.0))) + 1
        _bisect(a1, a2, max(cfg.bisect_max_depth, need))

    return sorted(anchors + extra, key=lambda a: a.t_lr)


def _split_runs(anchors: List[SyncAnchor], rate: float, jump: float) -> List[List[SyncAnchor]]:
    """Group anchors into continuous stretches, dropping brief detours inside a stretch."""
    def _gap(a: SyncAnchor, b: SyncAnchor) -> float:
        return abs(b.t_hr - a.t_hr - rate * (b.t_lr - a.t_lr))

    runs: List[List[SyncAnchor]] = [[anchors[0]]]
    for a in anchors[1:]:
        if _gap(runs[-1][-1], a) <= jump:
            runs[-1].append(a)
        else:
            runs.append([a])

    i = 1
    while i < len(runs) - 1:
        before, after = runs[i - 1], runs[i + 1]
        if len(runs[i]) <= 2 and _gap(before[-1], after[0]) <= jump:
            runs[i - 1:i + 2] = [before + after]  # the two sides continue each other: strays, not an edit
            i = max(1, i - 1)
        else:
            i += 1
    return runs


def _fit_run(run: List[SyncAnchor], rate: float) -> Tuple[float, float]:
    """Line through one stretch. The rate is shared, unless this stretch clearly drifts from it."""
    xs = np.array([a.t_lr for a in run], dtype=np.float64)
    ys = np.array([a.t_hr for a in run], dtype=np.float64)
    b = float(np.median(ys - rate * xs))
    off = float(np.abs(ys - rate * xs - b).max())
    if len(run) >= 3 and xs[-1] - xs[0] >= 60.0 and off > 0.15:
        a2, b2 = np.polyfit(xs, ys, 1)
        if 0.93 <= a2 <= 1.07 and float(np.abs(ys - a2 * xs - b2).max()) < 0.6 * off:
            return float(a2), float(b2)
    return rate, b


def fit_piecewise_timemap(
    anchors: List[SyncAnchor],
    lr_start: float,
    lr_end: float,
    jump_threshold_sec: float = 0.75,
    mode_used: str = "fast",
) -> TimeMap:
    """
    Cluster verified anchors into piecewise-linear segments separated by discontinuities.

    `confidence` is how well anchors match, reduced when few were found or when they disagree
    with the finished map, so a map stitched from conflicting anchors cannot claim 97%.
    """
    if not anchors:
        return TimeMap(segments=[], anchors=[], mode_used=mode_used, confidence=0.0)

    anchors = sorted(anchors, key=lambda a: a.t_lr)
    rate = _base_rate(anchors)
    runs = _split_runs(anchors, rate, jump_threshold_sec)

    segments: List[SyncSegment] = []
    for idx, run in enumerate(runs):
        a_coef, b_coef = _fit_run(run, rate)
        segments.append(SyncSegment(
            lr_start=float(lr_start if idx == 0 else 0.5 * (runs[idx - 1][-1].t_lr + run[0].t_lr)),
            lr_end=float(lr_end if idx == len(runs) - 1 else 0.5 * (run[-1].t_lr + runs[idx + 1][0].t_lr)),
            a=a_coef,
            b=b_coef,
            n_anchors=len(run),
            mean_score=float(np.mean([a.score for a in run])),
        ))

    used = [a for run in runs for a in run]
    tmap = TimeMap(segments=segments, anchors=used, mode_used=mode_used)
    agree = float(np.mean([abs(tmap.lr_to_hr(a.t_lr) - a.t_hr) <= 0.25 for a in anchors]))
    tmap.confidence = float(np.mean([a.score for a in used])) * min(1.0, len(used) / 6.0) * agree
    return tmap


# ============================================================================
# LAYER 1.5: POOLED SPATIAL MUTUAL-FOV REGISTRATION (ORB + SIFT FALLBACK)
# ============================================================================

def _match_features_pair(lr_gray: np.ndarray, hr_gray: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Match keypoints between LR and HR grayscale frames (returns hr_pts, lr_pts)."""
    # Lightly blur HR to better match LR sharpness scale
    hr_b = cv2.GaussianBlur(hr_gray, (0, 0), 0.8)

    orb = cv2.ORB_create(nfeatures=4000, fastThreshold=7, edgeThreshold=15)
    k_hr, d_hr = orb.detectAndCompute(hr_b, None)
    k_lr, d_lr = orb.detectAndCompute(lr_gray, None)

    hr_pts, lr_pts = [], []
    if d_hr is not None and d_lr is not None and len(k_hr) >= 8 and len(k_lr) >= 8:
        bf = cv2.BFMatcher(cv2.NORM_HAMMING)
        for pair in bf.knnMatch(d_hr, d_lr, k=2):
            if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance:
                hr_pts.append(k_hr[pair[0].queryIdx].pt)
                lr_pts.append(k_lr[pair[0].trainIdx].pt)

    # SIFT fallback if ORB returned sparse matches (common on soft LaserDisc/VHS)
    if len(hr_pts) < 25:
        sift = cv2.SIFT_create(nfeatures=2000)
        k_hr, d_hr = sift.detectAndCompute(hr_b, None)
        k_lr, d_lr = sift.detectAndCompute(lr_gray, None)
        if d_hr is not None and d_lr is not None and len(k_hr) >= 8 and len(k_lr) >= 8:
            bf = cv2.BFMatcher(cv2.NORM_L2)
            for pair in bf.knnMatch(d_hr, d_lr, k=2):
                if len(pair) == 2 and pair[0].distance < 0.72 * pair[1].distance:
                    hr_pts.append(k_hr[pair[0].queryIdx].pt)
                    lr_pts.append(k_lr[pair[0].trainIdx].pt)

    if not hr_pts:
        return np.empty((0, 2)), np.empty((0, 2))
    return np.asarray(hr_pts, dtype=np.float64), np.asarray(lr_pts, dtype=np.float64)


def _compute_mutual_fov_crops(
    M: np.ndarray, lr_w: int, lr_h: int, hr_w: int, hr_h: int
) -> Tuple[Rect, Rect, float]:
    """
    Given 2x3 transform M mapping HR -> LR (axis-aligned scale + translation),
    compute the intersection of both FOVs expressed as even-clamped Rects in
    LR and HR coordinates.
    """
    corners_hr = np.array([[0, 0, 1], [hr_w, 0, 1], [hr_w, hr_h, 1], [0, hr_h, 1]], dtype=np.float64)
    proj = (M @ corners_hr.T).T
    hl_lr, ht_lr = float(proj[:, 0].min()), float(proj[:, 1].min())
    hr_lr, hb_lr = float(proj[:, 0].max()), float(proj[:, 1].max())

    # Intersection in LR space
    il = max(0.0, hl_lr)
    it = max(0.0, ht_lr)
    ir = min(float(lr_w), hr_lr)
    ib = min(float(lr_h), hb_lr)
    if ir <= il + 16 or ib <= it + 16:
        return Rect(0, 0, lr_w, lr_h), Rect(0, 0, hr_w, hr_h), 0.0

    # Map intersection back into HR space
    M3 = np.vstack([M, [0.0, 0.0, 1.0]])
    Minv = np.linalg.inv(M3)[:2, :]
    ic = np.array([[il, it, 1], [ir, it, 1], [ir, ib, 1], [il, ib, 1]], dtype=np.float64)
    ihr = (Minv @ ic.T).T
    hl, ht = float(ihr[:, 0].min()), float(ihr[:, 1].min())
    hr_, hb = float(ihr[:, 0].max()), float(ihr[:, 1].max())

    lr_crop = even_clamp(il, it, ir, ib, lr_w, lr_h)
    hr_crop = even_clamp(hl, ht, hr_, hb, hr_w, hr_h)

    inter_area = (ir - il) * (ib - it)
    smaller_fov = min(hr_lr - hl_lr, float(lr_w)) * min(hb_lr - ht_lr, float(lr_h))
    overlap = float(min(1.0, inter_area / max(1.0, smaller_fov)))
    return lr_crop, hr_crop, overlap


def solve_mutual_fov(
    lr_info: VideoInfo,
    hr_info: VideoInfo,
    lr_transform: FrameTransform,
    hr_transform: FrameTransform,
    time_map: TimeMap,
    lr_start: float,
    lr_end: float,
    hr_start: float,
    hr_end: float,
    n_samples: int = 12,
    tick: Callable[[], None] = _no_tick,
) -> Tuple[Optional[Rect], Optional[Rect], float, float, float, int, str]:
    """
    Sample synced high-detail pairs using `time_map`, pool ORB+SIFT matches,
    fit one 2D RANSAC independent-XY scale+shift transform, and return:
        (lr_fov_crop, hr_fov_crop, sx, sy, overlap, n_inliers, method)
    """
    lr_w, lr_h = lr_transform.output_size(lr_info.width, lr_info.height)
    hr_w, hr_h = hr_transform.output_size(hr_info.width, hr_info.height)

    # Prefer anchors with highest NCC scores, supplemented by evenly spaced samples
    sample_ts = []
    if time_map.anchors:
        sorted_a = sorted(time_map.anchors, key=lambda a: -a.score)
        for a in sorted_a[:n_samples]:
            sample_ts.append((a.t_lr, a.t_hr))
    if len(sample_ts) < n_samples:
        span = max(1.0, lr_end - lr_start)
        for f in np.linspace(0.08, 0.92, n_samples):
            lt = lr_start + float(f) * span
            sample_ts.append((lt, time_map.lr_to_hr(lt)))

    all_hr_pts, all_lr_pts = [], []
    with av.open(lr_info.path) as c_lr, av.open(hr_info.path) as c_hr:
        s_lr = c_lr.streams.video[0]; s_lr.codec_context.thread_type = "AUTO"; tb_lr = float(s_lr.time_base)
        s_hr = c_hr.streams.video[0]; s_hr.codec_context.thread_type = "AUTO"; tb_hr = float(s_hr.time_base)

        used = 0
        for lt_req, ht_est in sample_ts:
            if used >= n_samples:
                break
            tick()
            if ht_est < hr_start or ht_est > hr_end:
                continue
            # Grab LR frame
            c_lr.seek(int(max(0.0, lt_req) / tb_lr), stream=s_lr, backward=True, any_frame=False)
            lr_y = None
            for f in c_lr.decode(s_lr):
                if f.pts is None:
                    continue
                ft = float(f.pts * tb_lr)
                if ft >= lt_req - 0.08:
                    lr_y = lr_transform.apply(extract_luma_plane(f))
                    break
            if lr_y is None or float(cv2.Laplacian(lr_y, cv2.CV_64F).var()) < 10.0:
                continue

            # Fine-pin exact HR frame in +-0.8s window around ht_est
            lg_small = _prep_sync_luma(lr_y)
            ht_exact, ncc = _search_hr_window(
                c_hr, s_hr, lg_small, ht_est, half_win=0.8,
                hr_transform=hr_transform, hr_min_t=hr_start, hr_max_t=hr_end,
                step_sec=0.05,
            )
            if ncc < 0.65:
                continue

            c_hr.seek(int(max(0.0, ht_exact - 0.05) / tb_hr), stream=s_hr, backward=True, any_frame=False)
            hr_y = None
            for f in c_hr.decode(s_hr):
                if f.pts is None:
                    continue
                ft = float(f.pts * tb_hr)
                if ft >= ht_exact - 0.03:
                    hr_y = hr_transform.apply(extract_luma_plane(f))
                    break
            if hr_y is None:
                continue

            # Downscale HR to max 1280px side for fast feature matching, then rescale points
            hr_scale = min(1.0, 1280.0 / max(hr_y.shape[0], hr_y.shape[1]))
            if hr_scale < 1.0:
                hr_work = cv2.resize(hr_y, (int(round(hr_y.shape[1] * hr_scale)), int(round(hr_y.shape[0] * hr_scale))),
                                     interpolation=cv2.INTER_AREA)
            else:
                hr_work = hr_y

            hpts, lpts = _match_features_pair(lr_y, hr_work)
            if len(hpts) >= 10:
                all_hr_pts.append(hpts / hr_scale)
                all_lr_pts.append(lpts)
                used += 1

    if not all_hr_pts:
        return None, None, 0.0, 0.0, 0.0, 0, "failed"

    hr_all = np.vstack(all_hr_pts)
    lr_all = np.vstack(all_lr_pts)
    if len(hr_all) < 12:
        return None, None, 0.0, 0.0, 0.0, 0, "insufficient"

    M, inliers = cv2.estimateAffine2D(
        hr_all, lr_all, method=cv2.RANSAC,
        ransacReprojThreshold=3.0, maxIters=5000, confidence=0.999,
    )
    if M is None or inliers is None or int(inliers.sum()) < 12:
        return None, None, 0.0, 0.0, 0.0, 0, "ransac_failed"

    n_in = int(inliers.sum())
    # Axis-aligned independent scale + translation (captures PAR / anamorphic cleanly)
    # The shift is re-measured for it: RANSAC's own shift belongs to the tilt that is dropped here.
    sx, sy = float(M[0, 0]), float(M[1, 1])
    hit = inliers.ravel() > 0
    tx = float(np.median(lr_all[hit, 0] - sx * hr_all[hit, 0]))
    ty = float(np.median(lr_all[hit, 1] - sy * hr_all[hit, 1]))
    M_diag = np.array([[sx, 0.0, tx], [0.0, sy, ty]], dtype=np.float64)

    lr_crop, hr_crop, overlap = _compute_mutual_fov_crops(M_diag, lr_w, lr_h, hr_w, hr_h)
    lr_ret = None if lr_crop.is_full(lr_w, lr_h, 0.012) else lr_crop
    hr_ret = None if hr_crop.is_full(hr_w, hr_h, 0.012) else hr_crop
    return lr_ret, hr_ret, sx, sy, overlap, n_in, "orb_sift_ransac"


# ============================================================================
# MAIN SYNC ORCHESTRATOR
# ============================================================================

def analyze_sync(
    lr_info: VideoInfo,
    hr_info: VideoInfo,
    prep_cfg: PreprocessConfig,
    sync_cfg: SyncConfig,
    lr_start: Optional[float] = None,
    lr_end: Optional[float] = None,
    hr_start: Optional[float] = None,
    hr_end: Optional[float] = None,
    offset_hint: Optional[float] = None,
    cache_dir: Optional[Path] = None,
    progress_cb: Optional[Callable[[str, float], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> SyncSolution:
    """
    Full pre-flight temporal + spatial sync analysis for a video pair.
    """
    def tick() -> None:
        if cancel_check and cancel_check():
            raise JobCancelled()

    sol = SyncSolution()
    ls = lr_start if lr_start is not None else 0.0
    le = lr_end if lr_end is not None else lr_info.duration
    hs = hr_start if hr_start is not None else 0.0
    he = hr_end if hr_end is not None else hr_info.duration

    # 1. Instant border probe (~1s total)
    if progress_cb:
        progress_cb("Probing black/white borders", 0.05)
    sol.lr_border_crop = probe_borders(lr_info, prep_cfg, ls, le)
    sol.hr_border_crop = probe_borders(hr_info, prep_cfg, hs, he)
    if sol.lr_border_crop:
        sol.messages.append(f"LR border crop: {sol.lr_border_crop.width}x{sol.lr_border_crop.height} @ ({sol.lr_border_crop.left},{sol.lr_border_crop.top})")
    if sol.hr_border_crop:
        sol.messages.append(f"HR border crop: {sol.hr_border_crop.width}x{sol.hr_border_crop.height} @ ({sol.hr_border_crop.left},{sol.hr_border_crop.top})")

    lr_tf = build_transform(lr_info, "lr", prep_cfg, pre_crop=sol.lr_border_crop)
    hr_tf = build_transform(hr_info, "hr", prep_cfg, pre_crop=sol.hr_border_crop)

    anchors: List[SyncAnchor] = []
    mode_used = "fast"

    # 2. Layer 1A: Fast Anchor Sweep (unless blind forced)
    if sync_cfg.mode != "blind":
        if progress_cb:
            progress_cb("Running fast anchor sweep", 0.15)
        span_lr = max(1.0, le - ls)
        span_hr = max(1.0, he - hs)
        margin = min(20.0, span_lr * 0.04)
        probe_ts = np.linspace(ls + margin, max(ls + margin, le - margin), sync_cfg.probe_count)

        # Rolling offset estimate helps follow drift & side breaks effortlessly
        rolling_off = offset_hint if offset_hint is not None else (hs - ls)
        have_rolling = offset_hint is not None

        with av.open(lr_info.path) as c_lr, av.open(hr_info.path) as c_hr:
            s_lr = c_lr.streams.video[0]; s_lr.codec_context.thread_type = "AUTO"
            s_hr = c_hr.streams.video[0]; s_hr.codec_context.thread_type = "AUTO"

            prober = _HrProber(c_hr, s_hr, hr_tf, hs, he, sync_cfg.min_anchor_ncc)

            for i, req_t in enumerate(probe_ts):
                tick()
                lt, lg = _grab_nonflat_luma(c_lr, s_lr, float(req_t), lr_tf)
                if lt is None or lg is None:
                    continue

                if have_rolling:
                    center = lt + rolling_off
                else:
                    # Proportional position inside bounded window
                    frac = (lt - ls) / span_lr
                    center = hs + frac * span_hr

                ht, sc = prober.wide(lg, center, sync_cfg.fast_search_window_sec)
                # Expand window once if fast window missed
                if sc < sync_cfg.min_anchor_ncc:
                    wider = prober.wide(lg, center, sync_cfg.expanded_search_window_sec, step=0.40)
                    ht, sc = max((ht, sc), wider, key=lambda r: r[1])

                if sc >= sync_cfg.min_anchor_ncc:
                    anchors.append(SyncAnchor(lt, ht, sc, method="fast", luma=lg))
                    rolling_off = ht - lt
                    have_rolling = True

                if progress_cb:
                    progress_cb("Probing timeline anchors", 0.15 + 0.35 * ((i + 1) / len(probe_ts)))

        sol.messages.append(f"Fast sweep found {len(anchors)}/{len(probe_ts)} anchors")

    # 3. Layer 1B: Automatic Blind Global Acquisition if fast sweep found too few anchors
    need_blind = (sync_cfg.mode == "blind") or (
        sync_cfg.mode == "auto" and len(anchors) < max(3, sync_cfg.probe_count // 4)
    )
    if need_blind:
        sol.messages.append("Escalating to blind global multi-burst sync (zero clock assumption)...")
        mode_used = "blind"
        blind_anchors = _blind_global_acquire(
            lr_info, hr_info, lr_tf, hr_tf, ls, le, hs, he,
            sync_cfg, cache_dir,
            progress_cb=(lambda m, p: progress_cb(m, 0.50 + 0.25 * p)) if progress_cb else None,
            tick=tick,
        )
        sol.messages.append(f"Blind burst sync found {len(blind_anchors)} anchors")
        if len(blind_anchors) > len(anchors):
            anchors = blind_anchors

    if not anchors:
        sol.messages.append("ERROR: Could not synchronize LR and HR timelines.")
        return sol

    # 4. Layer 1C: Bisect discontinuities (side breaks, commercials, cuts)
    if progress_cb:
        progress_cb("Bisecting edit & side-break discontinuities", 0.78)
    anchors.sort(key=lambda a: a.t_lr)
    before_n = len(anchors)
    with av.open(lr_info.path) as c_lr, av.open(hr_info.path) as c_hr:
        s_lr = c_lr.streams.video[0]; s_lr.codec_context.thread_type = "AUTO"
        s_hr = c_hr.streams.video[0]; s_hr.codec_context.thread_type = "AUTO"
        prober = _HrProber(c_hr, s_hr, hr_tf, hs, he, sync_cfg.min_anchor_ncc)
        _settle_repeats(anchors, prober, _base_rate(anchors), tick)
        rate = _base_rate(anchors)
        anchors = _bisect_discontinuities(anchors, c_lr, s_lr, lr_tf, prober, rate, sync_cfg, tick)
        _settle_repeats(anchors, prober, rate, tick)
    if len(anchors) > before_n:
        sol.messages.append(f"Discontinuity bisection added {len(anchors) - before_n} boundary anchors")

    sol.time_map = fit_piecewise_timemap(
        anchors, ls, le, jump_threshold_sec=sync_cfg.bisect_jump_threshold_sec, mode_used=mode_used
    )
    sol.messages.append(
        f"Piecewise TimeMap: {len(sol.time_map.segments)} segment(s), "
        f"{len(sol.time_map.anchors)} anchors, confidence {sol.time_map.confidence:.2f}"
    )

    # 5. Layer 1.5: Pooled Mutual-FOV Spatial Registration
    if sync_cfg.enable_mutual_fov:
        if progress_cb:
            progress_cb("Solving spatial mutual-FOV registration", 0.86)
        lr_fov, hr_fov, sx, sy, ov, n_in, method = solve_mutual_fov(
            lr_info, hr_info, lr_tf, hr_tf, sol.time_map,
            ls, le, hs, he, n_samples=sync_cfg.spatial_samples, tick=tick,
        )
        sol.lr_fov_crop = lr_fov
        sol.hr_fov_crop = hr_fov
        sol.spatial_scale_x = sx
        sol.spatial_scale_y = sy
        sol.spatial_overlap = ov
        sol.spatial_inliers = n_in
        sol.spatial_method = method
        sol.messages.append(
            f"Spatial FOV ({method}): sx={sx:.4f}, sy={sy:.4f}, inliers={n_in}, overlap={ov:.2f}"
        )
        if lr_fov:
            sol.messages.append(f"  LR mutual-FOV crop: {lr_fov.width}x{lr_fov.height} @ ({lr_fov.left},{lr_fov.top})")
        if hr_fov:
            sol.messages.append(f"  HR mutual-FOV crop: {hr_fov.width}x{hr_fov.height} @ ({hr_fov.left},{hr_fov.top})")

    used = sol.time_map.anchors
    strength = float(np.mean([a.score for a in used])) * min(1.0, len(used) / 6.0)
    sol.ok = strength >= 0.35 and sol.time_map.confidence >= 0.15
    if progress_cb:
        progress_cb("Sync analysis complete", 1.0)
    return sol
