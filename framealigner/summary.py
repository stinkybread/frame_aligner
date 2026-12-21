"""
Project covers, cached tiny frame thumbnails, and visual/markdown run summaries.

Everything renders with OpenCV + numpy (zero extra dependencies):
  - _cache/thumbs/<pair>/<frame>.jpg  ~240px JPEG thumbnails for the live 48-tile mosaic
  - cover.jpg                          project shelf cover (top-ranked export, sharpest kept, or user-chosen)
  - summary.png & summary.md           latest run summary card (plus history under summaries/)
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

from .utils import encode_jpeg_bytes, imread_bgr, write_json
from .workspace import ProjectWorkspace

THUMB_WIDTH = 240
COVER_WIDTH = 640
COVER_HEIGHT = 360


def _safe_dir_name(name: str) -> str:
    safe = "".join(c if (c.isalnum() or c in "._- ") else "_" for c in name).strip()
    return safe if safe.strip(". ") else "pair"


# ============================================================================
# CACHED TINY THUMBNAILS (LIVE 48-TILE MOSAIC)
# ============================================================================

def thumb_cache_path(ws: ProjectWorkspace, pair_name: str, filename: str) -> Path:
    return ws.cache_dir / "thumbs" / _safe_dir_name(pair_name) / f"{Path(filename).stem}.jpg"


def write_frame_thumb(ws: ProjectWorkspace, pair_name: str, filename: str, img_bgr: np.ndarray) -> Optional[Path]:
    """Write a ~240px JPEG thumbnail for fast mosaic display."""
    if img_bgr is None or img_bgr.size == 0:
        return None
    h, w = img_bgr.shape[:2]
    if w > THUMB_WIDTH:
        nh = max(1, int(round(h * THUMB_WIDTH / w)))
        small = cv2.resize(img_bgr, (THUMB_WIDTH, nh), interpolation=cv2.INTER_AREA)
    else:
        small = img_bgr
    jpg = encode_jpeg_bytes(small, quality=78)
    dst = thumb_cache_path(ws, pair_name, filename)
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(jpg)
        return dst
    except OSError:
        return None


def get_or_build_thumb(ws: ProjectWorkspace, pair_name: str, filename: str) -> Optional[bytes]:
    """Return cached tiny JPEG thumbnail, building it lazily if missing."""
    cached = thumb_cache_path(ws, pair_name, filename)
    if cached.is_file():
        try:
            return cached.read_bytes()
        except OSError:
            pass
    base = ws.frame_dir(pair_name, filename)
    for side in ("HR", "LR"):
        p = base / side / filename
        if p.is_file():
            img = imread_bgr(p)
            if img is not None:
                write_frame_thumb(ws, pair_name, filename, img)
                if cached.is_file():
                    try:
                        return cached.read_bytes()
                    except OSError:
                        pass
                h, w = img.shape[:2]
                if w > THUMB_WIDTH:
                    img = cv2.resize(img, (THUMB_WIDTH, max(1, int(round(h * THUMB_WIDTH / w)))), interpolation=cv2.INTER_AREA)
                return encode_jpeg_bytes(img, quality=78)
    return None


# ============================================================================
# PROJECT COVERS (cover.jpg)
# ============================================================================

def _cover_meta_path(ws: ProjectWorkspace) -> Path:
    return ws.cache_dir / "cover_meta.json"


def _read_cover_meta(ws: ProjectWorkspace) -> dict:
    try:
        with open(_cover_meta_path(ws), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _crop_to_aspect(img: np.ndarray, out_w: int, out_h: int) -> np.ndarray:
    h, w = img.shape[:2]
    target_ar = out_w / float(out_h)
    cur_ar = w / float(max(1, h))
    if cur_ar > target_ar:
        nw = max(1, int(round(h * target_ar)))
        x0 = (w - nw) // 2
        cropped = img[:, x0:x0 + nw]
    else:
        nh = max(1, int(round(w / target_ar)))
        y0 = (h - nh) // 2
        cropped = img[y0:y0 + nh, :]
    return cv2.resize(cropped, (out_w, out_h), interpolation=cv2.INTER_AREA)


def set_project_cover(
    ws: ProjectWorkspace,
    pair_name: str,
    filename: str,
    manual: bool = True,
) -> Path:
    """Save a crisp 640x360 cover.jpg in the project root from an aligned frame."""
    base = ws.frame_dir(pair_name, filename)
    src = base / "HR" / filename
    if not src.is_file():
        src = base / "LR" / filename
    img = imread_bgr(src) if src.is_file() else None
    if img is None:
        raise FileNotFoundError(f"Could not find {filename} in {pair_name}.")
    cover_img = _crop_to_aspect(img, COVER_WIDTH, COVER_HEIGHT)
    dst = ws.root / "cover.jpg"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(encode_jpeg_bytes(cover_img, quality=88))
    write_json(_cover_meta_path(ws), {
        "pair_name": pair_name,
        "filename": filename,
        "manual": bool(manual),
        "updated": time.time(),
    })
    return dst


def _sharpness_score(path: Path) -> float:
    img = imread_bgr(path)
    if img is None:
        return -1.0
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    if gray.shape[1] > 480:
        sc = 480.0 / gray.shape[1]
        gray = cv2.resize(gray, (480, max(1, int(round(gray.shape[0] * sc)))), interpolation=cv2.INTER_AREA)
    return float(np.mean(np.abs(cv2.Laplacian(gray, cv2.CV_32F))))


def pick_best_frame(ws: ProjectWorkspace, preferred: Optional[Tuple[str, str]] = None) -> Optional[Tuple[str, str]]:
    """
    Pick the best representative kept frame in a project:
      1. `preferred` (e.g. top-ranked exported frame) if it exists
      2. Sharpest frame among up to 24 evenly spread kept frames
    """
    if preferred:
        pn, fn = preferred
        if (ws.aligned_dir(pn) / "HR" / fn).is_file():
            return pn, fn
    cfg = ws.load_config()
    if cfg is None:
        return None
    candidates: List[Tuple[str, str, Path]] = []
    for p in cfg.pairs:
        kept = ws.kept_records(p.name)
        hr_dir = ws.aligned_dir(p.name) / "HR"
        for fn in kept:
            hp = hr_dir / fn
            if hp.is_file():
                candidates.append((p.name, fn, hp))
    if not candidates:
        return None
    if len(candidates) > 24:
        idxs = np.linspace(0, len(candidates) - 1, 24, dtype=int)
        sample = [candidates[int(i)] for i in idxs]
    else:
        sample = candidates
    best = max(sample, key=lambda c: _sharpness_score(c[2]))
    return best[0], best[1]


def auto_update_cover(
    ws: ProjectWorkspace,
    preferred: Optional[Tuple[str, str]] = None,
    from_export: bool = False,
) -> Optional[Path]:
    """
    Update cover.jpg automatically unless the user chose one manually.
    After export, updates to the top-ranked frame; after align, sets if no export/manual cover exists.
    """
    meta = _read_cover_meta(ws)
    if meta.get("manual") and (ws.root / "cover.jpg").is_file():
        return ws.root / "cover.jpg"
    if not from_export and meta.get("from_export") and (ws.root / "cover.jpg").is_file():
        return ws.root / "cover.jpg"
    picked = pick_best_frame(ws, preferred=preferred)
    if not picked:
        return None
    dst = set_project_cover(ws, picked[0], picked[1], manual=False)
    meta = _read_cover_meta(ws)
    meta["from_export"] = bool(from_export)
    write_json(_cover_meta_path(ws), meta)
    return dst


# ============================================================================
# RUN SUMMARY (summary.png + summary.md + summaries/<timestamp>.*)
# ============================================================================

def _fmt_duration(sec: float) -> str:
    s = max(0, int(round(sec or 0)))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60}s"
    return f"{s // 3600}h {(s % 3600) // 60}m"


def _fit_box(img: np.ndarray, max_w: int, max_h: int) -> np.ndarray:
    h, w = img.shape[:2]
    sc = min(max_w / float(max(1, w)), max_h / float(max(1, h)))
    nw, nh = max(1, int(round(w * sc))), max(1, int(round(h * sc)))
    interp = cv2.INTER_AREA if sc < 1.0 else cv2.INTER_CUBIC
    return cv2.resize(img, (nw, nh), interpolation=interp)


def _render_summary_png(info: dict, best_lr: Optional[np.ndarray], best_hr: Optional[np.ndarray]) -> np.ndarray:
    """Render a crisp 1200x680 summary card with stats and an LR vs HR showcase."""
    W, H = 1200, 680
    canvas = np.full((H, W, 3), (32, 24, 28), dtype=np.uint8)  # deep neutral-dark BGR

    # Subtle header band
    cv2.rectangle(canvas, (0, 0), (W, 108), (44, 34, 40), -1)
    cv2.line(canvas, (0, 108), (W, 108), (85, 68, 78), 1)

    font = cv2.FONT_HERSHEY_SIMPLEX
    title = str(info.get("project_name") or "FrameAligner")[:48]
    subtitle = f"{info.get('job_label', 'Run')}  |  {info.get('finished_str', '')}"
    cv2.putText(canvas, title, (36, 54), font, 1.15, (245, 240, 244), 2, cv2.LINE_AA)
    cv2.putText(canvas, subtitle, (36, 86), font, 0.56, (186, 174, 182), 1, cv2.LINE_AA)

    # Status pill on top right
    failed_n = len(info.get("failed") or [])
    pill_text = "DONE" if not failed_n else f"{failed_n} FAILED"
    pill_bg = (58, 130, 68) if not failed_n else (48, 72, 182)
    cv2.rectangle(canvas, (W - 210, 32), (W - 36, 76), pill_bg, -1)
    cv2.putText(canvas, pill_text, (W - 190, 62), font, 0.65, (255, 255, 255), 2, cv2.LINE_AA)

    # Stats row (5 boxes)
    stats = [
        ("VIDEOS", f"{info.get('videos_done', 0)}/{info.get('videos_total', 0)}"),
        ("KEPT", f"{info.get('kept', 0):,}"),
        ("QUARANTINED", f"{info.get('quarantined', 0):,}"),
        ("TILES" if info.get("tiles") else "EXPORTED", f"{info.get('tiles') or info.get('exported') or 0:,}"),
        ("TIME", _fmt_duration(info.get("elapsed_sec", 0))),
    ]
    if info.get("ai_pass_rate") is not None:
        stats[3] = ("AI PASS", f"{round(info['ai_pass_rate'] * 100)}%")

    bw = (W - 72 - 4 * 14) // 5
    for idx, (lbl, val) in enumerate(stats):
        x0 = 36 + idx * (bw + 14)
        y0 = 128
        cv2.rectangle(canvas, (x0, y0), (x0 + bw, y0 + 88), (46, 38, 44), -1)
        cv2.rectangle(canvas, (x0, y0), (x0 + bw, y0 + 88), (74, 62, 70), 1)
        cv2.putText(canvas, lbl, (x0 + 16, y0 + 28), font, 0.45, (175, 165, 172), 1, cv2.LINE_AA)
        cv2.putText(canvas, val, (x0 + 16, y0 + 68), font, 0.92, (248, 245, 248), 2, cv2.LINE_AA)

    # Before / After frame area
    area_y0, area_y1 = 238, 636
    panel_w = (W - 72 - 16) // 2
    panel_h = area_y1 - area_y0

    for side_idx, (label, img) in enumerate((("LR (Source)", best_lr), ("HR (Aligned Target)", best_hr))):
        px0 = 36 + side_idx * (panel_w + 16)
        cv2.rectangle(canvas, (px0, area_y0), (px0 + panel_w, area_y1), (22, 22, 22), -1)
        cv2.rectangle(canvas, (px0, area_y0), (px0 + panel_w, area_y1), (70, 62, 68), 1)
        if img is not None:
            fitted = _fit_box(img, panel_w - 8, panel_h - 40)
            fh, fw = fitted.shape[:2]
            ox = px0 + (panel_w - fw) // 2
            oy = area_y0 + 34 + (panel_h - 40 - fh) // 2
            canvas[oy:oy + fh, ox:ox + fw] = fitted
        else:
            cv2.putText(canvas, "No preview frame", (px0 + 160, area_y0 + panel_h // 2), font, 0.65, (140, 140, 140), 1, cv2.LINE_AA)
        cv2.putText(canvas, label, (px0 + 14, area_y0 + 24), font, 0.52, (215, 210, 214), 1, cv2.LINE_AA)

    footer = f"FrameAligner  |  Best frame: {info.get('best_frame') or 'n/a'}"
    if info.get("cross_video_dupes_removed"):
        footer += f"  |  Cross-episode dupes skipped: {info['cross_video_dupes_removed']}"
    cv2.putText(canvas, footer[:110], (36, H - 14), font, 0.45, (150, 142, 148), 1, cv2.LINE_AA)
    return canvas


def _render_summary_md(info: dict) -> str:
    lines = [
        f"# {info.get('project_name', 'Project')} — {info.get('job_label', 'Run')} Summary",
        "",
        f"- **Finished:** {info.get('finished_str', '')}",
        f"- **Duration:** {_fmt_duration(info.get('elapsed_sec', 0))}",
        f"- **Videos completed:** {info.get('videos_done', 0)} of {info.get('videos_total', 0)}",
        f"- **Frames kept:** {info.get('kept', 0):,}",
        f"- **Frames quarantined:** {info.get('quarantined', 0):,}",
    ]
    if info.get("exported") is not None:
        lines.append(f"- **Pairs exported:** {info['exported']:,}")
    if info.get("tiles"):
        lines.append(f"- **Tiles created:** {info['tiles']:,}")
    if info.get("cross_video_dupes_removed"):
        lines.append(f"- **Cross-episode duplicates removed at export:** {info['cross_video_dupes_removed']:,}")
    if info.get("ai_pass_rate") is not None:
        lines.append(f"- **AI visual check pass rate:** {round(info['ai_pass_rate'] * 100, 1)}% ({info.get('ai_flagged', 0)} flagged of {info.get('ai_checked', 0)} checked)")
    if info.get("best_frame"):
        lines.append(f"- **Showcase frame:** `{info['best_frame']}`")
    if info.get("export_dir"):
        lines.append(f"- **Export folder:** `{info['export_dir']}`")
    failed = info.get("failed") or []
    if failed:
        lines.extend(["", "## Skipped / Failed Videos", ""])
        for f in failed:
            if isinstance(f, dict):
                lines.append(f"- **{f.get('name', '?')}**: {f.get('error', 'failed')}")
            else:
                lines.append(f"- {f}")
    lines.append("")
    return "\n".join(lines)


def write_run_summary(
    ws: ProjectWorkspace,
    job_type: str,
    result: Optional[dict],
    elapsed_sec: float = 0.0,
    preferred_frame: Optional[Tuple[str, str]] = None,
) -> dict:
    """
    Generate summary.png, summary.md, and timestamped copies in summaries/.
    Also refreshes the project cover automatically.
    """
    cfg = ws.load_config()
    project_name = (cfg.project_name if cfg else ws.root.name) or ws.root.name
    res = result if isinstance(result, dict) else {}

    labels = {
        "pipeline": "Full pipeline",
        "align": "Align only",
        "export": "Export",
        "ai_check": "AI visual check",
    }
    pairs = res.get("pairs") or []
    failed = res.get("failed") or []
    exp = res.get("export") if "export" in res else (res if "kept_after_ranking" in res else None)

    kept = sum((p.get("records") or p.get("counts") or {}).get("kept", 0) for p in pairs)
    quarantined = sum((p.get("records") or p.get("counts") or {}).get("quarantined", 0) for p in pairs)
    if not pairs and cfg:
        for p in cfg.pairs:
            recs = ws.load_records(p.name)
            kept += sum(1 for r in recs if r.get("status") == "kept")
            quarantined += sum(1 for r in recs if r.get("status") == "quarantined")

    videos_done = len(pairs) if pairs else (len([p for p in cfg.pairs if p.enabled]) if cfg else 0)
    videos_total = videos_done + len(failed)

    # Check if an AI check report exists in the project
    ai_pass_rate = None
    ai_checked = 0
    ai_flagged = 0
    if job_type == "ai_check" and res.get("checked"):
        ai_checked = int(res.get("checked") or 0)
        ai_flagged = int(res.get("flagged") or 0)
        ai_pass_rate = (ai_checked - ai_flagged) / max(1, ai_checked)
    else:
        ai_path = ws.root / "ai_check.json"
        if ai_path.is_file():
            try:
                ai_data = json.loads(ai_path.read_text(encoding="utf-8"))
                if ai_data.get("checked"):
                    ai_checked = int(ai_data["checked"])
                    ai_flagged = int(ai_data.get("flagged") or 0)
                    ai_pass_rate = (ai_checked - ai_flagged) / max(1, ai_checked)
            except (OSError, ValueError):
                pass

    # If export recorded a top-ranked frame, prefer it for cover & summary
    if preferred_frame is None and isinstance(exp, dict) and exp.get("top_frame"):
        tf = exp["top_frame"]
        if isinstance(tf, dict) and tf.get("pair_name") and tf.get("filename"):
            preferred_frame = (tf["pair_name"], tf["filename"])

    best = pick_best_frame(ws, preferred=preferred_frame)
    best_lr = best_hr = None
    if best:
        bdir = ws.aligned_dir(best[0])
        best_lr = imread_bgr(bdir / "LR" / best[1])
        best_hr = imread_bgr(bdir / "HR" / best[1])
        try:
            auto_update_cover(ws, preferred=best, from_export=bool(exp))
        except Exception:
            pass

    now_dt = datetime.now()
    stamp = now_dt.strftime("%Y-%m-%d_%H-%M-%S")
    info: Dict[str, Any] = {
        "id": f"{stamp}-{job_type}",
        "project_name": project_name,
        "job_type": job_type,
        "job_label": labels.get(job_type, job_type),
        "finished_at": time.time(),
        "finished_str": now_dt.strftime("%Y-%m-%d %H:%M"),
        "elapsed_sec": round(float(elapsed_sec or 0.0), 1),
        "videos_done": videos_done,
        "videos_total": videos_total,
        "failed": failed,
        "kept": kept,
        "quarantined": quarantined,
        "exported": exp.get("kept_after_ranking") if isinstance(exp, dict) else None,
        "tiles": exp.get("tiles_created") if isinstance(exp, dict) else None,
        "cross_video_dupes_removed": exp.get("cross_video_dupes_removed", 0) if isinstance(exp, dict) else 0,
        "export_dir": exp.get("export_dir", "") if isinstance(exp, dict) else "",
        "best_frame": f"{best[0]}/{best[1]}" if best else "",
        "ai_pass_rate": round(ai_pass_rate, 4) if ai_pass_rate is not None else None,
        "ai_checked": ai_checked,
        "ai_flagged": ai_flagged,
        "image_file": f"{stamp}-{job_type}.png",
        "md_file": f"{stamp}-{job_type}.md",
    }

    png_img = _render_summary_png(info, best_lr, best_hr)
    ok_enc, png_buf = cv2.imencode(".png", png_img)
    png_bytes = png_buf.tobytes() if ok_enc else b""
    md_text = _render_summary_md(info)

    hist_dir = ws.root / "summaries"
    hist_dir.mkdir(parents=True, exist_ok=True)
    if png_bytes:
        (hist_dir / info["image_file"]).write_bytes(png_bytes)
        (ws.root / "summary.png").write_bytes(png_bytes)
    (hist_dir / info["md_file"]).write_text(md_text, encoding="utf-8")
    (ws.root / "summary.md").write_text(md_text, encoding="utf-8")

    # Append to history index
    idx_path = hist_dir / "history.json"
    history: List[dict] = []
    if idx_path.is_file():
        try:
            old = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(old, list):
                history = old
        except (OSError, ValueError):
            pass
    history = [info, *history][:30]
    write_json(idx_path, history)
    return info


def load_run_summaries(ws: ProjectWorkspace) -> dict:
    """Return the latest summary plus recent run history for a project."""
    idx_path = ws.root / "summaries" / "history.json"
    history: List[dict] = []
    if idx_path.is_file():
        try:
            data = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                history = data
        except (OSError, ValueError):
            pass
    return {
        "latest": history[0] if history else None,
        "history": history,
        "has_image": (ws.root / "summary.png").is_file(),
    }
