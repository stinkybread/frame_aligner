"""
Runs one video through sync, alignment and quality checks, exports the result,
and renders the previews shown on the Sync and Review pages.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable, List, Optional

import cv2
import numpy as np

from .aligner import align_pair, fit_whole_frame
from .color import apply_color_variant
from .config import PipelineConfig, VideoPairSpec
from .curation import ExportResult, ExportSource, export_dataset
from .distortion import Distortion, measure
from .qc import check_lines_up, check_same_content, evaluate_pair_qc
from .sampler import match_lr_in_hr_window, spread_pairs, stream_matched_pairs
from .sync import SyncSolution, analyze_sync
from .utils import JobCancelled, encode_jpeg_bytes, imread_bgr, imwrite_image
from .video import SlidingVideoReader, VideoInfo, build_transform, grab_frame_at, probe_video
from .workspace import ProjectWorkspace, count_records, norm_path_key


# ============================================================================
# ONE VIDEO, START TO FINISH
# ============================================================================

def _validate_pair_paths(pair: VideoPairSpec) -> None:
    for side, path in (("LR", pair.lr_path), ("HR", pair.hr_path)):
        if not path:
            raise ValueError(f"No {side} video is set.")
        if not Path(path).is_file():
            raise ValueError(f"The {side} video isn't there any more: {path}")
    if norm_path_key(pair.lr_path) == norm_path_key(pair.hr_path):
        raise ValueError(f"LR and HR are the same file ({pair.lr_path}). Choose two different videos.")


def run_sync_for_pair(
    ws: ProjectWorkspace,
    pair: VideoPairSpec,
    cfg: PipelineConfig,
    cancel_check: Optional[Callable[[], bool]] = None,
    emit: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Solve the timeline and shared picture area, and save it. Raises JobCancelled if stopped."""
    _validate_pair_paths(pair)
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
        cancel_check=cancel_check,
    )
    return ws.save_sync(pair, cfg, lr_info, hr_info, sol)


def _transforms(sync_data: dict, cfg: PipelineConfig):
    sol = SyncSolution.from_dict(sync_data["solution"])
    lr_info, hr_info = VideoInfo(**sync_data["lr_info"]), VideoInfo(**sync_data["hr_info"])
    lr_tf = build_transform(lr_info, "lr", cfg.preprocess, pre_crop=sol.lr_border_crop, post_crop=sol.lr_fov_crop)
    hr_tf = build_transform(hr_info, "hr", cfg.preprocess, pre_crop=sol.hr_border_crop, post_crop=sol.hr_fov_crop)
    return sol, lr_info, hr_info, lr_tf, hr_tf


MEASURE_SHARE = 0.08  # of one video's progress


def distortion_for_pair(
    ws: ProjectWorkspace,
    pair: VideoPairSpec,
    cfg: PipelineConfig,
    sync_data: dict,
    cancel_check: Optional[Callable[[], bool]] = None,
    emit: Optional[Callable[[dict], None]] = None,
) -> Optional[Distortion]:
    """
    What this LR transfer does to every frame, or None if nothing worth correcting.
    Measured the first time it's needed, then kept with the sync.
    """
    if not cfg.align.correct_distortion:
        return None
    known = sync_data.get("distortion")
    if known is None:
        def _pcb(frac: float):
            if emit:
                emit({"type": "progress", "pair_id": pair.id, "stage": "measure", "message": f"{pair.name}: checking LR for a stretch", "progress": round(frac * MEASURE_SHARE, 3)})

        sol, lr_info, hr_info, lr_tf, hr_tf = _transforms(sync_data, cfg)
        try:
            found, info = measure(
                spread_pairs(
                    lr_info, hr_info, lr_tf, hr_tf, sol.time_map, cfg.sampling,
                    lr_start=pair.lr_start, lr_end=pair.lr_end, cancel_check=cancel_check, progress_cb=_pcb,
                ),
                fit_whole_frame,
            )
        except Exception as exc:  # worth a try, not worth losing the video over
            if emit:
                emit({"type": "log", "level": "error", "message": f"{pair.name}: could not check LR for a stretch, so none is corrected ({exc})"})
            return None
        if cancel_check and cancel_check():
            raise JobCancelled()
        known = {"checked": info, "grid": found.to_dict() if found else None}
        ws.save_distortion(pair, sync_data, known)
        if emit and found:
            emit({"type": "log", "message": f"{pair.name}: LR is stretched by up to {found.largest:.1f} pixels in the same place in every frame. HR now follows it."})
    return Distortion.from_dict(known.get("grid"))


def run_align_for_pair(
    ws: ProjectWorkspace,
    pair: VideoPairSpec,
    cfg: PipelineConfig,
    cancel_check: Optional[Callable[[], bool]] = None,
    emit: Optional[Callable[[dict], None]] = None,
    resume: bool = False,
) -> dict:
    """
    Sync if needed, then sample LR, find each HR frame, align, check and save.

    What an earlier run left is moved to previous/<date time> first, and put back
    if this run doesn't manage to produce a single frame.

    With `resume`, a run that was cut short (FrameAligner closed, the PC restarted) carries on
    just after the last frame it saved, and keeps the frames it already has.
    """
    _validate_pair_paths(pair)
    t0 = time.time()
    sync_data = ws.load_sync(pair, cfg)
    if sync_data is None or not sync_data["solution"].get("ok"):
        sync_data = run_sync_for_pair(ws, pair, cfg, cancel_check=cancel_check, emit=emit)
    sol, lr_info, hr_info, lr_tf, hr_tf = _transforms(sync_data, cfg)
    if not sol.ok:
        raise RuntimeError(f"Sync failed: {'; '.join(sol.messages)}")

    # Measuring gets the first slice of the progress bar, and only if it has to be done
    start = MEASURE_SHARE if cfg.align.correct_distortion and "distortion" not in sync_data else 0.0
    distortion = distortion_for_pair(ws, pair, cfg, sync_data, cancel_check=cancel_check, emit=emit)
    counts = {"matched": 0, "aligned": 0, "align_failed": 0, "kept": 0, "quarantined": 0}
    last_stats: dict = {}

    # Where to begin on LR, and how far along that already is
    begin = pair.lr_start or 0.0
    finish = pair.lr_end if pair.lr_end is not None else lr_info.duration
    lr_from, done_share, index_offset = pair.lr_start, 0.0, 0
    earlier = ws.load_records(pair.name) if resume else []
    initial_hashes: List[int] = []
    if earlier:
        last = max(float(r.get("t_lr") or 0.0) for r in earlier)
        step_gap = cfg.sampling.interval_sec if cfg.sampling.mode == "interval" else cfg.sampling.min_scene_gap_sec
        lr_from = max(begin, last + max(0.05, step_gap))
        done_share = min(1.0, max(0.0, (lr_from - begin) / max(1e-6, finish - begin)))
        index_offset = max((_frame_number(r.get("filename", "")) for r in earlier), default=0)
        initial_hashes = [int(r["phash"]) for r in earlier if r.get("phash") is not None]
        for r in earlier:
            counts["matched"] += 1
            counts["aligned"] += r.get("status") != "align_failed"
            if r.get("status") in counts:
                counts[r["status"]] += 1
        if emit:
            emit({"type": "log", "message": f"{pair.name}: carrying on from {lr_from:.1f}s, after the {len(earlier)} frames already done"})

    def _samp_progress(frac: float, st):
        nonlocal last_stats
        last_stats = st.to_dict()
        frac = done_share + (1 - done_share) * frac
        if emit:
            emit({
                "type": "progress",
                "pair_id": pair.id,
                "stage": "process",
                "progress": round(start + (1 - start) * frac, 3),
                "message": f"{pair.name}: {counts['kept']} kept, {counts['quarantined']} quarantined, {st.live_blend_rejected} blend-gated",
                "counts": dict(counts),
                "sampling": last_stats,
            })

    skip_ranges = []
    if cfg.sync.skip_repeated_sections:
        from .repeats import skip_ranges_for_pair
        skip_ranges = skip_ranges_for_pair(ws, pair.id)
        if skip_ranges and emit:
            emit({"type": "log", "message": f"{pair.name}: skipping {len(skip_ranges)} repeated section(s)"})

    archived = None if earlier else ws.archive_frames(pair.name)
    if archived and emit:
        emit({"type": "log", "message": f"{pair.name}: moved the earlier frames to {archived}"})
    try:
        for matched, _ in stream_matched_pairs(
            lr_info, hr_info, lr_tf, hr_tf, sol.time_map, cfg.sampling,
            lr_start=lr_from, lr_end=pair.lr_end, take_first=not earlier,
            hr_start=pair.hr_start, hr_end=pair.hr_end,
            cancel_check=cancel_check,
            progress_cb=_samp_progress,
            initial_hashes=initial_hashes or None,
            skip_ranges=skip_ranges or None,
        ):
            if cancel_check and cancel_check():
                break
            rec = _process_frame(ws, pair, cfg, matched, distortion, index_offset)
            # Saved frame by frame: a crash loses nothing, and frames set aside meanwhile stay set aside
            ws.update_records(pair.name, lambda recs: recs.append(rec))
            counts["matched"] += 1
            counts["aligned"] += rec["status"] != "align_failed"
            counts[rec["status"]] += 1
            if emit and rec["status"] != "align_failed":
                emit({
                    "type": "pair_item",
                    "pair_id": pair.id,
                    "pair_name": pair.name,
                    "record": rec,
                    "counts": dict(counts),
                })
    finally:
        if archived and not counts["matched"]:
            ws.restore_archive(pair.name, archived)
            if emit:
                emit({"type": "log", "message": f"{pair.name}: nothing new was made, so the earlier frames are back"})

    return {
        "pair_id": pair.id,
        "pair_name": pair.name,
        "elapsed_sec": round(time.time() - t0, 2),
        "counts": counts,
        "sampling": last_stats,
        "stopped": bool(cancel_check and cancel_check()),
    }


def _frame_number(filename: str) -> int:
    m = re.search(r"_(\d+)\.png$", filename)
    return int(m.group(1)) if m else 0


def _process_frame(ws: ProjectWorkspace, pair: VideoPairSpec, cfg: PipelineConfig, matched,
                   distortion: Optional[Distortion] = None, index_offset: int = 0) -> dict:
    """Align one matched pair, check it, save the images and return its record."""
    fname = f"{pair.name}_{matched.index + index_offset:05d}.png"
    al = align_pair(matched.lr_bgr, matched.hr_bgr, cfg.align, distortion)
    rec = {
        "filename": fname,
        "pair_name": pair.name,
        "status": "align_failed",
        "t_lr": round(matched.t_lr, 3),
        "t_hr": round(matched.t_hr, 3),
        "offset": round(matched.t_hr - matched.t_lr, 3),
        "match_ncc": round(matched.coarse_ncc, 4),
        "blend_gain": round(matched.blend_gain, 3),
        "phash": int(getattr(matched, "phash", 0)),
        "align": al.metrics_dict(),
        "qc": None,
        "color": {},
    }
    if not al.ok or al.lr_aligned is None or al.hr_aligned is None:
        return rec

    qc_res, _ = evaluate_pair_qc(al.lr_aligned, al.hr_aligned, cfg.align.scale, cfg.qc, want_overlay=False)
    dest = ws.quarantine_dir(pair.name) if qc_res.quarantine else ws.aligned_dir(pair.name)
    imwrite_image(dest / "LR" / fname, al.lr_aligned)
    imwrite_image(dest / "HR" / fname, al.hr_aligned)
    from .summary import write_frame_thumb
    write_frame_thumb(ws, pair.name, fname, al.hr_aligned)

    # Quarantined frames get their variants too, so restoring one later is complete
    for vname in wanted_variants(cfg):
        v_img, c_rep = apply_color_variant(al.lr_aligned, al.hr_aligned, vname, cfg.color)
        imwrite_image(dest / vname / fname, v_img)
        rec["color"][vname] = c_rep.to_dict()

    rec["status"] = "quarantined" if qc_res.quarantine else "kept"
    rec["qc"] = qc_res.to_dict()
    return rec


def recheck_pair(
    ws: ProjectWorkspace,
    pair: VideoPairSpec,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_cb: Optional[Callable[[float], None]] = None,
) -> dict:
    """
    Look at kept frames that were aligned before these checks existed: do LR and HR show the same
    thing, and does every part line up? A frame is only ever checked once, so one you restore by
    hand stays.
    """
    def unchecked(r: dict) -> bool:
        qc = r.get("qc") or {}
        return not qc.get("content_score") or qc.get("misplaced_pct") is None

    todo = [n for n, r in ws.kept_records(pair.name).items() if unchecked(r)]
    folder, found = ws.aligned_dir(pair.name), {}

    def save() -> None:
        """Note what was measured, and set aside the frames that differ."""
        if not found:
            return
        done = dict(found)
        found.clear()

        def note(recs):
            for r in recs:
                if r.get("filename") in done:
                    values, reasons = done[r["filename"]]
                    qc = {**(r.get("qc") or {}), **values}
                    if reasons:
                        qc.update(passed=False, quarantine=True, reasons=[*qc.get("reasons", []), *reasons])
                    r["qc"] = qc
        ws.update_records(pair.name, note)
        ws.set_quarantined(pair.name, [n for n, (_, reasons) in done.items() if reasons], True)

    before = {r.get("filename"): r.get("qc") or {} for r in ws.load_records(pair.name)}
    checked = flagged = 0
    try:
        for i, name in enumerate(todo):
            if cancel_check and cancel_check():
                raise JobCancelled()
            if progress_cb:
                progress_cb(i / len(todo))
            lr, hr = imread_bgr(folder / "LR" / name), imread_bgr(folder / "HR" / name)
            if lr is None or hr is None:
                continue  # moved or set aside meanwhile
            values, reasons = {}, []
            if not before[name].get("content_score"):
                values["different_content"], values["content_score"] = check_same_content(lr, hr)
                reasons += ["different_content"] * values["different_content"]
            values["misplaced"], values["misplaced_pct"] = check_lines_up(lr, hr)
            reasons += ["misplaced"] * values["misplaced"]
            found[name] = (values, reasons)
            checked += 1
            flagged += bool(reasons)
            if len(found) >= 50:
                save()
    finally:
        save()
    return {"pair_id": pair.id, "pair_name": pair.name, "checked": checked, "flagged": flagged, "records": count_records(ws.load_records(pair.name))}


def wanted_variants(cfg: PipelineConfig) -> List[str]:
    return [v for v in cfg.color.variants if v != "HR"] if cfg.color.enable_variants else []


def export_project(
    ws: ProjectWorkspace,
    cfg: PipelineConfig,
    pairs: List[VideoPairSpec],
    export_dir: Path,
    progress_cb: Optional[Callable[[str, float], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> ExportResult:
    """Export the frames recorded as kept for these videos, with the image sets that are switched on now."""
    sources = [ExportSource(p.name, ws.aligned_dir(p.name), ws.kept_records(p.name)) for p in pairs]
    return export_dataset(sources, export_dir, cfg.curation, cfg.color, progress_cb=progress_cb, cancel_check=cancel_check)


# ============================================================================
# VISUAL INSPECTION RENDERERS (SYNC AND REVIEW PAGES)
# ============================================================================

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
    sync_data = ws.load_sync(pair, cfg)
    if not sync_data:
        return None
    key = (
        str(ws.root),
        pair.id,
        sync_data.get("updated"),
        # Any setting that changes what the preview shows
        json.dumps([x.model_dump() for x in (cfg.preprocess, cfg.sampling, cfg.align)], sort_keys=True),
        round(float(t_lr), 3),
        bool(exact_match),
        bool(apply_align),
    )
    with _SYNC_PREVIEW_LOCK:
        cached = _SYNC_PREVIEW_CACHE.get(key)
        if cached is not None:
            _SYNC_PREVIEW_CACHE.move_to_end(key)
            return cached

    sol, lr_info, hr_info, lr_tf, hr_tf = _transforms(sync_data, cfg)

    t_lr_act, lf = grab_frame_at(lr_info.path, t_lr, transform=lr_tf)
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
        t_hr_act, hf = grab_frame_at(hr_info.path, t_hr_pred, transform=hr_tf)
        if hf is None:
            return None
        t_hr_used = t_hr_act if t_hr_act is not None else t_hr_pred
        match_meta["t_hr_matched"] = round(t_hr_used, 3)

    if apply_align:
        grid = (sync_data.get("distortion") or {}).get("grid") if cfg.align.correct_distortion else None
        al = align_pair(lf, hf, cfg.align, Distortion.from_dict(grid))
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
    base = ws.frame_dir(pair_name, filename)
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
        scale = max(1, round(hr.shape[1] / max(1, lr.shape[1])))
        _, over = evaluate_pair_qc(lr, hr, scale, qcfg, want_overlay=True)
        return encode_jpeg_bytes(over if over is not None else lr, 90)
    return encode_jpeg_bytes(lr, 92)
