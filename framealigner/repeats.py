"""
Cross-episode repeated opening / ending / eyecatch detector.

Adapted from Vaibhav Bhat's chaptercut.py (1.0.0) to run completely in-process with PyAV
(zero ffmpeg / ffprobe / mkvmerge subprocesses) across separate episode files:
  1. Decodes each LR episode's primary audio stream to mono 8 kHz via PyAV and computes
     24-band log-mel fingerprints at 10 frames/s (cached in the project's _cache folder).
  2. Joins all episodes end-to-end with a short silence spacer and runs FFT sliding Pearson
     correlation (`AudioIndex`) to discover recurring sections, refine their exact edges,
     and label roles (OP / ED).
  3. Verifies every audio match visually across 8 frames using perceptual dHash via PyAV:
     if an episode reuses the same song over different animation (e.g. a redrawn OP or unique
     ending visuals), it splits into a separate visual version and is kept rather than skipped.
"""

from __future__ import annotations

import bisect
import hashlib
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import av
import cv2
import numpy as np

from .config import VideoPairSpec
from .utils import JobCancelled, write_json
from .video import grab_frame_at
from .workspace import ProjectWorkspace

# Audio fingerprint parameters (identical to chaptercut.py 1.0.0)
SR = 8000
HOP = 800            # 0.1 s per feature frame
NFFT = 1024
FPS_A = SR / HOP     # 10.0 frames/s
N_BANDS = 24
FEAT_FLOOR = 1e-5
SPACER_SEC = 5.0     # silence gap inserted between concatenated episodes


@dataclass
class RepeatConfig:
    probe_len: float = 12.0
    probe_step: float = 4.0
    min_segment: float = 20.0
    match_thresh: float = 0.72
    edge_thresh: float = 0.50
    max_extend: float = 45.0
    min_repeats: int = 2
    visual_points: int = 8
    hash_dist: int = 12


@dataclass
class _Instance:
    start: float
    end: float
    align: float
    score: float


@dataclass
class _Group:
    gid: str
    role: str
    ref_start: float
    ref_len: float
    instances: List[_Instance] = field(default_factory=list)


def _mel_filterbank(sr: int = SR, nfft: int = NFFT, n: int = N_BANDS, fmin: float = 100.0, fmax: float = 3800.0) -> np.ndarray:
    def hz2mel(f):
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel2hz(m):
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

    hz = mel2hz(np.linspace(hz2mel(fmin), hz2mel(fmax), n + 2))
    bins = np.fft.rfftfreq(nfft, 1.0 / sr)
    fb = np.zeros((n, len(bins)), dtype=np.float32)
    for i in range(n):
        lo, c, hi = hz[i], hz[i + 1], hz[i + 2]
        fb[i] = np.maximum(0.0, np.minimum((bins - lo) / max(1e-9, c - lo), (hi - bins) / max(1e-9, hi - c)))
    return fb


def _pick_audio_stream(container) -> Optional[av.audio.stream.AudioStream]:
    """Deterministically choose the primary audio stream (preferring default/original/Japanese)."""
    streams = list(container.streams.audio)
    if not streams:
        return None
    for s in streams:
        lang = str((s.metadata or {}).get("language", "")).lower()
        if lang in ("jpn", "ja", "japanese"):
            return s
    for s in streams:
        if getattr(s.disposition, "default", False):
            return s
    return streams[0]


def extract_audio_features(
    path: str,
    cache_dir: Path,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Optional[np.ndarray]:
    """
    Decode an episode's audio track in-process via PyAV to 24-band log-mel features at 10 fps.
    Returns None if the file has no usable audio track. Cached as .npy under `cache_dir`.
    """
    if not path or not os.path.isfile(path):
        return None
    st = os.stat(path)
    key = hashlib.sha1(f"{Path(path).resolve()}|{st.st_size}|{int(st.st_mtime)}|pyav_v1".encode()).hexdigest()[:16]
    cache = cache_dir / f"audiofeat_{key}.npy"
    if cache.is_file():
        try:
            arr = np.load(cache)
            if arr.ndim == 2 and arr.shape[1] == N_BANDS and len(arr) > 0:
                return arr.astype(np.float32)
        except Exception:
            pass

    window = np.hanning(NFFT).astype(np.float32)
    fb = _mel_filterbank()
    buf = np.zeros(0, dtype=np.float32)
    chunks: List[np.ndarray] = []

    try:
        with av.open(path) as container:
            stream = _pick_audio_stream(container)
            if stream is None:
                return None
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SR)
            pending: List[np.ndarray] = []
            pending_samples = 0

            def _flush(samples: np.ndarray) -> None:
                nonlocal buf
                if samples.size == 0:
                    return
                buf = np.concatenate([buf, samples])
                if len(buf) >= NFFT:
                    n = (len(buf) - NFFT) // HOP + 1
                    frames = np.lib.stride_tricks.sliding_window_view(buf, NFFT)[::HOP][:n]
                    spec = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
                    chunks.append(np.log10(spec.astype(np.float32) @ fb.T + FEAT_FLOOR).astype(np.float32))
                    buf = buf[n * HOP:]

            for frame in container.decode(stream):
                if cancel_check and cancel_check():
                    raise JobCancelled()
                for rf in resampler.resample(frame):
                    arr = rf.to_ndarray().reshape(-1).astype(np.float32) / 32768.0
                    pending.append(arr)
                    pending_samples += arr.size
                    if pending_samples >= SR * 30:
                        _flush(np.concatenate(pending))
                        pending.clear()
                        pending_samples = 0
            # Drain resampler
            for rf in resampler.resample(None):
                arr = rf.to_ndarray().reshape(-1).astype(np.float32) / 32768.0
                pending.append(arr)
            if pending:
                _flush(np.concatenate(pending))
    except JobCancelled:
        raise
    except Exception:
        return None

    if not chunks:
        return None
    feats = np.concatenate(chunks, axis=0)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        np.save(cache, feats)
    except OSError:
        pass
    return feats


class AudioIndex:
    """Whole-series fingerprint with FFT-based sliding Pearson correlation (from chaptercut.py)."""

    def __init__(self, feats: np.ndarray, max_ref_s: float = 400.0):
        X = feats.astype(np.float64)
        self.X = X
        self.N, self.B = X.shape
        self.nfft = 1 << int(math.ceil(math.log2(max(16, self.N + int(max_ref_s * FPS_A) + 1))))
        self.FX = np.fft.rfft(X, n=self.nfft, axis=0).astype(np.complex64)
        self.c1 = np.concatenate([[0.0], np.cumsum(X.sum(1))])
        self.c2 = np.concatenate([[0.0], np.cumsum((X * X).sum(1))])

    def correlate(self, start_f: int, length_f: int) -> Optional[np.ndarray]:
        return self.correlate_ref(self.X[start_f:start_f + length_f])

    def correlate_ref(self, R: np.ndarray) -> Optional[np.ndarray]:
        M = len(R)
        if M < 5 or M >= self.N:
            return None
        r0 = R - R.mean()
        rn = math.sqrt(float((r0 * r0).sum()))
        if rn < 1e-6:
            return None
        FR = np.fft.rfft(r0, n=self.nfft, axis=0).astype(np.complex64)
        num = np.fft.irfft((self.FX * np.conj(FR)).sum(axis=1), n=self.nfft)[: self.N - M + 1]
        s1 = self.c1[M:] - self.c1[:-M]
        s2 = self.c2[M:] - self.c2[:-M]
        var = s2 - s1 * s1 / (M * self.B)
        return num / (np.sqrt(np.maximum(var, 1e-9)) * rn)

    def window_sim(self, a: int, b: int, d0: int, d1: int, w: int) -> np.ndarray:
        n = d1 - d0
        out = np.full(n, -1.0)
        lo = max(d0, -a, -b)
        hi = min(d1, self.N - w - a + 1, self.N - w - b + 1)
        if hi <= lo:
            return out
        A = np.lib.stride_tricks.sliding_window_view(self.X[a + lo:a + hi + w - 1], w, axis=0)
        Bm = np.lib.stride_tricks.sliding_window_view(self.X[b + lo:b + hi + w - 1], w, axis=0)
        A = A.reshape(A.shape[0], -1)
        Bm = Bm.reshape(Bm.shape[0], -1)
        A = A - A.mean(1, keepdims=True)
        Bm = Bm - Bm.mean(1, keepdims=True)
        den = np.sqrt((A * A).sum(1) * (Bm * Bm).sum(1)) + 1e-9
        out[lo - d0:hi - d0] = (A * Bm).sum(1) / den
        return out


def _find_peaks(score: Optional[np.ndarray], thresh: float, min_sep: int) -> List[int]:
    if score is None:
        return []
    idx = np.flatnonzero(score >= thresh)
    if not len(idx):
        return []
    order = idx[np.argsort(-score[idx])]
    blocked = np.zeros(len(score), dtype=bool)
    taken = []
    for i in order:
        if blocked[i]:
            continue
        taken.append(int(i))
        blocked[max(0, i - min_sep + 1): i + min_sep] = True
    return sorted(taken)


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _discover_groups(ai: AudioIndex, cfg: RepeatConfig, cancel_check: Optional[Callable[[], bool]] = None) -> List[_Group]:
    # Coarse copy (5 frames/s, 12 bands) for fast discovery across the series
    if ai.N < 20:
        return []
    Xc = ai.X[: (ai.N // 2) * 2].reshape(-1, 2, ai.B).mean(1)
    Xc = Xc.reshape(len(Xc), ai.B // 2, 2).mean(2)
    co = AudioIndex(Xc.astype(np.float32), max_ref_s=2.0 * (cfg.probe_len + 1.0))
    rate = FPS_A / 2.0
    probe = max(4, int(round(cfg.probe_len * rate)))
    step = max(2, int(round(cfg.probe_step * rate)))
    if co.N <= probe:
        return []

    good: Dict[int, np.ndarray] = {}
    covered = np.zeros(co.N, dtype=bool)
    for p in range(0, co.N - probe, step):
        if cancel_check and cancel_check():
            raise JobCancelled()
        if covered[p] and covered[min(co.N - 1, p + probe - 1)]:
            continue
        R = co.X[p:p + probe]
        if float(R.std()) < 0.25:
            continue
        sc = co.correlate_ref(R)
        pk = _find_peaks(sc, cfg.match_thresh, probe)
        if len(pk) >= cfg.min_repeats:
            good[p] = np.array(pk)
            for k in pk:
                if abs(k - p) >= probe:
                    covered[k:k + probe] = True

    segs: List[List[int]] = []
    keys = sorted(good)
    cur: List[int] = []
    tol = max(2, int(1.5 * rate))

    def consistent(p: int, q: int) -> bool:
        a, b = good[p], good[q]
        hits = sum(1 for x in a if np.min(np.abs(b - (x + (q - p)))) <= tol)
        return hits >= 0.6 * min(len(a), len(b))

    for k in keys:
        if cur and k - cur[-1] == step and consistent(cur[-1], k):
            cur.append(k)
        else:
            if cur:
                segs.append(cur)
            cur = [k]
    if cur:
        segs.append(cur)

    groups: List[_Group] = []
    for s in segs:
        start_f = int(round(s[0] / rate * FPS_A))
        len_f = int(round((s[-1] - s[0] + probe) / rate * FPS_A))
        if len_f / FPS_A < cfg.min_segment:
            continue
        sc = ai.correlate(start_f, len_f)
        pk = _find_peaks(sc, cfg.match_thresh, len_f)
        if len(pk) < cfg.min_repeats:
            continue
        groups.append(_Group(
            "", "", start_f / FPS_A, len_f / FPS_A,
            [_Instance(k / FPS_A, (k + len_f) / FPS_A, k / FPS_A, float(sc[k])) for k in pk],
        ))
    return groups


def _merge_groups(groups: List[_Group]) -> List[_Group]:
    groups = sorted(groups, key=lambda g: (-len(g.instances), -g.ref_len))
    kept: List[_Group] = []
    for g in groups:
        dup = False
        for k in kept:
            hits = sum(
                1 for i in g.instances
                if any(_overlap(i.start, i.end, j.start, j.end) > 0.5 * min(i.end - i.start, j.end - j.start) for j in k.instances)
            )
            if hits >= 0.5 * len(g.instances):
                dup = True
                break
        if not dup:
            kept.append(g)
    return sorted(kept, key=lambda g: g.instances[0].start)


def _refine_extents(ai: AudioIndex, g: _Group, cfg: RepeatConfig) -> None:
    w = 8
    ext = int(round(cfg.max_extend * FPS_A))
    L = max(w, int(round(g.ref_len * FPS_A)))
    offs = [int(round(i.align * FPS_A)) for i in g.instances]
    d0, d1 = -ext, L + ext
    for j, inst in enumerate(g.instances):
        others = [o for k, o in enumerate(offs) if k != j][:6]
        if not others:
            continue
        sims = np.stack([ai.window_sim(offs[j], o, d0, d1, w) for o in others])
        sim = np.median(sims, axis=0)
        good = sim >= cfg.edge_thresh
        idx = np.flatnonzero(good)
        if not len(idx):
            continue
        filled = good.copy()
        gap = int(2.0 * FPS_A)
        for a, b in zip(idx[:-1], idx[1:]):
            if 1 < b - a <= gap:
                filled[a:b] = True
        mid = -d0 + L // 2
        mid = max(0, min(len(filled) - 1, mid))
        if not filled[mid]:
            mid = int(idx[np.argmin(np.abs(idx - mid))])
        a = mid
        while a > 0 and filled[a - 1]:
            a -= 1
        b = mid
        while b < len(filled) - 1 and filled[b + 1]:
            b += 1
        sf = offs[j] + d0 + a
        inst.start = 0.0 if sf <= 0 else (sf + w // 2) / FPS_A
        inst.end = min(ai.N / FPS_A, (offs[j] + d0 + b + w // 2) / FPS_A)


def _tighten_and_rematch(ai: AudioIndex, g: _Group, cfg: RepeatConfig) -> None:
    rs = float(np.median([i.start - i.align for i in g.instances]))
    rend = float(np.median([i.end - i.align for i in g.instances]))
    if rend - rs < 0.75 * cfg.min_segment:
        return
    ref = g.instances[0]
    new_start, new_len = max(0.0, ref.align + rs), rend - rs
    s_f, l_f = int(round(new_start * FPS_A)), int(round(new_len * FPS_A))
    sc = ai.correlate(s_f, l_f)
    pk = _find_peaks(sc, cfg.match_thresh, l_f)
    if len(pk) < len(g.instances):
        return
    g.ref_start, g.ref_len = new_start, new_len
    g.instances = [_Instance(k / FPS_A, (k + l_f) / FPS_A, k / FPS_A, float(sc[k])) for k in pk]
    _refine_extents(ai, g, cfg)


def _add_partial_matches(ai: AudioIndex, g: _Group, cfg: RepeatConfig) -> None:
    s_f = int(round(g.ref_start * FPS_A))
    l_f = int(round(0.8 * g.ref_len * FPS_A))
    if l_f / FPS_A < 0.75 * cfg.min_segment:
        return
    sc = ai.correlate(s_f, l_f)
    added = 0
    for k in _find_peaks(sc, cfg.match_thresh + 0.05, l_f):
        t = k / FPS_A
        if any(abs(t - i.align) < 0.5 * g.ref_len for i in g.instances):
            continue
        g.instances.append(_Instance(t, min(t + g.ref_len, ai.N / FPS_A), t, float(sc[k])))
        added += 1
    if added:
        g.instances.sort(key=lambda i: i.align)
        _refine_extents(ai, g, cfg)


def _dhash_bgr(img: Optional[np.ndarray]) -> Optional[np.ndarray]:
    if img is None:
        return None
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    small = cv2.resize(g, (9, 8), interpolation=cv2.INTER_AREA).astype(np.int16)
    return (small[:, 1:] > small[:, :-1]).ravel()


def _sample_visual_hashes(video_path: str, start: float, end: float, points: int) -> List[Optional[np.ndarray]]:
    dur = max(0.2, end - start)
    times = [start + dur * (0.08 + 0.84 * i / max(1, points - 1)) for i in range(points)]
    hashes: List[Optional[np.ndarray]] = []
    for t in times:
        _, frame = grab_frame_at(video_path, t)
        hashes.append(_dhash_bgr(frame))
    return hashes


def _visual_match_fraction(a: List[Optional[np.ndarray]], b: List[Optional[np.ndarray]], max_dist: int) -> Tuple[int, int]:
    matches = total = 0
    for ha, hb in zip(a, b):
        if ha is None or hb is None:
            continue
        total += 1
        if int(np.count_nonzero(ha != hb)) <= max_dist:
            matches += 1
    return matches, total


def _assign_role(instances_local: List[dict]) -> str:
    """Label a group OP (near episode start), ED (near episode end), or Repeat."""
    rel_pos = [
        (inst["start"] + inst["end"]) * 0.5 / max(1.0, inst["ep_duration"])
        for inst in instances_local
    ]
    med = float(np.median(rel_pos)) if rel_pos else 0.5
    if med < 0.38:
        return "OP"
    if med > 0.62:
        return "ED"
    return "Repeat"


def detect_repeated_sections(
    ws: ProjectWorkspace,
    pairs: List[VideoPairSpec],
    cfg: Optional[RepeatConfig] = None,
    progress_cb: Optional[Callable[[str, float], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """
    Detect repeated openings, endings, and eyecatches across LR videos in `pairs`.
    Saves the result to `<project>/_sync/repeats.json` and returns the full report dict.
    """
    rcfg = cfg or RepeatConfig()
    if len(pairs) < 2:
        report = {"updated": time.time(), "groups": [], "bands_by_pair": {}, "message": "Need at least 2 episodes to find repeats."}
        save_repeats(ws, report)
        return report

    # 1. Decode / load cached audio fingerprints for each LR episode
    ep_entries: List[dict] = []
    spacer = np.full((int(round(SPACER_SEC * FPS_A)), N_BANDS), math.log10(FEAT_FLOOR), dtype=np.float32)
    concat_parts: List[np.ndarray] = []
    cursor_f = 0

    for idx, p in enumerate(pairs):
        if cancel_check and cancel_check():
            raise JobCancelled()
        if progress_cb:
            progress_cb(f"Listening to {p.name}", 0.45 * idx / len(pairs))
        feats = extract_audio_features(p.lr_path, ws.cache_dir, cancel_check=cancel_check)
        if feats is None or len(feats) < 10:
            continue
        dur_s = len(feats) / FPS_A
        ep_entries.append({
            "pair_id": p.id,
            "pair_name": p.name,
            "lr_path": p.lr_path,
            "offset_s": cursor_f / FPS_A,
            "duration_s": dur_s,
        })
        concat_parts.append(feats)
        cursor_f += len(feats)
        concat_parts.append(spacer)
        cursor_f += len(spacer)

    if len(ep_entries) < 2:
        report = {"updated": time.time(), "groups": [], "bands_by_pair": {}, "message": "Not enough episodes with audio tracks."}
        save_repeats(ws, report)
        return report

    if progress_cb:
        progress_cb("Finding repeating soundtracks", 0.50)

    joined = np.concatenate(concat_parts, axis=0)
    ai = AudioIndex(joined, max_ref_s=max(120.0, rcfg.probe_len * 4.0))
    raw_groups = _discover_groups(ai, rcfg, cancel_check=cancel_check)
    groups = _merge_groups(raw_groups)

    if progress_cb:
        progress_cb(f"Refining edges of {len(groups)} repeating section(s)", 0.65)

    for g in groups:
        if cancel_check and cancel_check():
            raise JobCancelled()
        _refine_extents(ai, g, rcfg)
        _tighten_and_rematch(ai, g, rcfg)
        _add_partial_matches(ai, g, rcfg)

    # Map concatenated instances back to individual episodes
    ep_starts = [e["offset_s"] for e in ep_entries]

    def map_to_ep(inst: _Instance) -> Optional[dict]:
        mid = 0.5 * (inst.start + inst.end)
        k = bisect.bisect_right(ep_starts, mid) - 1
        if k < 0 or k >= len(ep_entries):
            return None
        ep = ep_entries[k]
        local_s = max(0.0, inst.start - ep["offset_s"])
        local_e = min(ep["duration_s"], inst.end - ep["offset_s"])
        if local_e - local_s < 0.5 * rcfg.min_segment:
            return None
        return {
            "pair_id": ep["pair_id"],
            "pair_name": ep["pair_name"],
            "lr_path": ep["lr_path"],
            "ep_duration": ep["duration_s"],
            "start": round(local_s, 2),
            "end": round(local_e, 2),
            "audio_score": round(float(inst.score), 3),
        }

    # 3. Visual version clustering (keeps redrawn OPs / unique-footage EDs!)
    final_groups: List[dict] = []
    bands_by_pair: Dict[str, List[dict]] = {}
    role_counts = {"OP": 0, "ED": 0, "Repeat": 0}

    for gi, g in enumerate(groups):
        if cancel_check and cancel_check():
            raise JobCancelled()
        if progress_cb:
            progress_cb("Checking visuals across episodes", 0.72 + 0.25 * gi / max(1, len(groups)))

        mapped: List[dict] = []
        seen_eps = set()
        for inst in g.instances:
            m = map_to_ep(inst)
            if m and m["pair_id"] not in seen_eps:
                seen_eps.add(m["pair_id"])
                mapped.append(m)
        if len(mapped) < rcfg.min_repeats:
            continue

        # Sample visual dHashes for each occurrence and cluster by visual similarity
        clusters: List[Tuple[List[Optional[np.ndarray]], List[dict]]] = []
        for occ in mapped:
            vh = _sample_visual_hashes(occ["lr_path"], occ["start"], occ["end"], rcfg.visual_points)
            placed = False
            for ref_h, members in clusters:
                matches, total = _visual_match_fraction(ref_h, vh, rcfg.hash_dist)
                # If video frames are unreadable (total == 0), trust audio; otherwise require >= 60% visual agreement
                if total == 0 or matches >= max(1, int(math.ceil(0.6 * total))):
                    occ["visual_match"] = f"{matches}/{total}" if total else "audio-only"
                    members.append(occ)
                    placed = True
                    break
            if not placed:
                occ["visual_match"] = "reference"
                clusters.append((vh, [occ]))

        base_role = _assign_role(mapped)
        for ci, (_, members) in enumerate(clusters):
            if len(members) < rcfg.min_repeats:
                # Unique animation over the same song -> keep it, don't create a skip band!
                continue
            role_counts[base_role] += 1
            gid = f"{base_role}{role_counts[base_role]}"
            label_word = {"OP": "Opening", "ED": "Ending"}.get(base_role, "Repeated section")
            label = f"{label_word} {role_counts[base_role]}" if role_counts[base_role] > 1 else label_word
            if len(clusters) > 1:
                label = f"{label} (v{ci + 1})"

            kept_ep = members[0]["pair_name"]
            group_bands: List[dict] = []
            for mi, occ in enumerate(members):
                is_skip = mi > 0
                band = {
                    "id": f"{gid}_{occ['pair_id']}",
                    "group_id": gid,
                    "role": base_role,
                    "label": label,
                    "pair_id": occ["pair_id"],
                    "pair_name": occ["pair_name"],
                    "start": occ["start"],
                    "end": occ["end"],
                    "audio_score": occ["audio_score"],
                    "visual_match": occ["visual_match"],
                    "kept_in": kept_ep,
                    "skip": is_skip,
                }
                group_bands.append(band)
                bands_by_pair.setdefault(occ["pair_id"], []).append(band)

            final_groups.append({
                "id": gid,
                "role": base_role,
                "label": label,
                "kept_in": kept_ep,
                "skipped_count": sum(1 for b in group_bands if b["skip"]),
                "total_count": len(group_bands),
                "duration_sec": round(float(np.median([b["end"] - b["start"] for b in group_bands])), 1),
                "bands": group_bands,
            })

    report = {
        "updated": time.time(),
        "groups": final_groups,
        "bands_by_pair": bands_by_pair,
        "message": (
            f"Found {len(final_groups)} repeated section(s)."
            if final_groups
            else "No repeated openings or endings found."
        ),
    }
    save_repeats(ws, report)
    if progress_cb:
        progress_cb(report["message"], 1.0)
    return report


def repeats_path(ws: ProjectWorkspace) -> Path:
    return ws.sync_dir / "repeats.json"


def save_repeats(ws: ProjectWorkspace, report: dict) -> None:
    write_json(repeats_path(ws), report)


def load_repeats(ws: ProjectWorkspace) -> dict:
    p = repeats_path(ws)
    if not p.is_file():
        return {"updated": 0, "groups": [], "bands_by_pair": {}, "message": ""}
    try:
        import json
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"updated": 0, "groups": [], "bands_by_pair": {}, "message": ""}


def toggle_repeat_band(ws: ProjectWorkspace, band_id: str, skip: bool) -> dict:
    """Switch one repeat band on (skip=True) or back off (skip=False) and persist."""
    report = load_repeats(ws)
    found = False
    for g in report.get("groups", []):
        for b in g.get("bands", []):
            if b.get("id") == band_id:
                b["skip"] = bool(skip)
                found = True
        g["skipped_count"] = sum(1 for b in g.get("bands", []) if b.get("skip"))
    for bands in (report.get("bands_by_pair") or {}).values():
        for b in bands:
            if b.get("id") == band_id:
                b["skip"] = bool(skip)
                found = True
    if not found:
        raise KeyError("That repeated section wasn't found.")
    report["updated"] = time.time()
    save_repeats(ws, report)
    return report


def skip_ranges_for_pair(ws: ProjectWorkspace, pair_id: str) -> List[Tuple[float, float]]:
    """Enabled (start, end) skip windows for one episode."""
    report = load_repeats(ws)
    bands = (report.get("bands_by_pair") or {}).get(pair_id) or []
    return [(float(b["start"]), float(b["end"])) for b in bands if b.get("skip") and float(b["end"]) > float(b["start"])]
