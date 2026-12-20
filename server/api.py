"""
FastAPI REST + WebSocket backend for FrameAligner Local Web Studio.
"""

from __future__ import annotations

import asyncio
import base64
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

import av
import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from framealigner import __version__
from framealigner.color import apply_color_variant
from framealigner.config import ColorConfig, PipelineConfig, get_presets
from framealigner.curation import export_dataset
from framealigner.pipeline import (
    ProjectWorkspace,
    _norm_path_key,
    get_sync_preview_bundle,
    list_known_projects,
    register_recent_project,
    render_aligned_view,
    render_sync_preview,
    run_align_for_pair,
    run_sync_for_pair,
    scan_video_folders,
)
from framealigner.utils import encode_jpeg_bytes, imread_bgr
from framealigner.video import probe_video

from .runner import JobRunner


app = FastAPI(title="FrameAligner Studio API", version=__version__)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

runner = JobRunner()
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


@app.on_event("startup")
async def _on_startup():
    runner.attach_loop(asyncio.get_running_loop())


# ============================================================================
# REQUEST MODELS
# ============================================================================

class PathRequest(BaseModel):
    path: str


class BrowseRequest(BaseModel):
    mode: str = "folder"          # folder | file
    initial_dir: Optional[str] = None
    title: str = "Select Folder"


class ScanFoldersRequest(BaseModel):
    lr_folder: str
    hr_folder: str


class CreateProjectRequest(BaseModel):
    name: str
    base_dir: str
    preset: Optional[str] = "anime_ld_bd"


class DetectSiblingRequest(BaseModel):
    folder: str
    side: str = "lr"  # 'lr' -> look for HR sibling; 'hr' -> look for LR sibling


class ProjectActionRequest(BaseModel):
    config: PipelineConfig
    pair_ids: Optional[List[str]] = None   # None = all enabled pairs


class ExportRequest(BaseModel):
    config: PipelineConfig
    export_dir: str


class QuarantineRequest(BaseModel):
    output_dir: str
    filename: str
    quarantine: bool


class LiveColorPreviewRequest(BaseModel):
    output_dir: str
    pair_name: str
    filename: str
    variant: str = "LR_HRColor"
    color: ColorConfig


# ============================================================================
# SYSTEM & PRESETS
# ============================================================================

@app.get("/api/health")
def health():
    gpu_name = None
    cuda_ok = False
    try:
        import torch
        cuda_ok = bool(torch.cuda.is_available())
        if cuda_ok:
            gpu_name = torch.cuda.get_device_name(0)
    except Exception:
        pass
    return {
        "status": "ok",
        "version": __version__,
        "cuda": cuda_ok,
        "gpu": gpu_name,
        "pyav": av.__version__,
        "opencv": cv2.__version__,
        "job": runner.state,
    }


@app.get("/api/presets")
def presets():
    return get_presets()


@app.post("/api/browse")
def native_browse(req: BrowseRequest):
    """Open native Windows folder/file picker dialog via tkinter."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        init = req.initial_dir if (req.initial_dir and Path(req.initial_dir).exists()) else None
        if req.mode == "file":
            selected = filedialog.askopenfilename(
                title=req.title,
                initialdir=init,
                filetypes=[("Video files", "*.mkv *.mp4 *.avi *.ts *.m2ts *.mpg *.mov *.webm *.vob"), ("All files", "*.*")],
            )
        else:
            selected = filedialog.askdirectory(title=req.title, initialdir=init)
        root.destroy()
        return {"path": selected or ""}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Dialog unavailable: {exc}")


@app.post("/api/open-folder")
def open_folder(req: PathRequest):
    """Show an existing folder in the system file manager. Folders only, never files."""
    p = Path(req.path)
    if not p.is_dir():
        raise HTTPException(status_code=404, detail=f"Folder not found: {req.path}")
    try:
        if sys.platform == "win32":
            os.startfile(str(p))  # noqa: S606 - directory checked above
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(p)])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not open the folder: {exc}")
    return {"ok": True}


@app.post("/api/detect-sibling")
def detect_sibling(req: DetectSiblingRequest):
    """If user picks .../LR, auto-discover sibling .../HR (or vice versa)."""
    p = Path(req.folder)
    if not p.is_dir():
        return {"sibling": ""}
    want = ("HR", "hr", "GT", "gt", "HighRes", "BD", "BluRay") if req.side == "lr" else ("LR", "lr", "LQ", "lq", "LowRes", "LD", "DVD")
    parent = p.parent
    if not parent.is_dir():
        return {"sibling": ""}
    for name in want:
        cand = parent / name
        if cand.is_dir() and _norm_path_key(cand) != _norm_path_key(p):
            return {"sibling": str(cand)}
    return {"sibling": ""}


@app.post("/api/scan-folders")
def scan_folders(req: ScanFoldersRequest):
    lr_p, hr_p = Path(req.lr_folder), Path(req.hr_folder)
    if not lr_p.is_dir():
        raise HTTPException(status_code=400, detail=f"LR folder does not exist: {req.lr_folder}")
    if not hr_p.is_dir():
        raise HTTPException(status_code=400, detail=f"HR folder does not exist: {req.hr_folder}")
    try:
        pairs = scan_video_folders(lr_p, hr_p)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"pairs": [p.model_dump() for p in pairs]}


@app.post("/api/probe-video")
def api_probe_video(req: PathRequest):
    try:
        info = probe_video(req.path, check_interlacing=False)
        return info.to_dict()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ============================================================================
# PROJECT PERSISTENCE & REGISTRY
# ============================================================================

def _build_project_payload(ws: ProjectWorkspace, cfg: PipelineConfig) -> dict:
    sync_map = {}
    records_summary = {}
    for p in cfg.pairs:
        s = ws.load_pair_sync(p)
        if s:
            sync_map[p.id] = s
        recs = ws.load_records(p.name)
        if recs:
            records_summary[p.name] = {
                "total": len(recs),
                "kept": sum(1 for r in recs if r.get("status") == "kept"),
                "quarantined": sum(1 for r in recs if r.get("status") == "quarantined"),
                "failed": sum(1 for r in recs if r.get("status") == "align_failed"),
            }
    return {"config": cfg.model_dump(), "sync": sync_map, "records_summary": records_summary}


@app.get("/api/projects")
def api_list_projects():
    return list_known_projects()


@app.post("/api/projects/create")
def api_create_project(req: CreateProjectRequest):
    clean_name = "".join(c if (c.isalnum() or c in " ._-") else "_" for c in req.name).strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Project name cannot be empty.")
    base = Path(req.base_dir.strip())
    proj_dir = base / clean_name
    ws = ProjectWorkspace(proj_dir)
    if ws.config_path.exists():
        raise HTTPException(status_code=409, detail=f"Project already exists at {proj_dir}. Open it instead or pick a new name.")

    preset_map = get_presets()
    if req.preset and req.preset in preset_map:
        cfg = PipelineConfig.model_validate(preset_map[req.preset]["config"])
    else:
        cfg = PipelineConfig()
    cfg.project_name = clean_name
    cfg.output_dir = str(proj_dir)
    cfg.pairs = []
    ws.save_config(cfg)
    register_recent_project(proj_dir, base_dir=base)
    return _build_project_payload(ws, cfg)


@app.post("/api/project/load")
def load_project(req: PathRequest):
    ws = ProjectWorkspace(req.path)
    cfg = ws.load_config()
    if cfg is None:
        cfg = PipelineConfig(project_name=Path(req.path).name or "Project", output_dir=str(ws.root))
        ws.save_config(cfg)
    register_recent_project(ws.root)
    return _build_project_payload(ws, cfg)


@app.post("/api/project/save")
def save_project(cfg: PipelineConfig):
    if not cfg.output_dir:
        raise HTTPException(status_code=400, detail="output_dir is required")
    ws = ProjectWorkspace(cfg.output_dir)
    ws.save_config(cfg)
    register_recent_project(ws.root)
    return {"ok": True, "path": str(ws.config_path)}


# ============================================================================
# BACKGROUND JOBS (SYNC / RUN / EXPORT / CANCEL)
# ============================================================================

def _validate_targets_before_job(targets):
    for p in targets:
        if not p.lr_path or not p.hr_path:
            raise HTTPException(status_code=400, detail=f"Pair '{p.name}' is missing LR or HR path.")
        if _norm_path_key(p.lr_path) == _norm_path_key(p.hr_path):
            raise HTTPException(
                status_code=400,
                detail=f"Pair '{p.name}' has LR and HR set to the exact same file ({p.lr_path})! Select separate LR and HR folders/files first.",
            )


def _scaled_emit(emit, lo: float, hi: float, prefix: str = ""):
    """Map one step's own 0..1 progress onto the [lo, hi] slice of the whole job."""
    def _emit(event: dict):
        if event.get("type") == "progress":
            frac = min(1.0, max(0.0, float(event.get("progress") or 0.0)))
            event = {
                **event,
                "progress": round(lo + (hi - lo) * frac, 4),
                "message": f"{prefix}{event.get('message', '')}",
            }
        emit(event)
    return _emit


def _sync_targets(ws, targets, cfg, emit, is_cancelled, reuse_cached=False):
    """
    Sync every target in order. A pair that fails is logged and skipped so it
    never stops the rest of the batch. Returns (synced_pairs, failed).
    """
    synced, failed = [], []
    n = len(targets)
    for i, pair in enumerate(targets):
        if is_cancelled():
            break
        tag = f"[{i+1}/{n}]"
        if reuse_cached:
            cached = ws.load_pair_sync(pair)
            if cached and cached.get("solution", {}).get("ok"):
                emit({"type": "log", "message": f"{tag} {pair.name}: already synced, reusing it"})
                synced.append(pair)
                emit({"type": "pair_state", "pair_id": pair.id, "state": "synced"})
                continue

        emit({"type": "log", "message": f"{tag} Analyzing sync for {pair.name}..."})
        emit({"type": "pair_state", "pair_id": pair.id, "state": "syncing"})
        pair_emit = _scaled_emit(emit, i / n, (i + 1) / n, prefix=f"Sync {i+1}/{n} - {pair.name}: ")
        pair_emit({"type": "progress", "pair_id": pair.id, "stage": "sync", "message": "Probing", "progress": 0.0})
        try:
            res = run_sync_for_pair(ws, pair, cfg, emit=pair_emit)
            sol = res["solution"]
            error = None if sol.get("ok") else ((sol.get("messages") or ["no reliable match"])[-1])
            emit({"type": "sync_ready", "pair_id": pair.id, "data": res})
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        if error is None:
            synced.append(pair)
            emit({"type": "pair_state", "pair_id": pair.id, "state": "synced"})
        else:
            emit({"type": "pair_state", "pair_id": pair.id, "state": "failed", "error": error})
            failed.append({"pair_id": pair.id, "name": pair.name, "step": "sync", "error": error})
            emit({"type": "log", "level": "error", "message": f"{tag} Sync failed for {pair.name}, skipping it: {error}"})
    return synced, failed


def _align_targets(ws, targets, cfg, emit, is_cancelled):
    """
    Align every target in order. A video that fails is logged and skipped so it
    never stops the rest of the batch. Returns (summaries, failed).
    """
    summaries, failed = [], []
    n = len(targets)
    for i, pair in enumerate(targets):
        if is_cancelled():
            break
        tag = f"[{i+1}/{n}]"
        emit({"type": "log", "message": f"{tag} Running alignment pipeline on {pair.name}..."})
        emit({"type": "pair_state", "pair_id": pair.id, "state": "aligning"})
        video_emit = _scaled_emit(emit, i / n, (i + 1) / n, prefix=f"Align {i+1}/{n} - ")
        cached = ws.load_pair_sync(pair)
        if cached and cached.get("solution", {}).get("ok"):
            pair_emit = video_emit
        else:
            # This video still needs syncing: give that the first slice so progress never runs backwards
            sync_emit, frame_emit = _scaled_emit(video_emit, 0.0, 0.15), _scaled_emit(video_emit, 0.15, 1.0)

            def pair_emit(event, _sync=sync_emit, _frames=frame_emit):
                (_sync if event.get("stage") == "sync" else _frames)(event)

        video_emit({"type": "progress", "pair_id": pair.id, "stage": "process", "message": pair.name, "progress": 0.0})
        try:
            summary = run_align_for_pair(ws, pair, cfg, cancel_check=is_cancelled, emit=pair_emit)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            failed.append({"pair_id": pair.id, "name": pair.name, "step": "align", "error": error})
            emit({"type": "pair_state", "pair_id": pair.id, "state": "failed", "error": error})
            emit({"type": "log", "level": "error", "message": f"{tag} Alignment failed for {pair.name}, skipping it: {error}"})
            continue
        summaries.append(summary)
        if not is_cancelled():
            emit({"type": "pair_state", "pair_id": pair.id, "state": "done", "counts": summary["counts"]})
        emit({"type": "log", "message": f"{tag} Finished {pair.name}: {summary['counts']}"})
    return summaries, failed


def _failure_text(failed) -> str:
    return "; ".join(f"{f['name']}: {f['error']}" for f in failed)


def _next_export_dir(root: Path) -> Path:
    """First unused EXPORT_DATASET folder, so an automated run never mixes into an older export."""
    cand = root / "EXPORT_DATASET"
    k = 2
    while cand.exists() and (not cand.is_dir() or any(cand.iterdir())):
        cand = root / f"EXPORT_DATASET_{k}"
        k += 1
    return cand


@app.post("/api/jobs/sync")
def start_sync_job(req: ProjectActionRequest):
    cfg = req.config
    if not cfg.output_dir:
        raise HTTPException(status_code=400, detail="output_dir is required")
    project_dir = cfg.output_dir
    ws = ProjectWorkspace(cfg.output_dir)
    ws.save_config(cfg)

    targets = [p for p in cfg.pairs if p.enabled and (req.pair_ids is None or p.id in req.pair_ids)]
    if not targets:
        raise HTTPException(status_code=400, detail="No enabled video pairs selected")
    _validate_targets_before_job(targets)

    def _task(emit, is_cancelled):
        synced, failed = _sync_targets(ws, targets, cfg, emit, is_cancelled)
        return {"output_dir": project_dir, "synced": [p.id for p in synced], "failed": failed}

    if not runner.start("sync", _task, project_dir):
        raise HTTPException(status_code=409, detail="Another job is already running")
    return {"started": True, "job_type": "sync", "count": len(targets)}


@app.post("/api/jobs/run")
def start_pipeline_job(req: ProjectActionRequest):
    cfg = req.config
    if not cfg.output_dir:
        raise HTTPException(status_code=400, detail="output_dir is required")
    project_dir = cfg.output_dir
    ws = ProjectWorkspace(cfg.output_dir)
    ws.save_config(cfg)

    targets = [p for p in cfg.pairs if p.enabled and (req.pair_ids is None or p.id in req.pair_ids)]
    if not targets:
        raise HTTPException(status_code=400, detail="No enabled video pairs selected")
    _validate_targets_before_job(targets)

    def _task(emit, is_cancelled):
        summaries, failed = _align_targets(ws, targets, cfg, emit, is_cancelled)
        if failed and not summaries and not is_cancelled():
            raise RuntimeError("No video could be aligned. " + _failure_text(failed))
        return {"output_dir": project_dir, "pairs": summaries, "failed": failed}

    if not runner.start("align", _task, project_dir):
        raise HTTPException(status_code=409, detail="Another job is already running")
    return {"started": True, "job_type": "align", "count": len(targets)}


@app.post("/api/jobs/pipeline")
def start_full_pipeline_job(req: ProjectActionRequest):
    """One-click run: sync -> align & QC -> curated export, using the project's settings."""
    cfg = req.config
    if not cfg.output_dir:
        raise HTTPException(status_code=400, detail="output_dir is required")
    project_dir = cfg.output_dir
    ws = ProjectWorkspace(cfg.output_dir)
    ws.save_config(cfg)

    targets = [p for p in cfg.pairs if p.enabled and (req.pair_ids is None or p.id in req.pair_ids)]
    if not targets:
        raise HTTPException(status_code=400, detail="No enabled video pairs selected")
    _validate_targets_before_job(targets)

    # Share of the overall progress bar given to each step
    sync_end, align_end = 0.15, 0.90

    def _task(emit, is_cancelled):
        result = {"output_dir": project_dir, "pairs": [], "failed": [], "export": None}

        # 1. Sync (pairs that already have a good sync are reused)
        emit({"type": "log", "message": f"Step 1/3: syncing {len(targets)} video(s)"})
        synced, failed = _sync_targets(
            ws, targets, cfg, _scaled_emit(emit, 0.0, sync_end, "Step 1/3 - "), is_cancelled, reuse_cached=True,
        )
        result["failed"].extend(failed)
        if is_cancelled():
            return result
        if not synced:
            raise RuntimeError("No video could be synced. " + _failure_text(failed))

        # 2. Align + QC + color variants
        emit({"type": "log", "message": f"Step 2/3: aligning {len(synced)} video(s)"})
        summaries, failed = _align_targets(
            ws, synced, cfg, _scaled_emit(emit, sync_end, align_end, "Step 2/3 - "), is_cancelled,
        )
        result["pairs"] = summaries
        result["failed"].extend(failed)
        if is_cancelled():
            return result
        aligned_dirs = [(x["pair_name"], ws.aligned_dir(x["pair_name"])) for x in summaries if x["counts"]["kept"] > 0]
        if not aligned_dirs:
            raise RuntimeError(
                "Nothing to export: no frames were kept after alignment and QC. " + _failure_text(result["failed"])
            )

        # 3. Curate + export
        export_path = _next_export_dir(ws.root)
        emit({"type": "log", "message": f"Step 3/3: exporting to {export_path}"})
        export_emit = _scaled_emit(emit, align_end, 1.0, "Step 3/3 - ")

        def _pcb(msg: str, frac: float):
            export_emit({"type": "progress", "stage": "export", "message": msg, "progress": frac})

        result["export"] = export_dataset(
            aligned_dirs, export_path, cfg.align.scale, cfg.curation, progress_cb=_pcb,
        ).to_dict()
        return result

    if not runner.start("pipeline", _task, project_dir):
        raise HTTPException(status_code=409, detail="Another job is already running")
    return {"started": True, "job_type": "pipeline", "count": len(targets)}


@app.post("/api/jobs/export")
def start_export_job(req: ExportRequest):
    cfg = req.config
    if not cfg.output_dir:
        raise HTTPException(status_code=400, detail="output_dir is required")
    project_dir = cfg.output_dir
    ws = ProjectWorkspace(cfg.output_dir)
    ws.save_config(cfg)

    export_path = Path(req.export_dir)
    aligned_dirs = []
    for p in cfg.pairs:
        if p.enabled:
            ad = ws.aligned_dir(p.name)
            if (ad / "LR").is_dir() and any((ad / "LR").glob("*.png")):
                aligned_dirs.append((p.name, ad))

    if not aligned_dirs:
        raise HTTPException(status_code=400, detail="No aligned pairs ready to export")

    def _task(emit, is_cancelled):
        def _pcb(msg: str, frac: float):
            emit({"type": "progress", "stage": "export", "message": msg, "progress": round(frac, 3)})
        res = export_dataset(aligned_dirs, export_path, cfg.align.scale, cfg.curation, progress_cb=_pcb)
        return res.to_dict()

    if not runner.start("export", _task, project_dir):
        raise HTTPException(status_code=409, detail="Another job is already running")
    return {"started": True, "job_type": "export"}


@app.post("/api/jobs/cancel")
def cancel_job():
    return {"cancelled": runner.cancel()}


# ============================================================================
# INSPECTION, PREVIEWS & QUARANTINE REVIEW
# ============================================================================

@app.get("/api/sync/{pair_id}")
def get_sync(pair_id: str, output_dir: str = Query(...)):
    ws = ProjectWorkspace(output_dir)
    data = ws.load_sync(pair_id)
    if not data:
        raise HTTPException(status_code=404, detail="Sync not found for pair")
    return data


@app.get("/api/preview/sync-meta")
def preview_sync_meta(
    output_dir: str = Query(...),
    pair_id: str = Query(...),
    t_lr: float = Query(...),
    exact_match: bool = Query(True),
    apply_align: bool = Query(False),
):
    ws = ProjectWorkspace(output_dir)
    cfg = ws.load_config()
    if cfg is None:
        raise HTTPException(status_code=404, detail="Project not found")
    pair = next((p for p in cfg.pairs if p.id == pair_id), None)
    if pair is None:
        raise HTTPException(status_code=404, detail="Pair not found")
    bundle = get_sync_preview_bundle(ws, pair, cfg, t_lr, exact_match=exact_match, apply_align=apply_align)
    if not bundle:
        raise HTTPException(status_code=404, detail="Could not resolve sync preview")
    return bundle["meta"]


@app.get("/api/preview/sync")
def preview_sync(
    output_dir: str = Query(...),
    pair_id: str = Query(...),
    t_lr: float = Query(...),
    mode: str = Query("side_by_side"),
    exact_match: bool = Query(True),
    apply_align: bool = Query(False),
):
    ws = ProjectWorkspace(output_dir)
    cfg = ws.load_config()
    if cfg is None:
        raise HTTPException(status_code=404, detail="Project not found")
    pair = next((p for p in cfg.pairs if p.id == pair_id), None)
    if pair is None:
        raise HTTPException(status_code=404, detail="Pair not found")
    jpg = render_sync_preview(ws, pair, cfg, t_lr, mode=mode, exact_match=exact_match, apply_align=apply_align)
    if not jpg:
        raise HTTPException(status_code=404, detail="Could not render frame preview")
    return Response(content=jpg, media_type="image/jpeg")


@app.get("/api/pairs/{pair_name}/records")
def get_pair_records(pair_name: str, output_dir: str = Query(...)):
    ws = ProjectWorkspace(output_dir)
    return {"pair_name": pair_name, "records": ws.load_records(pair_name)}


@app.get("/api/preview/aligned")
def preview_aligned(
    output_dir: str = Query(...),
    pair_name: str = Query(...),
    filename: str = Query(...),
    view: str = Query("lr"),
    w: int = Query(0, ge=0, le=1920),   # optional thumbnail width
):
    ws = ProjectWorkspace(output_dir)
    cfg = ws.load_config()
    jpg = render_aligned_view(ws, pair_name, filename, view=view, cfg=cfg)
    if not jpg:
        raise HTTPException(status_code=404, detail="Frame preview not found")
    if w:
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        if img is not None and img.shape[1] > w:
            h = max(1, round(img.shape[0] * w / img.shape[1]))
            jpg = encode_jpeg_bytes(cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA), 82)
    return Response(content=jpg, media_type="image/jpeg")


@app.post("/api/preview/color-live")
def preview_color_live(req: LiveColorPreviewRequest):
    """Compute live color variant preview + residual delta report without mutating files."""
    ws = ProjectWorkspace(req.output_dir)
    base = ws.aligned_dir(req.pair_name)
    if not (base / "LR" / req.filename).exists():
        base = ws.quarantine_dir(req.pair_name)
    lr = imread_bgr(base / "LR" / req.filename)
    hr = imread_bgr(base / "HR" / req.filename)
    if lr is None or hr is None:
        raise HTTPException(status_code=404, detail="Aligned pair not found")
    out_img, rep = apply_color_variant(lr, hr, req.variant, req.color)
    # Cap preview longest side to 960px for instant transport
    h, w = out_img.shape[:2]
    if max(h, w) > 960:
        sc = 960.0 / max(h, w)
        out_img = cv2.resize(out_img, (int(round(w * sc)), int(round(h * sc))), interpolation=cv2.INTER_AREA)
    b64 = base64.b64encode(encode_jpeg_bytes(out_img, 90)).decode("ascii")
    return {"report": rep.to_dict(), "image_data_url": f"data:image/jpeg;base64,{b64}"}


@app.post("/api/pairs/{pair_name}/quarantine")
def toggle_quarantine(pair_name: str, req: QuarantineRequest):
    ws = ProjectWorkspace(req.output_dir)
    ok = ws.move_pair_status(pair_name, req.filename, to_quarantine=req.quarantine)
    return {"ok": ok, "status": "quarantined" if req.quarantine else "kept"}


@app.post("/api/pairs/{pair_name}/restore-all")
def restore_all(pair_name: str, req: PathRequest):
    ws = ProjectWorkspace(req.path)
    n = ws.restore_all_quarantined(pair_name)
    return {"restored": n}


# ============================================================================
# WEBSOCKET LIVE STREAM
# ============================================================================

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await runner.connect(ws)
    try:
        while True:
            # Keep alive; ignore client pings/messages
            await ws.receive_text()
    except WebSocketDisconnect:
        runner.disconnect(ws)
    except Exception:
        runner.disconnect(ws)


# ============================================================================
# SERVE BUILT REACT FRONTEND (SPA)
# ============================================================================

if WEB_DIST.is_dir():
    assets_dir = WEB_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API route not found")
        candidate = WEB_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(WEB_DIST / "index.html"))
