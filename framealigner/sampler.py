"""
Single-Pass LR Sampler + Sliding-Window Exact HR Frame Matcher + Live 3-Frame Blend Gate.

Eliminates SRDC9's Stage 2 (Scene Calibration) and massive 1_EXTRACTED disk dump:
  1. Scans ONLY LR in-memory (scene-change or fixed-interval).
  2. Rejects low-info (blank/fade/flat) and duplicate (64-bit DCT pHash) frames in RAM.
  3. For each surviving LR frame, looks up HR inside a sliding RAM buffer around TimeMap(t_lr):
       - Coarse shift-tolerant blurred NCC (128x72)
       - Fine local p95-block residual disambiguation (320x180, catches mouth-flaps / eye blinks)
       - Live 3-frame temporal blend gate (tests alpha*H[j] + (1-alpha)*H[j+-1] in RAM)
"""

from __future__ import annotations

from dataclasses import dataclass
from collections import deque
from typing import Callable, Deque, Iterator, List, Optional, Tuple

import av
import cv2
import numpy as np

from .config import SamplingConfig
from .sync import TimeMap, find_lr_frame_in_hr
from .utils import compute_phash, hamming_distance_vec
from .video import (
    BufferedFrame,
    DeinterlaceGraph,
    FrameTransform,
    SlidingVideoReader,
    VideoInfo,
    extract_luma_plane,
    frame_seconds,
    grab_frame_at,
)


@dataclass
class MatchedFramePair:
    index: int
    t_lr: float
    t_hr: float
    coarse_ncc: float
    fine_p95_err: float
    blend_gain: float
    blend_alpha: float
    is_live_blended: bool
    lr_bgr: np.ndarray
    hr_bgr: np.ndarray
    phash: int = 0


@dataclass
class SamplingStats:
    lr_scanned: int = 0
    lr_candidates: int = 0
    dropped_low_info: int = 0
    dropped_duplicate: int = 0
    dropped_repeat_band: int = 0
    matched: int = 0
    unmatched: int = 0
    live_blend_rejected: int = 0

    def to_dict(self) -> dict:
        return {
            "lr_scanned": self.lr_scanned,
            "lr_candidates": self.lr_candidates,
            "dropped_low_info": self.dropped_low_info,
            "dropped_duplicate": self.dropped_duplicate,
            "dropped_repeat_band": self.dropped_repeat_band,
            "matched": self.matched,
            "unmatched": self.unmatched,
            "live_blend_rejected": self.live_blend_rejected,
        }


# ============================================================================
# IN-MEMORY FILTERS (LOW-INFO & SCENE CHANGE)
# ============================================================================

def is_low_info_luma(y: np.ndarray, cfg: SamplingConfig) -> bool:
    """Fast downscaled variance + |Laplacian| check to reject blanks/fades/smooth skies."""
    if not cfg.enable_low_info_filter:
        return False
    work_h = 256
    if y.shape[0] > work_h:
        sc = work_h / y.shape[0]
        small = cv2.resize(y, (max(1, int(round(y.shape[1] * sc))), work_h), interpolation=cv2.INTER_AREA)
    else:
        small = y
    var = float(np.var(small))
    low_var = var < cfg.low_info_variance_min
    if cfg.low_info_detail_min <= 0:
        return low_var
    lap = float(np.mean(np.abs(cv2.Laplacian(small, cv2.CV_32F))))
    low_det = lap < cfg.low_info_detail_min
    return (low_var and low_det) if cfg.low_info_require_both else (low_var or low_det)


def _scene_change_score(prev_small: np.ndarray, cur_small: np.ndarray) -> float:
    """
    Fast normalized scene-cut score in [0, 1] combining mean abs luma difference
    and 32-bin histogram L1 distance (robust to noise and compression shimmer).
    """
    mad = float(np.mean(np.abs(cur_small.astype(np.float32) - prev_small.astype(np.float32)))) / 255.0
    h1 = cv2.calcHist([prev_small], [0], None, [32], [0, 256]).ravel()
    h2 = cv2.calcHist([cur_small], [0], None, [32], [0, 256]).ravel()
    h1 /= (h1.sum() + 1e-6)
    h2 /= (h2.sum() + 1e-6)
    hist_d = 0.5 * float(np.sum(np.abs(h1 - h2)))
    return float(min(1.0, 0.55 * (mad * 3.0) + 0.45 * hist_d))


# ============================================================================
# COARSE + FINE HR MATCHING + LIVE 3-FRAME BLEND GATE
# ============================================================================

def _prep_coarse(y: np.ndarray) -> np.ndarray:
    g = cv2.resize(y, (128, 72), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(g, (0, 0), 1.0)


def _thumb(frame, kind: str, prep) -> np.ndarray:
    """Matcher thumbnail of a buffered frame, computed once and kept with the frame."""
    cache = getattr(frame, "small", None)
    if cache is None:
        return prep(frame.luma)
    if kind not in cache:
        cache[kind] = prep(frame.luma)
    return cache[kind]


def _prep_fine(y: np.ndarray) -> np.ndarray:
    g = cv2.resize(y, (320, 180), interpolation=cv2.INTER_AREA).astype(np.float32)
    return cv2.GaussianBlur(g, (0, 0), 0.8)


def _align_gain_and_shift(hr_f: np.ndarray, lr_f: np.ndarray) -> np.ndarray:
    """Quick integer translation + linear luma gain/offset mapping hr_f -> lr_f."""
    pad_y, pad_x = 6, 8
    hp = cv2.copyMakeBorder(hr_f, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_REPLICATE)
    res = cv2.matchTemplate(hp, lr_f, cv2.TM_CCOEFF_NORMED)
    _, _, _, loc = cv2.minMaxLoc(res)
    dx, dy = loc[0] - pad_x, loc[1] - pad_y
    M = np.float32([[1.0, 0.0, -dx], [0.0, 1.0, -dy]])
    hs = cv2.warpAffine(hr_f, M, (lr_f.shape[1], lr_f.shape[0]), borderMode=cv2.BORDER_REPLICATE)
    var_h = float(np.var(hs))
    if var_h > 1e-3:
        cov = float(np.cov(hs.ravel(), lr_f.ravel(), bias=True)[0, 1])
        a = float(np.clip(cov / var_h, 0.3, 3.0))
        b = float(lr_f.mean() - a * hs.mean())
        return a * hs + b
    return hs


def match_lr_in_hr_window(
    lr_luma: np.ndarray,
    expected_hr_t: float,
    hr_frames: List[BufferedFrame],
    cfg: SamplingConfig,
    other_hr_t: Optional[float] = None,
) -> Optional[Tuple[BufferedFrame, float, float, float, float, bool, bool]]:
    """
    Find exact best HR frame in `hr_frames` for `lr_luma`:
      1. Coarse shift-tolerant NCC (128x72)
      2. Fine 95th-percentile local-block residual within +-fine_radius_frames of every
         near-equal peak. Animation cycles repeat the same drawing every few frames while the
         background, speed lines and grain differ, so when repeats score about the same the one
         closest to expected_hr_t (or other_hr_t, a second prediction) wins.
      3. Live 3-frame temporal blend test against H[best-1] and H[best+1]

    Returns (best_frame, coarse_ncc, fine_p95_err, blend_gain, blend_alpha, is_blended, ambiguous);
    `ambiguous` means a repeat elsewhere in time matched about as well.
    or None if no candidate passes match_min_ncc.
    """
    if not hr_frames:
        return None

    def _late(i: int) -> float:
        """Seconds between this frame and the nearest predicted time."""
        d = abs(hr_frames[i].pts - expected_hr_t)
        return d if other_hr_t is None else min(d, abs(hr_frames[i].pts - other_hr_t))

    lc = _prep_coarse(lr_luma)
    if float(lc.std()) < 6.0:
        return None
    lp = cv2.copyMakeBorder(lc, 3, 3, 5, 5, cv2.BORDER_REPLICATE)

    scores = np.empty(len(hr_frames), dtype=np.float32)
    for i, bf in enumerate(hr_frames):
        hc = _thumb(bf, "coarse", _prep_coarse)
        if float(hc.std()) < 6.0:
            scores[i] = 0.0
        else:
            v = float(cv2.matchTemplate(lp, hc, cv2.TM_CCOEFF_NORMED).max())
            scores[i] = v if np.isfinite(v) else 0.0

    best_coarse_i = int(scores.argmax())
    peak_ncc = float(scores[best_coarse_i])
    if peak_ncc < cfg.match_min_ncc:
        return None

    # Gather fine disambiguation neighborhood: +-fine_radius around the peak, plus any near-peak ties
    r = max(1, cfg.fine_radius_frames)
    n = len(hr_frames)
    near = set(range(max(0, best_coarse_i - r), min(n, best_coarse_i + r + 1)))
    for i in range(n):
        is_peak = scores[i] >= scores[max(0, i - 1)] and scores[i] >= scores[min(n - 1, i + 1)]
        if scores[i] >= peak_ncc - 0.06 and (is_peak or _late(i) <= 0.09):
            near.update(range(max(0, i - 1), min(n, i + 2)))
    cand_indices = sorted(near)

    lf = _prep_fine(lr_luma)
    fine_cache = {}
    ambiguous = False
    ranked = []
    for idx in cand_indices:
        if float(scores[idx]) < peak_ncc - 0.06:
            continue
        hf_al = _align_gain_and_shift(_thumb(hr_frames[idx], "fine", _prep_fine), lf)
        fine_cache[idx] = hf_al
        err_map = np.abs(lf - hf_al)
        blk_err = cv2.blur(err_map, (20, 20))[10:-10, 10:-10]
        p95 = float(np.percentile(blk_err, 95))
        # Tiny tie-breaker (0.15 intensity units per second away from predicted clock)
        # so identical static anime cel holds pick the frame closest to the local offset.
        clock_tie = 0.15 * min(2.0, _late(idx))
        ranked.append((p95 + clock_tie, p95, idx))

    if not ranked:
        best_j = best_coarse_i
        best_p95 = 0.0
        h_best = _align_gain_and_shift(_thumb(hr_frames[best_j], "fine", _prep_fine), lf)
    else:
        ranked.sort(key=lambda x: x[0])
        _, best_p95, best_j = ranked[0]
        # Best frame of each separate moment, then the timeliest of those that fit about as well
        limit = best_p95 * 1.25 + 0.5
        moments: List[Tuple[float, int]] = []
        for _, p95, idx in ranked:
            if p95 <= limit and all(abs(idx - j) > r for _, j in moments):
                moments.append((p95, idx))
        if len(moments) > 1:
            best_p95, best_j = min(moments, key=lambda m: _late(m[1]))
            # A held drawing is one long moment, not a repeat
            a, b = min(j for _, j in moments), max(j for _, j in moments)
            ambiguous = float(scores[a:b + 1].min()) < peak_ncc - 0.06
        h_best = fine_cache[best_j]

    # Live 3-frame temporal blend gate (in RAM!)
    blend_gain = 1.0
    blend_alpha = 0.0
    is_blended = False
    if cfg.enable_live_blend_gate:
        crop_sl = (slice(10, -10), slice(10, -10))
        res_l = lf[crop_sl] - h_best[crop_sl]
        base_mse = float(np.mean(res_l * res_l))
        if base_mse > 4.0:
            for nb in (best_j - 1, best_j + 1):
                if 0 <= nb < len(hr_frames):
                    nb_al = fine_cache.get(nb)
                    if nb_al is None:
                        nb_al = _align_gain_and_shift(_thumb(hr_frames[nb], "fine", _prep_fine), lf)
                    diff_h = nb_al[crop_sl] - h_best[crop_sl]
                    denom = float(np.sum(diff_h * diff_h))
                    # Only test if neighbor actually differs significantly (not a held cel!)
                    if denom / diff_h.size > 6.0:
                        alpha = float(np.clip(np.sum(res_l * diff_h) / (denom + 1e-6), 0.0, 1.0))
                        if cfg.live_blend_min_alpha <= alpha <= (1.0 - cfg.live_blend_min_alpha):
                            mix_mse = float(np.mean((res_l - alpha * diff_h) ** 2))
                            gain = base_mse / (mix_mse + 1e-6)
                            if gain > blend_gain:
                                blend_gain = gain
                                blend_alpha = alpha
        if blend_gain >= cfg.live_blend_gain_threshold and blend_alpha >= cfg.live_blend_min_alpha:
            is_blended = True

    return (
        hr_frames[best_j],
        float(scores[best_j]),
        best_p95,
        blend_gain,
        blend_alpha,
        is_blended,
        ambiguous,
    )


# After this many frames in a row without a match, search this many seconds around the prediction.
# Learned in SRDC9: LaserDisc and Blu-ray edits can differ by half a minute from one scene to the next.
LOST_SEARCH = {10: 120.0, 25: 1e9, 60: 1e9}


class _ClockTracker:
    """
    Predicts HR time from the last few unmistakable matches.

    The TimeMap is fitted from sparse anchors, so it can place an edit tens of seconds early or
    late. Recent matches know better. One odd match is ignored; two that agree are taken as a
    real edit in the source.
    """

    def __init__(self):
        self._recent: Deque[Tuple[float, float]] = deque(maxlen=5)  # (t_lr, t_hr)
        self._odd: Optional[Tuple[float, float]] = None

    def predict(self, t_lr: float, rate: float) -> Optional[float]:
        if not self._recent:
            return None
        return float(np.median([hr + rate * (t_lr - lr) for lr, hr in self._recent]))

    def relock(self, t_lr: float, t_hr: float) -> None:
        """Start over from here, after the old timeline stopped matching anything."""
        self._recent.clear()
        self._recent.append((t_lr, t_hr))
        self._odd = None

    def learn(self, t_lr: float, t_hr: float, rate: float) -> None:
        guess = self.predict(t_lr, rate)
        if guess is None or abs(t_hr - guess) <= 0.2:
            self._recent.append((t_lr, t_hr))
            self._odd = None
        elif self._odd is not None and abs(self._odd[1] + rate * (t_lr - self._odd[0]) - t_hr) <= 0.1:
            self._recent.clear()
            self._recent.extend((self._odd, (t_lr, t_hr)))
            self._odd = None
        else:
            self._odd = (t_lr, t_hr)


# ============================================================================
# STREAMING SINGLE-PASS SAMPLER + MATCHER
# ============================================================================

def spread_pairs(
    lr_info: VideoInfo,
    hr_info: VideoInfo,
    lr_transform: FrameTransform,
    hr_transform: FrameTransform,
    time_map: TimeMap,
    cfg: SamplingConfig,
    lr_start: Optional[float] = None,
    lr_end: Optional[float] = None,
    count: int = 48,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_cb: Optional[Callable[[float], None]] = None,
) -> Iterator[Tuple[np.ndarray, np.ndarray]]:
    """Up to `count` clear (LR, HR) pairs from all over the video, for measuring what its frames have in common."""
    ls, le = lr_start or 0.0, lr_end if lr_end is not None else lr_info.duration
    steps = np.arange(count) + 0.5
    times = [ls + (le - ls) * s / count for s in (*steps, *(steps + 0.5)[:-1])]  # the second round fills in for misses
    found = 0
    with SlidingVideoReader(hr_info.path, hr_transform, max_buffer_sec=8.0) as reader:
        for i, t in enumerate(times):
            if found >= count or (cancel_check and cancel_check()):
                return
            if progress_cb:
                progress_cb(max(found / count, i / len(times)))
            t_lr, lr = grab_frame_at(lr_info.path, t, transform=lr_transform)
            if lr is None or t_lr is None:
                continue
            luma = cv2.cvtColor(lr, cv2.COLOR_BGR2GRAY)
            if is_low_info_luma(luma, cfg):
                continue
            t_hr = time_map.lr_to_hr(t_lr)
            m = match_lr_in_hr_window(luma, t_hr, reader.get_window(t_hr, min(1.0, cfg.hr_window_sec)), cfg)
            if m is None or m[1] < 0.85 or m[5]:
                continue
            hr = m[0].get_bgr()
            if hr.shape[1] > 2.5 * lr.shape[1]:  # 4K tells no more than 2x does, and takes a lot of memory
                hr = cv2.resize(hr, (2 * lr.shape[1], round(hr.shape[0] * 2 * lr.shape[1] / hr.shape[1])), interpolation=cv2.INTER_AREA)
            found += 1
            yield lr, hr


def stream_matched_pairs(
    lr_info: VideoInfo,
    hr_info: VideoInfo,
    lr_transform: FrameTransform,
    hr_transform: FrameTransform,
    time_map: TimeMap,
    cfg: SamplingConfig,
    lr_start: Optional[float] = None,
    lr_end: Optional[float] = None,
    hr_start: Optional[float] = None,
    hr_end: Optional[float] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_cb: Optional[Callable[[float, SamplingStats], None]] = None,
    take_first: bool = True,
    initial_hashes: Optional[List[int]] = None,
    skip_ranges: Optional[List[Tuple[float, float]]] = None,
) -> Iterator[Tuple[MatchedFramePair, SamplingStats]]:
    """
    Stream exact matched (LR, HR) BGR pairs in a single forward pass over LR,
    using a sliding RAM window on HR. Never writes raw extracted frames to disk.

    `take_first=False` is for carrying on partway through: the first frame then only sets what
    the next scene change is measured against, as it would have in an unbroken run.
    """
    ls = lr_start if lr_start is not None else 0.0
    le = lr_end if lr_end is not None else lr_info.duration
    hs = hr_start if hr_start is not None else 0.0
    he = hr_end if hr_end is not None else hr_info.duration
    span = max(1.0, le - ls)

    stats = SamplingStats()
    seen_hashes: List[np.uint64] = [np.uint64(h) for h in (initial_hashes or ())]
    seen_hashes_arr = np.array(seen_hashes, dtype=np.uint64) if seen_hashes else np.empty(0, dtype=np.uint64)

    # Follows real matches, so a misplaced edit in the TimeMap cannot pull pairs apart
    clock = _ClockTracker()
    consecutive_misses = 0
    pair_idx = 0

    with av.open(lr_info.path) as c_lr, SlidingVideoReader(hr_info.path, hr_transform, max_buffer_sec=14.0) as hr_reader:
        s_lr = c_lr.streams.video[0]
        s_lr.codec_context.thread_type = "AUTO"
        tb_lr = float(s_lr.time_base)

        deint_lr: Optional[DeinterlaceGraph] = None
        if lr_transform.deinterlace:
            try:
                deint_lr = DeinterlaceGraph(s_lr, lr_transform.deinterlace_filter)
            except Exception:
                deint_lr = None

        if ls > 0:
            c_lr.seek(int(ls / tb_lr), stream=s_lr, backward=True, any_frame=False)

        prev_scene_small: Optional[np.ndarray] = None
        last_selected_t = -1e9
        next_interval_t = ls

        for raw_frame in c_lr.decode(s_lr):
            if cancel_check and cancel_check():
                break

            frames = deint_lr.push_pull(raw_frame) if deint_lr is not None else [raw_frame]
            for f in frames:
                if f.pts is None:
                    continue
                ft = frame_seconds(f, tb_lr)
                if ft < ls - 0.02:
                    continue
                if ft > le + 0.02:
                    return

                if skip_ranges and any(s <= ft <= e for s, e in skip_ranges):
                    stats.dropped_repeat_band += 1
                    prev_scene_small = None
                    continue

                stats.lr_scanned += 1
                lr_y = lr_transform.apply(extract_luma_plane(f))

                # Decide whether this LR frame is a candidate
                selected = False
                if cfg.mode == "interval":
                    if ft >= next_interval_t:
                        selected = True
                        next_interval_t = ft + max(0.05, cfg.interval_sec)
                else:
                    cur_small = cv2.resize(lr_y, (128, 72), interpolation=cv2.INTER_AREA)
                    if prev_scene_small is None:
                        selected = take_first
                    else:
                        sc_diff = _scene_change_score(prev_scene_small, cur_small)
                        if sc_diff >= cfg.scene_threshold and (ft - last_selected_t) >= cfg.min_scene_gap_sec:
                            selected = True
                    prev_scene_small = cur_small

                if not selected:
                    if progress_cb and stats.lr_scanned % 120 == 0:
                        progress_cb(min(1.0, (ft - ls) / span), stats)
                    continue

                last_selected_t = ft
                stats.lr_candidates += 1

                # 1. In-memory low-info filter
                if is_low_info_luma(lr_y, cfg):
                    stats.dropped_low_info += 1
                    continue

                # 2. In-memory vectorized 64-bit DCT pHash deduplication
                h_val = compute_phash(lr_y)
                if cfg.phash_dedupe_threshold >= 0:
                    if seen_hashes_arr.size > 0:
                        if int(hamming_distance_vec(h_val, seen_hashes_arr).min()) < cfg.phash_dedupe_threshold:
                            stats.dropped_duplicate += 1
                            continue
                    seen_hashes.append(h_val)
                    # Rebuild contiguous uint64 array periodically (tiny cost)
                    seen_hashes_arr = np.array(seen_hashes, dtype=np.uint64)

                # 3. Predict HR timestamp from recent matches, with the piecewise TimeMap as second opinion
                map_hr = time_map.lr_to_hr(ft)
                seg = time_map.segment_at(ft)
                rate = seg.a if seg is not None else 1.0
                tracked = clock.predict(ft, rate)
                pred_hr = map_hr if tracked is None else tracked
                gap = abs(map_hr - pred_hr)
                if pred_hr < hs - 2.0 or pred_hr > he + 2.0:
                    stats.unmatched += 1
                    continue

                # Widen search window automatically if a brief unmapped micro-edit happens
                win = cfg.hr_window_sec
                if consecutive_misses >= 3:
                    win = max(win, 5.0)
                if consecutive_misses >= 8:
                    win = max(win, 12.0)

                # Furthest apart the two can be and still share one search window in memory
                max_span = hr_reader.max_window_sec - 2.0 * cfg.hr_window_sec
                if 0.4 < gap <= max_span:
                    # The two disagree (usually around an edit): search one window covering both
                    hr_frames = hr_reader.get_window((pred_hr + map_hr) / 2.0, win + gap / 2.0)
                    match = match_lr_in_hr_window(lr_y, pred_hr, hr_frames, cfg, other_hr_t=map_hr)
                else:
                    hr_frames = hr_reader.get_window(pred_hr, win)
                    match = match_lr_in_hr_window(lr_y, pred_hr, hr_frames, cfg)
                    if gap > max_span and gap > 0.4 and (match is None or match[1] < 0.9):
                        # Too far apart for one window: try the TimeMap's spot and keep the better fit
                        hr_frames = hr_reader.get_window(map_hr, max(win, 4.0))
                        other = match_lr_in_hr_window(lr_y, map_hr, hr_frames, cfg)
                        if other is not None and (match is None or other[1] > match[1]):
                            match = other

                found_far = False
                if match is None and consecutive_misses + 1 in LOST_SEARCH:
                    # Lost for a while: one release may be missing a scene. Look much further away.
                    t_found = find_lr_frame_in_hr(
                        hr_info, hr_transform, lr_y, pred_hr, LOST_SEARCH[consecutive_misses + 1], hs, he, 0.8, cancel_check,
                    )
                    if t_found is not None:
                        hr_frames = hr_reader.get_window(t_found, cfg.hr_window_sec)
                        match = match_lr_in_hr_window(lr_y, t_found, hr_frames, cfg)
                        found_far = match is not None

                if match is None:
                    stats.unmatched += 1
                    consecutive_misses += 1
                    continue

                best_bf, coarse_ncc, fine_p95, blend_gain, blend_alpha, is_blended, ambiguous = match
                consecutive_misses = 0

                if found_far:
                    clock.relock(ft, best_bf.pts)
                elif coarse_ncc >= 0.82 and not ambiguous:
                    clock.learn(ft, best_bf.pts, rate)

                if is_blended:
                    stats.live_blend_rejected += 1
                    continue

                # Check HR low-info too before converting BGR
                if is_low_info_luma(best_bf.luma, cfg):
                    stats.dropped_low_info += 1
                    continue

                # Decode full-quality BGR ONLY for verified surviving pairs!
                lr_bgr = lr_transform.apply(
                    lr_transform.to_bgr(f)
                )
                hr_bgr = best_bf.get_bgr()

                pair_idx += 1
                stats.matched += 1
                pair = MatchedFramePair(
                    index=pair_idx,
                    t_lr=ft,
                    t_hr=best_bf.pts,
                    coarse_ncc=coarse_ncc,
                    fine_p95_err=fine_p95,
                    blend_gain=blend_gain,
                    blend_alpha=blend_alpha,
                    is_live_blended=is_blended,
                    lr_bgr=lr_bgr,
                    hr_bgr=hr_bgr,
                    phash=int(h_val),
                )
                if progress_cb:
                    progress_cb(min(1.0, (ft - ls) / span), stats)
                yield pair, stats

                if cfg.max_frames_per_pair > 0 and stats.matched >= cfg.max_frames_per_pair:
                    return
