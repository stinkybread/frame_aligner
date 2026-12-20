"""
Project & Pipeline Orchestrator.

Manages:
  - Persistent project workspace (`project.json`, per-pair sync cache, aligned pairs,
    reversible `_QUARANTINE/` folder, and structured `pairs_index.json`).
  - Stage execution with real-time progress callbacks, live thumbnail notifications,
    and graceful pause/cancel/resume.
  - Interactive visual inspection helpers (wipe, 50/50 overlay, abs-diff heatmap,
    ghost overlay, live color-regrade preview, sync sample frames).
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

from .aligner import align_pair
from .color import apply_color_variant
from .config import ColorConfig, PipelineConfig, VideoPairSpec
from .curation import ExportResult, export_dataset
from .qc import evaluate_pair_qc
from .sampler import match_lr_in_hr_window, stream_matched_pairs
from .sync import SyncSolution, analyze_sync
from .utils import VIDEO_EXTS, encode_jpeg_bytes, imread_bgr, imwrite_image, natural_sort_key
from .video import SlidingVideoReader, VideoInfo, build_transform, grab_frame_at, probe_video


def _norm_path_key(p: str | Path) -> str:
    """Case-insensitive normalized path key for reliable equality checks on Windows."""
    try:
        return str(Path(p).resolve()).lower()
    except Exception:
        return str(p).strip().lower()


def scan_video_folders(lr_folder: str | Path, hr_folder: str | Path) -> List[VideoPairSpec]:
    """Auto-pair matching video stems across LR and HR folders."""
    lr_p = Path(lr_folder)
    hr_p = Path(hr_folder)
    if not lr_p.is_dir() or not hr_p.is_dir():
        return []
    if _norm_path_key(lr_p) == _norm_path_key(hr_p):
        raise ValueError("LR and HR folders point to the exact same directory. Please select two different folders.")

    lr_map = {p.stem.lower(): p for p in lr_p.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS}
    hr_map = {p.stem.lower(): p for p in hr_p.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS}

    common = sorted(set(lr_map) & set(hr_map), key=natural_sort_key)
    pairs: List[VideoPairSpec] = []
    for i, stem in enumerate(common):
        lr_file = lr_map[stem]
        hr_file = hr_map[stem]
        pairs.append(VideoPairSpec(
            id=f"pair_{i+1:03d}_{lr_file.stem}",
            name=lr_file.stem,
            lr_path=str(lr_file),
            hr_path=str(hr_file),
        ))
    return pairs


# ============================================================================
# PROJECT REGISTRY (RECENT & DISCOVERED WORKSPACES)
# ============================================================================

DEFAULT_PROJECTS_ROOT = Path(r"D:\FrameAligner_Projects")
_REGISTRY_FILE = Path.home() / ".framealigner_studio.json"


def _load_registry() -> dict:
    if _REGISTRY_FILE.exists():
        try:
            with open(_REGISTRY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"base_dir": str(DEFAULT_PROJECTS_ROOT), "recent": []}


def _save_registry(reg: dict) -> None:
    try:
        with open(_REGISTRY_FILE, "w", encoding="utf-8") as f:
            json.dump(reg, f, indent=2)
    except Exception:
        pass


def register_recent_project(project_dir: str | Path, base_dir: Optional[str | Path] = None) -> None:
    reg = _load_registry()
    p_str = str(Path(project_dir).resolve())
    recent = [r for r in reg.get("recent", []) if _norm_path_key(r) != _norm_path_key(p_str)]
    recent.insert(0, p_str)
    reg["recent"] = recent[:20]
    if base_dir is not None:
        reg["base_dir"] = str(Path(base_dir).resolve())
    _save_registry(reg)


def list_known_projects() -> dict:
    """List recent projects + any projects discovered under the default/last base folder."""
    reg = _load_registry()
    base_dir = Path(reg.get("base_dir") or str(DEFAULT_PROJECTS_ROOT))

    candidates: List[Path] = []
    seen: set = set()

    def _add(p: Path):
        k = _norm_path_key(p)
        if k not in seen and (p / "project.json").is_file():
            seen.add(k)
            candidates.append(p)

    for r in reg.get("recent", []):
        _add(Path(r))
    for root in (base_dir, DEFAULT_PROJECTS_ROOT):
        if root.is_dir():
            for child in root.iterdir():
                if child.is_dir():
                    _add(child)

    projects = []
    for p in candidates:
        try:
            cfg_file = p / "project.json"
            with open(cfg_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
            pairs = raw.get("pairs", [])
            kept_total, quar_total = 0, 0
            ws = ProjectWorkspace(p)
            for pr in pairs:
                recs = ws.load_records(pr.get("name", ""))
                kept_total += sum(1 for r in recs if r.get("status") == "kept")
                quar_total += sum(1 for r in recs if r.get("status") == "quarantined")
            projects.append({
                "name": raw.get("project_name") or p.name,
                "path": str(p),
                "pair_names": [pr.get("name", "") for pr in pairs],
                "pair_count": len(pairs),
                "kept_count": kept_total,
                "quarantined_count": quar_total,
                "updated": cfg_file.stat().st_mtime,
            })
        except Exception:
            continue

    projects.sort(key=lambda x: -x["updated"])
    return {
        "base_dir": str(base_dir),
        "projects": projects,
    }


def _pair_window(pair: VideoPairSpec) -> tuple:
    return (pair.lr_start, pair.lr_end, pair.hr_start, pair.hr_end)


class ProjectWorkspace:
    """Manages persistent state and artifacts on disk for a FrameAligner project."""

    def __init__(self, root_dir: str | Path):
        self.root = Path(root_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.cache_dir = self.root / "_cache"
        self.cache_dir.mkdir(exist_ok=True)
        self.config_path = self.root / "project.json"
        self.sync_dir = self.root / "_sync"
        self.sync_dir.mkdir(exist_ok=True)

    def save_config(self, cfg: PipelineConfig) -> None:
        cfg.output_dir = str(self.root)
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(cfg.model_dump(), f, indent=2)

    def load_config(self) -> Optional[PipelineConfig]:
        if not self.config_path.exists():
            return None
        with open(self.config_path, "r", encoding="utf-8") as f:
            return PipelineConfig.model_validate(json.load(f))

    def pair_dir(self, pair_name: str) -> Path:
        safe = "".join(c if (c.isalnum() or c in "._- ") else "_" for c in pair_name).strip() or "pair"
        d = self.root / "pairs" / safe
        d.mkdir(parents=True, exist_ok=True)
        return d

    def aligned_dir(self, pair_name: str) -> Path:
        d = self.pair_dir(pair_name) / "aligned"
        (d / "LR").mkdir(parents=True, exist_ok=True)
        (d / "HR").mkdir(parents=True, exist_ok=True)
        return d

    def quarantine_dir(self, pair_name: str) -> Path:
        d = self.pair_dir(pair_name) / "quarantine"
        (d / "LR").mkdir(parents=True, exist_ok=True)
        (d / "HR").mkdir(parents=True, exist_ok=True)
        return d

    def sync_file(self, pair_id: str) -> Path:
        return self.sync_dir / f"{pair_id}.json"

    def save_sync(
        self,
        pair_id: str,
        lr_info: VideoInfo,
        hr_info: VideoInfo,
        sol: SyncSolution,
        window: Optional[tuple] = None,
    ) -> None:
        payload = {
            "pair_id": pair_id,
            "lr_info": lr_info.to_dict(),
            "hr_info": hr_info.to_dict(),
            "solution": sol.to_dict(),
            "window": list(window) if window is not None else None,
            "updated": time.time(),
        }
        with open(self.sync_file(pair_id), "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)

    def load_sync(
        self,
        pair_id: str,
        expected_lr: Optional[str] = None,
        expected_hr: Optional[str] = None,
        expected_window: Optional[tuple] = None,
    ) -> Optional[dict]:
        p = self.sync_file(pair_id)
        if not p.exists():
            return None
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None
        # Invalidate stale sync cache if LR or HR video paths changed!
        cached_lr = data.get("lr_info", {}).get("path")
        cached_hr = data.get("hr_info", {}).get("path")
        if expected_lr and cached_lr and _norm_path_key(cached_lr) != _norm_path_key(expected_lr):
            return None
        if expected_hr and cached_hr and _norm_path_key(cached_hr) != _norm_path_key(expected_hr):
            return None
        # A sync solved for a different trim range no longer applies (older caches have no window)
        if expected_window is not None and data.get("window") is not None:
            if list(data["window"]) != list(expected_window):
                return None
        return data

    def load_pair_sync(self, pair: VideoPairSpec) -> Optional[dict]:
        """Cached sync for this pair, only if it matches the pair's current files and trim range."""
        return self.load_sync(
            pair.id, expected_lr=pair.lr_path, expected_hr=pair.hr_path, expected_window=_pair_window(pair),
        )

    def records_file(self, pair_name: str) -> Path:
        return self.pair_dir(pair_name) / "records.json"

    def save_records(self, pair_name: str, records: List[dict]) -> None:
        with open(self.records_file(pair_name), "w", encoding="utf-8") as f:
            json.dump(records, f, indent=2)

    def load_records(self, pair_name: str) -> List[dict]:
        p = self.records_file(pair_name)
        if not p.exists():
            return []
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)

    def move_pair_status(self, pair_name: str, filename: str, to_quarantine: bool) -> bool:
        """Reversibly move a single aligned frame pair (and all its variants) between aligned/ and quarantine/."""
        src_root = self.aligned_dir(pair_name) if to_quarantine else self.quarantine_dir(pair_name)
        dst_root = self.quarantine_dir(pair_name) if to_quarantine else self.aligned_dir(pair_name)

        moved = False
        for sub in src_root.iterdir():
            if not sub.is_dir():
                continue
            src_f = sub / filename
            if src_f.exists():
                dst_sub = dst_root / sub.name
                dst_sub.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src_f), str(dst_sub / filename))
                moved = True

        # Update records.json
        recs = self.load_records(pair_name)
        for r in recs:
            if r.get("filename") == filename:
                r["status"] = "quarantined" if to_quarantine else "kept"
                break
        if recs:
            self.save_records(pair_name, recs)
        return moved

    def restore_all_quarantined(self, pair_name: str) -> int:
        q_lr = self.quarantine_dir(pair_name) / "LR"
        if not q_lr.is_dir():
            return 0
        count = 0
        for f in list(q_lr.glob("*.png")):
            if self.move_pair_status(pair_name, f.name, to_quarantine=False):
                count += 1
        return count


# ============================================================================
# END-TO-END PAIR RUNNER
# ============================================================================

def _validate_pair_paths(pair: VideoPairSpec) -> None:
    if not pair.lr_path or not pair.hr_path:
        raise ValueError(f"Pair '{pair.name}' is missing an LR or HR video path.")
    if _norm_path_key(pair.lr_path) == _norm_path_key(pair.hr_path):
        raise ValueError(
            f"Pair '{pair.name}' has LR and HR pointing to the exact same file ({pair.lr_path}). "
            f"Please select separate LR and HR video files."
        )


def run_sync_for_pair(
    ws: ProjectWorkspace,
    pair: VideoPairSpec,
    cfg: PipelineConfig,
    emit: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Probe both videos, solve piecewise TimeMap + Mutual FOV, and cache in workspace."""
    _validate_pair_paths(pair)
    if emit:
        emit({"type": "log", "pair_id": pair.id, "message": f"Probing {pair.name}..."})

    lr_info = probe_video(pair.lr_path)
    hr_info = probe_video(pair.hr_path)

    def _pcb(msg: str, frac: float):
        if emit:
            emit({"type": "progress", "pair_id": pair.id, "stage": "sync", "message": msg, "progress": round(frac, 3)})

    sol = analyze_sync(
        lr_info, hr_info, cfg.preprocess, cfg.sync,
        lr_start=pair.lr_start, lr_end=pair.lr_end,
        hr_start=pair.hr_start, hr_end=pair.hr_end,
        offset_hint=pair.offset_hint,
        cache_dir=ws.cache_dir,
        progress_cb=_pcb,
    )
    ws.save_sync(pair.id, lr_info, hr_info, sol, window=_pair_window(pair))
    return ws.load_pair_sync(pair)


def run_align_for_pair(
    ws: ProjectWorkspace,
    pair: VideoPairSpec,
    cfg: PipelineConfig,
    cancel_check: Optional[Callable[[], bool]] = None,
    emit: Optional[Callable[[dict], None]] = None,
) -> dict:
    """
    Execute full streaming pipeline for a single video pair:
      Sync (cached or fresh) -> Single-pass LR sample & exact HR match ->
      Ground-up Sub-pixel Align -> Unified QC & Ghost Quarantine -> Color Variants.
    """
    _validate_pair_paths(pair)
    t0 = time.time()
    sync_data = ws.load_pair_sync(pair)
    if sync_data is None or not sync_data.get("solution", {}).get("ok"):
        sync_data = run_sync_for_pair(ws, pair, cfg, emit=emit)

    sol = SyncSolution.from_dict(sync_data["solution"])
    if not sol.ok:
        raise RuntimeError(f"Sync failed for {pair.name}: {'; '.join(sol.messages)}")

    lr_info = VideoInfo(**sync_data["lr_info"])
    hr_info = VideoInfo(**sync_data["hr_info"])

    lr_tf = build_transform(lr_info, "lr", cfg.preprocess, pre_crop=sol.lr_border_crop, post_crop=sol.lr_fov_crop)
    hr_tf = build_transform(hr_info, "hr", cfg.preprocess, pre_crop=sol.hr_border_crop, post_crop=sol.hr_fov_crop)

    aligned_root = ws.aligned_dir(pair.name)
    quarantine_root = ws.quarantine_dir(pair.name)
    records: List[dict] = []

    counts = {"matched": 0, "aligned": 0, "align_failed": 0, "kept": 0, "quarantined": 0}
    last_stats = {}

    def _samp_progress(frac: float, st):
        nonlocal last_stats
        last_stats = st.to_dict()
        if emit:
            emit({
                "type": "progress",
                "pair_id": pair.id,
                "stage": "process",
                "progress": round(frac, 3),
                "message": f"{pair.name}: {counts['kept']} kept, {counts['quarantined']} quarantined, {st.live_blend_rejected} blend-gated",
                "counts": dict(counts),
                "sampling": last_stats,
            })

    for matched, st in stream_matched_pairs(
        lr_info, hr_info, lr_tf, hr_tf, sol.time_map, cfg.sampling,
        lr_start=pair.lr_start, lr_end=pair.lr_end,
        hr_start=pair.hr_start, hr_end=pair.hr_end,
        cancel_check=cancel_check,
        progress_cb=_samp_progress,
    ):
        if cancel_check and cancel_check():
            break

        counts["matched"] += 1
        fname = f"{pair.name}_{matched.index:05d}.png"

        # 1. Ground-up sub-pixel alignment
        al = align_pair(matched.lr_bgr, matched.hr_bgr, cfg.align)
        if not al.ok or al.lr_aligned is None or al.hr_aligned is None:
            counts["align_failed"] += 1
            records.append({
                "filename": fname,
                "pair_name": pair.name,
                "status": "align_failed",
                "t_lr": round(matched.t_lr, 3),
                "t_hr": round(matched.t_hr, 3),
                "match_ncc": round(matched.coarse_ncc, 4),
                "align": al.metrics_dict(),
                "qc": None,
            })
            continue

        counts["aligned"] += 1

        # 2. Unified QC & Ghost detection
        qc_res, _ = evaluate_pair_qc(al.lr_aligned, al.hr_aligned, cfg.align.scale, cfg.qc, want_overlay=False)
        dest = quarantine_root if qc_res.quarantine else aligned_root
        status = "quarantined" if qc_res.quarantine else "kept"

        imwrite_image(dest / "LR" / fname, al.lr_aligned)
        imwrite_image(dest / "HR" / fname, al.hr_aligned)

        # 3. Color variants (generated for kept pairs, and also for quarantined so restore stays complete)
        color_reports = {}
        if cfg.color.enable_variants:
            for vname in cfg.color.variants:
                if vname == "HR":
                    continue
                v_img, c_rep = apply_color_variant(al.lr_aligned, al.hr_aligned, vname, cfg.color)
                imwrite_image(dest / vname / fname, v_img)
                color_reports[vname] = c_rep.to_dict()

        counts[status] += 1
        rec = {
            "filename": fname,
            "pair_name": pair.name,
            "status": status,
            "t_lr": round(matched.t_lr, 3),
            "t_hr": round(matched.t_hr, 3),
            "offset": round(matched.t_hr - matched.t_lr, 3),
            "match_ncc": round(matched.coarse_ncc, 4),
            "blend_gain": round(matched.blend_gain, 3),
            "align": al.metrics_dict(),
            "qc": qc_res.to_dict(),
            "color": color_reports,
        }
        records.append(rec)

        # Save records periodically & notify UI
        if len(records) % 5 == 0:
            ws.save_records(pair.name, records)
        if emit:
            emit({
                "type": "pair_item",
                "pair_id": pair.id,
                "pair_name": pair.name,
                "record": rec,
                "counts": dict(counts),
            })

    ws.save_records(pair.name, records)
    summary = {
        "pair_id": pair.id,
        "pair_name": pair.name,
        "elapsed_sec": round(time.time() - t0, 2),
        "counts": counts,
        "sampling": last_stats,
    }
    return summary


# ============================================================================
# VISUAL INSPECTION RENDERERS (FOR WEB STUDIO API)
# ============================================================================

from collections import OrderedDict
import threading

_SYNC_PREVIEW_LOCK = threading.Lock()
_SYNC_PREVIEW_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()
_SYNC_PREVIEW_MAX = 16


def get_sync_preview_bundle(
    ws: ProjectWorkspace,
    pair: VideoPairSpec,
    cfg: PipelineConfig,
    t_lr: float,
    exact_match: bool = True,
    apply_align: bool = False,
) -> Optional[dict]:
    """
    Resolve and cache a synced preview pair at `t_lr`:
      - exact_match=True (default): runs Layer 2 exact frame matcher (coarse NCC +
        fine p95-block disambiguation + live 3-frame blend check) around the coarse
        TimeMap prediction so the preview shows the EXACT matched frame.
      - apply_align=True: also runs our ground-up sub-pixel aligner on the preview
        frame so users can verify final pixel lock before running the full movie.
    """
    sync_path = ws.sync_file(pair.id)
    key = (
        str(ws.root),
        pair.id,
        sync_path.stat().st_mtime_ns if sync_path.exists() else 0,  # never preview an older sync
        _norm_path_key(pair.lr_path),
        _norm_path_key(pair.hr_path),
        round(float(t_lr), 3),
        bool(exact_match),
        bool(apply_align),
    )
    with _SYNC_PREVIEW_LOCK:
        cached = _SYNC_PREVIEW_CACHE.get(key)
        if cached is not None:
            _SYNC_PREVIEW_CACHE.move_to_end(key)
            return cached

    sync_data = ws.load_pair_sync(pair)
    if not sync_data:
        return None
    sol = SyncSolution.from_dict(sync_data["solution"])
    lr_info = VideoInfo(**sync_data["lr_info"])
    hr_info = VideoInfo(**sync_data["hr_info"])

    lr_tf = build_transform(lr_info, "lr", cfg.preprocess, pre_crop=sol.lr_border_crop, post_crop=sol.lr_fov_crop)
    hr_tf = build_transform(hr_info, "hr", cfg.preprocess, pre_crop=sol.hr_border_crop, post_crop=sol.hr_fov_crop)

    t_lr_act, lf = grab_frame_at(lr_info.path, t_lr, transform=lr_tf, luma_only=False)
    if lf is None or t_lr_act is None:
        return None

    t_hr_pred = sol.time_map.lr_to_hr(t_lr_act)
    t_hr_used = t_hr_pred
    match_meta = {
        "exact_match": exact_match,
        "t_lr_actual": round(t_lr_act, 3),
        "t_hr_predicted": round(t_hr_pred, 3),
        "t_hr_matched": round(t_hr_pred, 3),
        "delta_from_pred_sec": 0.0,
        "match_ncc": None,
        "fine_p95_err": None,
        "blend_gain": None,
        "is_live_blended": False,
        "aligned": False,
        "align_method": "",
        "align_ncc_before": None,
        "align_ncc_after": None,
    }

    hf = None
    if exact_match:
        lr_y = cv2.cvtColor(lf, cv2.COLOR_BGR2GRAY)
        with SlidingVideoReader(hr_info.path, hr_tf, max_buffer_sec=10.0) as reader:
            win = reader.get_window(t_hr_pred, max(1.8, cfg.sampling.hr_window_sec))
            m = match_lr_in_hr_window(lr_y, t_hr_pred, win, cfg.sampling)
            if m is not None:
                best_bf, coarse_ncc, fine_p95, blend_gain, _, is_blended, _ = m
                hf = best_bf.get_bgr()
                t_hr_used = best_bf.pts
                match_meta.update({
                    "t_hr_matched": round(t_hr_used, 3),
                    "delta_from_pred_sec": round(t_hr_used - t_hr_pred, 3),
                    "match_ncc": round(coarse_ncc, 4),
                    "fine_p95_err": round(fine_p95, 2),
                    "blend_gain": round(blend_gain, 3),
                    "is_live_blended": bool(is_blended),
                })

    if hf is None:
        t_hr_act, hf = grab_frame_at(hr_info.path, t_hr_pred, transform=hr_tf, luma_only=False)
        if hf is None:
            return None
        t_hr_used = t_hr_act if t_hr_act is not None else t_hr_pred
        match_meta["t_hr_matched"] = round(t_hr_used, 3)

    if apply_align:
        al = align_pair(lf, hf, cfg.align)
        if al.ok and al.lr_aligned is not None and al.hr_aligned is not None:
            lf, hf = al.lr_aligned, al.hr_aligned
            match_meta.update({
                "aligned": True,
                "align_method": al.method_used,
                "align_ncc_before": round(al.ncc_before, 4),
                "align_ncc_after": round(al.ncc_after, 4),
            })

    h = min(540, lf.shape[0])
    w = int(round(lf.shape[1] * (h / lf.shape[0])))
    lf_r = cv2.resize(lf, (w, h), interpolation=cv2.INTER_AREA)
    hf_r = cv2.resize(hf, (w, h), interpolation=cv2.INTER_AREA)
    ov_r = cv2.addWeighted(lf_r, 0.5, hf_r, 0.5, 0)

    bundle = {
        "meta": match_meta,
        "lr": encode_jpeg_bytes(lf_r, 90),
        "hr": encode_jpeg_bytes(hf_r, 90),
        "overlay": encode_jpeg_bytes(ov_r, 90),
        "side_by_side": encode_jpeg_bytes(np.hstack([lf_r, hf_r]), 90),
    }

    with _SYNC_PREVIEW_LOCK:
        _SYNC_PREVIEW_CACHE[key] = bundle
        while len(_SYNC_PREVIEW_CACHE) > _SYNC_PREVIEW_MAX:
            _SYNC_PREVIEW_CACHE.popitem(last=False)

    return bundle


def render_sync_preview(
    ws: ProjectWorkspace,
    pair: VideoPairSpec,
    cfg: PipelineConfig,
    t_lr: float,
    mode: str = "side_by_side",
    exact_match: bool = True,
    apply_align: bool = False,
) -> Optional[bytes]:
    """Render cached live preview frame at `t_lr`."""
    bundle = get_sync_preview_bundle(ws, pair, cfg, t_lr, exact_match=exact_match, apply_align=apply_align)
    if not bundle:
        return None
    return bundle.get(mode, bundle["side_by_side"])


def render_aligned_view(
    ws: ProjectWorkspace,
    pair_name: str,
    filename: str,
    view: str = "lr",   # lr | hr | overlay | diff | ghost | variant:<name>
    cfg: Optional[PipelineConfig] = None,
) -> Optional[bytes]:
    """Render an aligned/quarantined frame pair in any inspection view."""
    base = ws.aligned_dir(pair_name)
    if not (base / "LR" / filename).exists():
        base = ws.quarantine_dir(pair_name)
    lr_p = base / "LR" / filename
    hr_p = base / "HR" / filename
    if not lr_p.exists() or not hr_p.exists():
        return None

    if view.startswith("variant:"):
        vname = view.split(":", 1)[1]
        vp = base / vname / filename
        if vp.exists():
            im = imread_bgr(vp)
            return encode_jpeg_bytes(im, 92) if im is not None else None

    lr = imread_bgr(lr_p)
    hr = imread_bgr(hr_p)
    if lr is None or hr is None:
        return None

    if view == "lr":
        # Upscale LR with nearest/cubic only for display parity? Keep crisp bicubic at HR size or native!
        # Returning native LR lets browser scale cleanly with pixelated/smooth toggle.
        return encode_jpeg_bytes(lr, 92)
    if view == "hr":
        return encode_jpeg_bytes(hr, 92)

    h, w = lr.shape[:2]
    hr_small = cv2.resize(hr, (w, h), interpolation=cv2.INTER_AREA)

    if view == "overlay":
        return encode_jpeg_bytes(cv2.addWeighted(lr, 0.5, hr_small, 0.5, 0), 90)
    if view == "diff":
        diff = np.abs(lr.astype(np.float32) - hr_small.astype(np.float32)).mean(axis=2)
        heat = cv2.applyColorMap(np.clip(diff * 4.0, 0, 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
        return encode_jpeg_bytes(heat, 90)
    if view == "ghost":
        qcfg = cfg.qc if cfg else PipelineConfig().qc
        scale = cfg.align.scale if cfg else max(1, round(hr.shape[1] / max(1, lr.shape[1])))
        _, over = evaluate_pair_qc(lr, hr, scale, qcfg, want_overlay=True)
        return encode_jpeg_bytes(over if over is not None else lr, 90)
    return encode_jpeg_bytes(lr, 92)
