"""
FastAPI REST + WebSocket backend for FrameAligner Local Web Studio.
"""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import logging
import mimetypes
import os
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, List, Literal, Optional

import av
import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from framealigner import __version__
from framealigner.aicheck import (
    load_ai_report,
    load_ai_settings,
    resolve_ai_item,
    run_ai_check_for_project,
    save_ai_settings,
    test_ai_connection,
)
from framealigner.color import apply_color_variant
from framealigner.config import ColorConfig, PipelineConfig
from framealigner.presets import (
    delete_user_preset,
    export_preset_payload,
    import_preset_payload,
    list_all_presets,
    rename_user_preset,
    save_user_preset,
)
from framealigner.repeats import detect_repeated_sections, load_repeats, toggle_repeat_band
from framealigner.summary import (
    get_or_build_thumb,
    load_run_summaries,
    set_project_cover,
)
from framealigner.curation import free_export_dir
from framealigner.pipeline import (
    export_project,
    get_sync_preview_bundle,
    recheck_pair,
    render_aligned_view,
    render_sync_preview,
    run_align_for_pair,
    run_sync_for_pair,
)
from framealigner.utils import JobCancelled, encode_jpeg_bytes, imread_bgr
from framealigner.video import probe_video
from framealigner.workspace import (
    ProjectFileError,
    ProjectWorkspace,
    count_records,
    delete_project_files,
    describe_project_files,
    forget_project,
    is_plain_name,
    list_known_projects,
    norm_path_key,
    register_recent_project,
    scan_video_folders,
)

from .access import LocalOnly, extract_remote_token, is_loopback_client
from .jobqueue import JobQueue
from .messengers import detect_telegram_chat, send_discord, send_telegram
from .qr import qr_svg
from .remote import PAIR_COOKIE, detect_lan_ip, remote_manager
from .runner import JobRunner


runner = JobRunner()
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"

# Windows takes file types from its registry, where another program can have set .js to plain text.
# Browsers refuse to run a module script sent as plain text, and the page stays blank.
mimetypes.init()
for _ext, _mime in (
    (".js", "application/javascript"), (".mjs", "application/javascript"), (".css", "text/css"),
    (".svg", "image/svg+xml"), (".woff2", "font/woff2"),
):
    mimetypes.add_type(_mime, _ext)


@asynccontextmanager
async def _lifespan(_app):
    runner.attach_loop(asyncio.get_running_loop())
    if not getattr(queue, "_ticking", False):
        queue._ticking = True
        threading.Thread(target=queue.tick_forever, daemon=True, name="queue-tick").start()
    yield


app = FastAPI(title="FrameAligner Studio API", version=__version__, lifespan=_lifespan)
app.add_middleware(LocalOnly)
log = logging.getLogger("framealigner")


@app.exception_handler(ProjectFileError)
def _project_file_error(_request, exc: ProjectFileError):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(Exception)
def _unexpected_error(_request, exc: Exception):
    log.exception("Request failed", exc_info=exc)
    return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, status_code=500)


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


class DeleteProjectRequest(BaseModel):
    path: str
    delete_files: bool = False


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
    variant: Literal["LR_HRColor", "HR_LRColor"] = "LR_HRColor"
    color: ColorConfig


class SavePresetRequest(BaseModel):
    name: str
    config: dict
    description: str = ""
    key: Optional[str] = None


class RenamePresetRequest(BaseModel):
    key: str
    name: str
    description: Optional[str] = None


class DeletePresetRequest(BaseModel):
    key: str


class ImportPresetRequest(BaseModel):
    payload: dict
    name: Optional[str] = None


class SetCoverRequest(BaseModel):
    output_dir: str
    pair_name: str
    filename: str


class RemotePairRequest(BaseModel):
    code: str
    device_name: str = "Phone"


class RemoteSettingsRequest(BaseModel):
    allow_remote: Optional[bool] = None
    discord_webhook: Optional[str] = None
    discord_enabled: Optional[bool] = None
    telegram_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    telegram_enabled: Optional[bool] = None


class TelegramDetectRequest(BaseModel):
    token: str


class ToggleRepeatRequest(BaseModel):
    output_dir: str
    band_id: str
    skip: bool


class AiSettingsRequest(BaseModel):
    provider: Optional[Literal["ollama", "openai_compat"]] = None
    endpoint: Optional[str] = None
    model: Optional[str] = None
    sample_fraction: Optional[float] = None
    min_per_video: Optional[int] = None
    max_per_video: Optional[int] = None
    timeout_sec: Optional[int] = None


class AiResolveRequest(BaseModel):
    output_dir: str
    pair_name: str
    filename: str
    action: Literal["quarantine", "dismiss"]


# ============================================================================
# SYSTEM & PRESETS
# ============================================================================

@app.get("/api/health")
def health():
    cuda_ok = False
    try:
        import torch
        cuda_ok = bool(torch.cuda.is_available())
    except Exception:
        pass
    return {
        "status": "ok",
        "version": __version__,
        "cuda": cuda_ok,
        "raft": cuda_ok and importlib.util.find_spec("torchvision") is not None,
        "pyav": av.__version__,
        "opencv": cv2.__version__,
        "job": runner.state,
    }


@app.get("/api/presets")
def presets():
    return list_all_presets()


@app.post("/api/presets/save")
def api_save_preset(req: SavePresetRequest):
    try:
        key, entry = save_user_preset(req.name, req.config, req.description, key=req.key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"key": key, "preset": entry, "presets": list_all_presets()}


@app.post("/api/presets/rename")
def api_rename_preset(req: RenamePresetRequest):
    try:
        entry = rename_user_preset(req.key, req.name, req.description)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"preset": entry, "presets": list_all_presets()}


@app.post("/api/presets/delete")
def api_delete_preset(req: DeletePresetRequest):
    try:
        deleted = delete_user_preset(req.key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not deleted:
        raise HTTPException(status_code=404, detail="That preset isn't there any more.")
    return {"ok": True, "presets": list_all_presets()}


@app.get("/api/presets/export")
def api_export_preset(key: str = Query(...)):
    try:
        return export_preset_payload(key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/presets/import")
def api_import_preset(req: ImportPresetRequest):
    try:
        key, entry = import_preset_payload(req.payload, name_override=req.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"key": key, "preset": entry, "presets": list_all_presets()}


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
        if cand.is_dir() and norm_path_key(cand) != norm_path_key(p):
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
        pairs, unmatched = scan_video_folders(lr_p, hr_p)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"pairs": [p.model_dump() for p in pairs], "unmatched": unmatched}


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

def _open(output_dir: str) -> tuple[ProjectWorkspace, PipelineConfig]:
    """The project at this path. Never creates anything; 404 if there is none."""
    ws = ProjectWorkspace(output_dir)
    cfg = ws.load_config() if output_dir.strip() else None
    if cfg is None:
        raise HTTPException(status_code=404, detail=f"There is no FrameAligner project in {output_dir or 'that folder'}.")
    cfg.output_dir = str(ws.root)
    return ws, cfg


def _find_pair(cfg: PipelineConfig, pair_id: str):
    pair = next((p for p in cfg.pairs if p.id == pair_id), None)
    if pair is None:
        raise HTTPException(status_code=404, detail="That video isn't in the project any more.")
    return pair


def _check_frame_name(filename: str) -> None:
    if not is_plain_name(filename):
        raise HTTPException(status_code=400, detail="That isn't a valid frame name.")


def _sync_map(ws: ProjectWorkspace, cfg: PipelineConfig) -> dict:
    found = ((p.id, ws.load_sync(p, cfg)) for p in cfg.pairs)
    return {pid: data for pid, data in found if data}


def _build_project_payload(ws: ProjectWorkspace, cfg: PipelineConfig, notice: str = "") -> dict:
    summary = {}
    for p in cfg.pairs:
        recs = ws.load_records(p.name)
        if recs:
            summary[p.name] = count_records(recs)
    return {"config": cfg.model_dump(), "sync": _sync_map(ws, cfg), "records_summary": summary, "repeats": load_repeats(ws), "notice": notice}


@app.get("/api/projects")
def api_list_projects():
    return list_known_projects()


@app.post("/api/projects/create")
def api_create_project(req: CreateProjectRequest):
    clean_name = "".join(c if (c.isalnum() or c in " ._-") else "_" for c in req.name).strip()
    if not clean_name.strip(". "):
        raise HTTPException(status_code=400, detail="Project name cannot be empty.")
    if not req.base_dir.strip():
        raise HTTPException(status_code=400, detail="Choose where to save the project.")
    base = Path(req.base_dir.strip())
    proj_dir = base / clean_name
    ws = ProjectWorkspace(proj_dir)
    if ws.exists():
        raise HTTPException(status_code=409, detail=f"Project already exists at {proj_dir}. Open it instead or pick a new name.")

    preset_map = list_all_presets()
    if req.preset and req.preset in preset_map:
        cfg = PipelineConfig.model_validate(preset_map[req.preset]["config"])
    else:
        cfg = PipelineConfig()
    cfg.project_name = clean_name
    cfg.pairs = []
    try:
        ws.save_config(cfg)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Could not create {proj_dir}: {exc.strerror or exc}")
    register_recent_project(proj_dir, base_dir=base)
    return _build_project_payload(ws, cfg)


@app.get("/api/projects/files")
def api_project_files(path: str = Query(...)):
    """What "delete files" would delete, for the confirmation."""
    if not path.strip() or not ProjectWorkspace(path).exists():
        raise HTTPException(status_code=404, detail="This project's folder isn't there any more.")
    return describe_project_files(path)


@app.post("/api/projects/delete")
def api_delete_project(req: DeleteProjectRequest):
    """Take a project off the list and, only if asked, delete what the app made in its folder."""
    if not req.path.strip():
        raise HTTPException(status_code=400, detail="No project was given.")
    if runner.is_running() and norm_path_key(runner.state["output_dir"]) == norm_path_key(req.path):
        raise HTTPException(status_code=409, detail="This project is being worked on. Stop the run first.")
    folder_gone = False
    if req.delete_files:
        try:
            folder_gone = delete_project_files(req.path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except OSError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"Not everything could be deleted: {exc.filename or exc}. Close any program that has it open, then delete the project again.",
            )
    forget_project(req.path)
    queue.forget_project(req.path)
    return {"ok": True, "folder_gone": folder_gone}


@app.post("/api/project/load")
def load_project(req: PathRequest):
    if not ProjectWorkspace(req.path).exists():
        raise HTTPException(
            status_code=404,
            detail=f"{req.path} isn't a FrameAligner project. Open a folder that has project.json in it, or create a new project.",
        )
    ws, cfg = _open(req.path)
    notice = ""
    if ws.config_is_damaged():
        notice = "project.json was damaged, so the copy from the save before it was opened. Check that your latest changes are there."
    register_recent_project(ws.root)
    return _build_project_payload(ws, cfg, notice)


@app.post("/api/project/save")
def save_project(cfg: PipelineConfig):
    """Save settings. Returns the syncs that still fit them."""
    ws, _ = _open(cfg.output_dir)
    at = time.time()
    ws.save_config(cfg)
    return {"ok": True, "sync": _sync_map(ws, cfg), "at": at}


# ============================================================================
# BACKGROUND JOBS (SYNC / RUN / EXPORT / CANCEL)
# ============================================================================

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
    never stops the rest of the batch. Returns (synced_pairs, failed, stopped).
    """
    synced, failed = [], []
    n = len(targets)
    for i, pair in enumerate(targets):
        if is_cancelled():
            return synced, failed, True
        tag = f"[{i+1}/{n}]"
        if reuse_cached:
            cached = ws.load_sync(pair, cfg)
            if cached and cached["solution"].get("ok"):
                emit({"type": "log", "message": f"{tag} {pair.name}: already synced, reusing it"})
                synced.append(pair)
                emit({"type": "pair_state", "pair_id": pair.id, "state": "synced"})
                continue

        emit({"type": "log", "message": f"{tag} Analyzing sync for {pair.name}..."})
        emit({"type": "pair_state", "pair_id": pair.id, "pair_name": pair.name, "state": "syncing"})
        pair_emit = _scaled_emit(emit, i / n, (i + 1) / n, prefix=f"Sync {i+1}/{n} - {pair.name}: ")
        pair_emit({"type": "progress", "pair_id": pair.id, "stage": "sync", "message": "Probing", "progress": 0.0})
        try:
            res = run_sync_for_pair(ws, pair, cfg, cancel_check=is_cancelled, emit=pair_emit)
            sol = res["solution"]
            error = None if sol.get("ok") else ((sol.get("messages") or ["no reliable match"])[-1])
            emit({"type": "sync_ready", "pair_id": pair.id, "data": res})
        except JobCancelled:
            return synced, failed, True
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        if error is None:
            synced.append(pair)
            emit({"type": "pair_state", "pair_id": pair.id, "state": "synced"})
        else:
            emit({"type": "pair_state", "pair_id": pair.id, "state": "failed", "error": error})
            failed.append({"pair_id": pair.id, "name": pair.name, "step": "sync", "error": error})
            emit({"type": "log", "level": "error", "message": f"{tag} Sync failed for {pair.name}, skipping it: {error}"})
    return synced, failed, False


def _already_done(ws, pair) -> dict:
    """The summary of a video a resumed job had finished before FrameAligner closed."""
    return {"pair_id": pair.id, "pair_name": pair.name, "counts": {}, "sampling": {}, "elapsed_sec": 0,
            "stopped": False, "records": count_records(ws.load_records(pair.name))}


def _align_targets(ws, targets, cfg, emit, is_cancelled, done=(), resume_id=None):
    """
    Align every target in order. A video that fails is logged and skipped so it
    never stops the rest of the batch. Returns (summaries, failed, stopped).

    When a job carries on after FrameAligner closed, videos in `done` are counted but not aligned
    again, and `resume_id` carries on from its last saved frame.
    """
    summaries, failed = [], []
    n = len(targets)
    for i, pair in enumerate(targets):
        if is_cancelled():
            return summaries, failed, True
        tag = f"[{i+1}/{n}]"
        if pair.id in done:
            summaries.append(_already_done(ws, pair))
            emit({"type": "pair_state", "pair_id": pair.id, "state": "done", "counts": summaries[-1]["records"]})
            continue
        emit({"type": "log", "message": f"{tag} Running alignment pipeline on {pair.name}..."})
        emit({"type": "pair_state", "pair_id": pair.id, "pair_name": pair.name, "state": "aligning"})
        video_emit = _scaled_emit(emit, i / n, (i + 1) / n, prefix=f"Align {i+1}/{n} - ")
        cached = ws.load_sync(pair, cfg)
        if cached and cached["solution"].get("ok"):
            pair_emit = video_emit
        else:
            # This video still needs syncing: give that the first slice so progress never runs backwards
            sync_emit, frame_emit = _scaled_emit(video_emit, 0.0, 0.15), _scaled_emit(video_emit, 0.15, 1.0)

            def pair_emit(event, _sync=sync_emit, _frames=frame_emit):
                (_sync if event.get("stage") == "sync" else _frames)(event)

        video_emit({"type": "progress", "pair_id": pair.id, "stage": "process", "message": pair.name, "progress": 0.0})
        try:
            summary = run_align_for_pair(ws, pair, cfg, cancel_check=is_cancelled, emit=pair_emit, resume=pair.id == resume_id)
        except JobCancelled:
            return summaries, failed, True
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            failed.append({"pair_id": pair.id, "name": pair.name, "step": "align", "error": error})
            emit({"type": "pair_state", "pair_id": pair.id, "state": "failed", "error": error})
            emit({"type": "log", "level": "error", "message": f"{tag} Alignment failed for {pair.name}, skipping it: {error}"})
            continue
        # Counted from disk, so frames set aside by hand during the run are included
        summaries.append({**summary, "records": count_records(ws.load_records(pair.name))})
        if summary["stopped"]:
            emit({"type": "log", "message": f"{tag} Stopped {pair.name}: {summary['counts']}"})
            return summaries, failed, True
        emit({"type": "pair_state", "pair_id": pair.id, "state": "done", "counts": summary["counts"]})
        emit({"type": "log", "message": f"{tag} Finished {pair.name}: {summary['counts']}"})
    return summaries, failed, False


def _failure_text(failed) -> str:
    return "; ".join(f"{f['name']}: {f['error']}" for f in failed)


def _start_job(job_type: str, cfg: PipelineConfig, task: Callable, **info) -> dict:
    if not runner.start(job_type, task, cfg.output_dir, label=cfg.project_name):
        raise HTTPException(status_code=409, detail="Another job is already running")
    return {"started": True, "job_type": job_type, **info}


def _prepare(cfg: PipelineConfig, pair_ids: Optional[List[str]] = None) -> tuple[ProjectWorkspace, list]:
    """Save the settings the job will use and pick its videos."""
    ws, _ = _open(cfg.output_dir)
    ws.save_config(cfg)
    targets = [p for p in cfg.pairs if p.enabled and (pair_ids is None or p.id in pair_ids)]
    if not targets:
        raise HTTPException(status_code=400, detail="No enabled video pairs selected")
    return ws, targets


def _export_root(ws: ProjectWorkspace, wanted: str) -> Path:
    """The folder to export to. Checked before a job starts, so a bad one doesn't surface hours later."""
    if not wanted.strip():
        return ws.root / "EXPORT_DATASET"
    path = Path(wanted.strip())
    if not path.is_absolute():
        raise HTTPException(status_code=400, detail=f"The export folder needs its full path, not just {wanted}.")
    if not Path(path.anchor).exists():
        raise HTTPException(status_code=400, detail=f"The export folder is on {path.anchor}, which isn't available. Choose another on the Export page.")
    return path


def _export(ws, cfg, pairs, wanted: Path, emit, is_cancelled) -> dict:
    """Export into `wanted`, or the next free numbered folder if that already has files."""
    path = free_export_dir(wanted)
    emit({"type": "log", "message": f"Exporting to {path}"})

    def _pcb(msg: str, frac: float):
        emit({"type": "progress", "stage": "export", "message": msg, "progress": round(frac, 3)})

    return export_project(ws, cfg, pairs, path, progress_cb=_pcb, cancel_check=is_cancelled).to_dict()


@app.post("/api/jobs/sync")
def start_sync_job(req: ProjectActionRequest):
    cfg = req.config
    ws, targets = _prepare(cfg, req.pair_ids)

    def _task(emit, is_cancelled):
        synced, failed, stopped = _sync_targets(ws, targets, cfg, emit, is_cancelled)
        return {"output_dir": cfg.output_dir, "synced": [p.id for p in synced], "failed": failed, "stopped": stopped}

    return _start_job("sync", cfg, _task, count=len(targets))


@app.post("/api/jobs/detect-repeats")
def start_detect_repeats_job(req: ProjectActionRequest):
    """Find repeated openings/endings across enabled LR episodes using in-process audio + visual matching."""
    cfg = req.config
    ws, targets = _prepare(cfg, req.pair_ids)

    def _task(emit, is_cancelled):
        def _pcb(msg: str, frac: float):
            emit({"type": "progress", "stage": "repeats", "message": msg, "progress": round(frac, 3)})
        report = detect_repeated_sections(ws, targets, progress_cb=_pcb, cancel_check=is_cancelled)
        emit({"type": "repeats_ready", "repeats": report})
        return {"output_dir": cfg.output_dir, "repeats": report, "stopped": False}

    return _start_job("repeats", cfg, _task, count=len(targets))


@app.get("/api/projects/repeats")
def api_get_repeats(output_dir: str = Query(...)):
    ws, _ = _open(output_dir)
    return load_repeats(ws)


@app.post("/api/projects/repeats/toggle")
def api_toggle_repeat(req: ToggleRepeatRequest):
    ws, _ = _open(req.output_dir)
    try:
        return toggle_repeat_band(ws, req.band_id, req.skip)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


def _align_task(ws, cfg, targets, done=(), resume_id=None):
    def _task(emit, is_cancelled):
        summaries, failed, stopped = _align_targets(ws, targets, cfg, emit, is_cancelled, done, resume_id)
        if failed and not summaries and not stopped:
            raise RuntimeError("No video could be aligned. " + _failure_text(failed))
        return {"output_dir": cfg.output_dir, "pairs": summaries, "failed": failed, "stopped": stopped}
    return _task


def _pipeline_task(ws, cfg, targets, export_root: Path, done=(), resume_id=None):
    """One-click run: sync -> align & QC -> curated export (-> optional advisory AI check)."""
    want_ai = bool(cfg.qc.enable_ai_check and load_ai_settings().get("model"))
    # Share of the overall progress bar given to each step
    sync_end = 0.15
    align_end = 0.84 if want_ai else 0.90
    export_end = 0.93 if want_ai else 1.0
    total_steps = 4 if want_ai else 3

    def _task(emit, is_cancelled):
        result = {"output_dir": cfg.output_dir, "pairs": [], "failed": [], "export": None, "ai_check": None, "stopped": False}

        # 1. Sync (pairs that already have a good sync are reused)
        emit({"type": "log", "message": f"Step 1/{total_steps}: syncing {len(targets)} video(s)"})
        synced, failed, stopped = _sync_targets(
            ws, targets, cfg, _scaled_emit(emit, 0.0, sync_end, f"Step 1/{total_steps} - "), is_cancelled, reuse_cached=True,
        )
        result["failed"].extend(failed)
        if stopped:
            return {**result, "stopped": True}
        if not synced:
            raise RuntimeError("No video could be synced. " + _failure_text(failed))

        # 2. Align + QC + color variants
        emit({"type": "log", "message": f"Step 2/{total_steps}: aligning {len(synced)} video(s)"})
        summaries, failed, stopped = _align_targets(
            ws, synced, cfg, _scaled_emit(emit, sync_end, align_end, f"Step 2/{total_steps} - "), is_cancelled, done, resume_id,
        )
        result["pairs"] = summaries
        result["failed"].extend(failed)
        if stopped:
            return {**result, "stopped": True}
        aligned = {x["pair_id"] for x in summaries if x["records"]["kept"] > 0}
        if not aligned:
            raise RuntimeError(
                "Nothing to export: no frames were kept after alignment and QC. " + _failure_text(result["failed"])
            )

        # 3. Curate + export
        emit({"type": "log", "message": f"Step 3/{total_steps}: exporting"})
        aligned_pairs = [p for p in synced if p.id in aligned]
        try:
            result["export"] = _export(
                ws, cfg, aligned_pairs, export_root,
                _scaled_emit(emit, align_end, export_end, f"Step 3/{total_steps} - "), is_cancelled,
            )
        except JobCancelled:
            result["stopped"] = True
            return result

        # 4. Optional advisory AI visual check (non-fatal if local VLM server is unreachable)
        if want_ai:
            emit({"type": "log", "message": f"Step 4/{total_steps}: running advisory AI visual check"})
            ai_emit = _scaled_emit(emit, export_end, 1.0, f"Step 4/{total_steps} - ")
            try:
                def _ai_pcb(msg: str, frac: float):
                    ai_emit({"type": "progress", "stage": "ai_check", "message": msg, "progress": round(frac, 3)})

                def _ai_icb(entry: dict, stats: dict):
                    emit({"type": "ai_item", "item": entry, "stats": stats})
                    emit({"type": "log", "message": f"AI check {entry['filename']}: {entry['verdict']} ({round((entry.get('confidence') or 0) * 100)}%) — {entry.get('reason') or ''}"})

                rep = run_ai_check_for_project(ws, aligned_pairs, progress_cb=_ai_pcb, cancel_check=is_cancelled, item_cb=_ai_icb)
                result["ai_check"] = rep
                emit({"type": "ai_check_ready", "report": rep})
                emit({"type": "log", "message": f"AI visual check: {rep['ok']}/{rep['checked']} passed, {rep['flagged']} flagged for review"})
            except JobCancelled:
                result["stopped"] = True
            except Exception as exc:
                emit({"type": "log", "level": "error", "message": f"AI visual check skipped: {exc}"})
        return result

    return _task


def _export_task(ws, cfg, ready, export_root: Path):
    def _task(emit, is_cancelled):
        return _export(ws, cfg, ready, export_root, emit, is_cancelled)
    return _task


def _ai_check_task(ws, cfg, ready):
    def _task(emit, is_cancelled):
        def _pcb(msg: str, frac: float):
            emit({"type": "progress", "stage": "ai_check", "message": msg, "progress": round(frac, 3)})

        def _icb(entry: dict, stats: dict):
            emit({"type": "ai_item", "item": entry, "stats": stats})
            emit({"type": "log", "message": f"AI check {entry['filename']}: {entry['verdict']} ({round((entry.get('confidence') or 0) * 100)}%) — {entry.get('reason') or ''}"})

        report = run_ai_check_for_project(ws, ready, progress_cb=_pcb, cancel_check=is_cancelled, item_cb=_icb)
        emit({"type": "ai_check_ready", "report": report})
        return report
    return _task


def _ready_to_export(ws, targets) -> list:
    return [p for p in targets if ws.kept_records(p.name)]


def _build_item(item: dict):
    """What the queue runs for one of its jobs. Settings are read now, when it starts."""
    ws, cfg = _open(item["project_dir"])
    ids = item.get("pair_ids")
    targets = [p for p in cfg.pairs if p.enabled and (ids is None or p.id in ids)]
    if not targets:
        raise ValueError("No videos are ticked in this project any more.")
    resume = bool(item.get("resume"))
    done = set(item.get("done_pairs") or []) if resume else set()
    resume_id = item.get("current_pair") if resume else None
    kind = item["kind"]
    if kind == "pipeline":
        return "pipeline", cfg.project_name, _pipeline_task(ws, cfg, targets, _export_root(ws, item.get("export_dir") or cfg.export_dir), done, resume_id)
    if kind == "align":
        return "align", cfg.project_name, _align_task(ws, cfg, targets, done, resume_id)
    ready = _ready_to_export(ws, targets)
    if kind == "ai_check":
        if not ready:
            raise ValueError("Nothing is aligned in this project yet, so there's nothing for AI check to inspect.")
        return "ai_check", cfg.project_name, _ai_check_task(ws, cfg, ready)
    if not ready:
        raise ValueError("Nothing is aligned in this project yet, so there's nothing to export.")
    return "export", cfg.project_name, _export_task(ws, cfg, ready, _export_root(ws, item.get("export_dir") or cfg.export_dir))


def _measure_item(item: dict) -> Optional[float]:
    """Minutes of LR video a job covers, for time left."""
    ws, cfg = _open(item["project_dir"])
    ids = item.get("pair_ids")
    total = 0.0
    for p in cfg.pairs:
        if not p.enabled or (ids is not None and p.id not in ids):
            continue
        try:
            dur = probe_video(p.lr_path, check_interlacing=False).duration
        except Exception:
            continue
        end = min(dur, p.lr_end) if p.lr_end is not None else dur
        total += max(0.0, end - (p.lr_start or 0.0))
    return total / 60.0 or None


queue = JobQueue(runner, _build_item, _measure_item)


def _enqueue(kind: str, cfg: PipelineConfig, pair_ids, export_dir: str = "") -> dict:
    """Save the settings, check the job can run, and put it in the queue. It starts now if nothing else runs."""
    ws, targets = _prepare(cfg, pair_ids)
    if kind in ("pipeline", "export"):
        _export_root(ws, export_dir or cfg.export_dir)  # a bad folder is reported now, not hours later
    if kind == "export" and not _ready_to_export(ws, targets):
        raise HTTPException(status_code=400, detail="No aligned pairs ready to export")
    if kind == "ai_check":
        if not _ready_to_export(ws, targets):
            raise HTTPException(status_code=400, detail="No aligned kept frames ready for AI check")
        if not load_ai_settings().get("model"):
            raise HTTPException(status_code=400, detail="Type a vision model name on the AI check page first.")
    item, started = queue.add(str(ws.root), cfg.project_name, kind, pair_ids, export_dir, len(targets))
    waiting = [i["id"] for i in queue.items if i["state"] == "waiting"]
    return {
        "queued": True, "started": started, "item_id": item["id"], "job_type": kind, "count": len(targets),
        "position": waiting.index(item["id"]) + 1 if item["id"] in waiting else 0,
    }


@app.post("/api/jobs/run")
def start_pipeline_job(req: ProjectActionRequest):
    return _enqueue("align", req.config, req.pair_ids)


@app.post("/api/jobs/pipeline")
def start_full_pipeline_job(req: ProjectActionRequest):
    """One-click run: sync -> align & QC -> curated export, using the project's settings."""
    return _enqueue("pipeline", req.config, req.pair_ids)


@app.post("/api/jobs/export")
def start_export_job(req: ExportRequest):
    return _enqueue("export", req.config, None, req.export_dir)


@app.post("/api/jobs/ai-check")
def start_ai_check_job(req: ProjectActionRequest):
    """Queue an advisory local VLM visual check over ~5% of kept pairs per video."""
    return _enqueue("ai_check", req.config, req.pair_ids)


@app.get("/api/ai/settings")
def api_get_ai_settings():
    return load_ai_settings()


@app.post("/api/ai/settings")
def api_save_ai_settings(req: AiSettingsRequest):
    patch = {k: v for k, v in req.model_dump().items() if v is not None}
    return save_ai_settings(patch)


@app.post("/api/ai/test")
def api_test_ai(req: Optional[AiSettingsRequest] = None):
    cur = load_ai_settings()
    if req:
        cur.update({k: v for k, v in req.model_dump().items() if v is not None})
    return test_ai_connection(cur)


@app.get("/api/projects/ai-check")
def api_get_ai_report(output_dir: str = Query(...)):
    ws, _ = _open(output_dir)
    return {"report": load_ai_report(ws)}


@app.post("/api/projects/ai-check/resolve")
def api_resolve_ai_item(req: AiResolveRequest):
    _check_frame_name(req.filename)
    ws, _ = _open(req.output_dir)
    try:
        report = resolve_ai_item(ws, req.pair_name, req.filename, req.action)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"report": report}


@app.post("/api/jobs/recheck")
def start_recheck_job(req: ProjectActionRequest):
    """Run the different-content check on frames that are already aligned."""
    cfg = req.config
    ws, targets = _prepare(cfg, req.pair_ids)

    def _task(emit, is_cancelled):
        done, failed = [], []
        for i, pair in enumerate(targets):
            def _pcb(frac: float, i=i, name=pair.name):
                emit({"type": "progress", "stage": "recheck", "message": f"Checking {name}", "progress": round((i + frac) / len(targets), 3)})
            _pcb(0.0)
            try:
                done.append(recheck_pair(ws, pair, cancel_check=is_cancelled, progress_cb=_pcb))
                emit({"type": "log", "message": f"{pair.name}: checked {done[-1]['checked']} frames, set aside {done[-1]['flagged']}"})
            except JobCancelled:
                return {"pairs": done, "failed": failed, "stopped": True}
            except Exception as exc:
                failed.append({"pair_id": pair.id, "name": pair.name, "step": "recheck", "error": str(exc) or type(exc).__name__})
                emit({"type": "log", "level": "error", "message": f"Could not check {pair.name}, skipping it: {failed[-1]['error']}"})
        return {"pairs": done, "failed": failed, "stopped": False}

    return _start_job("recheck", cfg, _task, count=len(targets))


@app.post("/api/jobs/cancel")
def cancel_job():
    return {"cancelled": runner.cancel()}


@app.post("/api/jobs/pause")
def pause_job():
    return {"paused": runner.pause()}


@app.post("/api/jobs/resume")
def resume_job():
    return {"resumed": runner.resume()}


# ============================================================================
# THE QUEUE
# ============================================================================

class QueueItemRequest(BaseModel):
    id: str
    to: int = 0


class SwitchRequest(BaseModel):
    on: bool


@app.get("/api/queue")
def get_queue():
    return queue.snapshot()


@app.post("/api/queue/remove")
def queue_remove(req: QueueItemRequest):
    if not queue.remove(req.id):
        raise HTTPException(status_code=409, detail="That job is running or already gone. Stop it first to take it out.")
    return queue.snapshot()


@app.post("/api/queue/move")
def queue_move(req: QueueItemRequest):
    queue.move(req.id, req.to)
    return queue.snapshot()


@app.post("/api/queue/start")
def queue_start():
    queue.start()
    return queue.snapshot()


@app.post("/api/queue/clear-finished")
def queue_clear_finished():
    queue.clear_finished()
    return queue.snapshot()


@app.post("/api/queue/carry-on")
def queue_carry_on():
    """Jobs cut short when FrameAligner closed carry on from their last saved frame."""
    queue.resume_interrupted()
    return queue.snapshot()


@app.post("/api/queue/drop-interrupted")
def queue_drop_interrupted():
    queue.drop_interrupted()
    return queue.snapshot()


@app.post("/api/queue/alerts")
def queue_alerts(req: SwitchRequest):
    queue.set_alerts(req.on)
    return queue.snapshot()


@app.post("/api/queue/test-alert")
def queue_test_alert():
    queue.alert("This is how a finished run looks", "You'll get one of these when a job or the whole queue is done.", force=True)
    return {"ok": True}


@app.post("/api/queue/shutdown")
def queue_shutdown(req: SwitchRequest):
    queue.arm_shutdown(req.on)
    return queue.snapshot()


@app.post("/api/shutdown/cancel")
def cancel_pending_shutdown():
    return {"cancelled": queue.cancel_shutdown()}


# ============================================================================
# REMOTE WATCH & CONTROL (PHONE / LAN) + DISCORD & TELEGRAM
# ============================================================================

def _network_listening() -> bool:
    served = os.environ.get("FRAMEALIGNER_HOST", "127.0.0.1").lower()
    return served in ("0.0.0.0", "::")


@app.get("/api/remote/status")
def api_remote_status(request: Request):
    is_remote = not is_loopback_client(request.scope)
    headers = {k.lower(): v for k, v in request.headers.items()}
    tok = extract_remote_token(headers)
    paired = (not is_remote) or remote_manager.is_valid_token(tok)
    return {
        "is_remote": is_remote,
        "paired": paired,
        "network_listening": _network_listening(),
        "allow_remote": remote_manager.allow_remote,
    }


@app.post("/api/remote/pair")
def api_remote_pair(req: RemotePairRequest):
    tok = remote_manager.pair_with_code(req.code, req.device_name)
    if not tok:
        raise HTTPException(status_code=401, detail="That code didn't match or has expired. Check the 6-digit code on your PC.")
    resp = JSONResponse({"paired": True})
    resp.set_cookie(
        key=PAIR_COOKIE,
        value=tok,
        max_age=60 * 60 * 24 * 30,
        httponly=True,
        samesite="strict",
        path="/",
    )
    return resp


@app.get("/api/remote/settings")
def api_get_remote_settings(request: Request):
    settings = remote_manager.get_settings()
    port = os.environ.get("FRAMEALIGNER_PORT") or str(request.url.port or 8765)
    lan_ip = detect_lan_ip()
    phone_url = f"http://{lan_ip}:{port}/"
    code_info = remote_manager.current_code()
    return {
        **settings,
        "network_listening": _network_listening(),
        "phone_url": phone_url,
        "qr_svg": qr_svg(phone_url),
        "pairing": code_info,
    }


@app.post("/api/remote/settings")
def api_save_remote_settings(req: RemoteSettingsRequest, request: Request):
    patch = {k: v for k, v in req.model_dump().items() if v is not None}
    remote_manager.update_settings(patch)
    return api_get_remote_settings(request)


@app.post("/api/remote/code")
def api_rotate_remote_code():
    return remote_manager.current_code(force_new=True)


@app.post("/api/remote/revoke")
def api_revoke_remote_devices():
    return {"revoked": remote_manager.revoke_all()}


@app.post("/api/remote/test-discord")
def api_test_discord(req: Optional[RemoteSettingsRequest] = None):
    cfg = remote_manager.get_settings()
    webhook = (req.discord_webhook if req and req.discord_webhook is not None else cfg["discord_webhook"]).strip()
    ok, detail = send_discord(webhook, "FrameAligner", "FrameAligner can reach you.")
    if not ok:
        raise HTTPException(status_code=400, detail=detail)
    return {"ok": True}


@app.post("/api/remote/telegram-detect")
def api_telegram_detect(req: TelegramDetectRequest):
    cid, info = detect_telegram_chat(req.token)
    if not cid:
        raise HTTPException(status_code=400, detail=info)
    remote_manager.update_settings({"telegram_token": req.token.strip(), "telegram_chat_id": cid})
    return {"chat_id": cid, "who": info}


@app.post("/api/remote/test-telegram")
def api_test_telegram(req: Optional[RemoteSettingsRequest] = None):
    cfg = remote_manager.get_settings()
    token = (req.telegram_token if req and req.telegram_token is not None else cfg["telegram_token"]).strip()
    chat_id = (req.telegram_chat_id if req and req.telegram_chat_id is not None else cfg["telegram_chat_id"]).strip()
    ok, detail = send_telegram(token, chat_id, "FrameAligner", "FrameAligner can reach you.")
    if not ok:
        raise HTTPException(status_code=400, detail=detail)
    return {"ok": True}


# ============================================================================
# INSPECTION, PREVIEWS & QUARANTINE REVIEW
# ============================================================================

@app.get("/api/preview/sync-meta")
def preview_sync_meta(
    output_dir: str = Query(...),
    pair_id: str = Query(...),
    t_lr: float = Query(...),
    exact_match: bool = Query(True),
    apply_align: bool = Query(False),
):
    ws, cfg = _open(output_dir)
    bundle = get_sync_preview_bundle(ws, _find_pair(cfg, pair_id), cfg, t_lr, exact_match=exact_match, apply_align=apply_align)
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
    ws, cfg = _open(output_dir)
    jpg = render_sync_preview(ws, _find_pair(cfg, pair_id), cfg, t_lr, mode=mode, exact_match=exact_match, apply_align=apply_align)
    if not jpg:
        raise HTTPException(status_code=404, detail="Could not render frame preview")
    return Response(content=jpg, media_type="image/jpeg")


@app.get("/api/pairs/{pair_name}/records")
def get_pair_records(pair_name: str, output_dir: str = Query(...)):
    ws, _ = _open(output_dir)
    return {"pair_name": pair_name, "records": ws.load_records(pair_name)}


@app.get("/api/preview/thumb")
def preview_thumb(
    output_dir: str = Query(...),
    pair_name: str = Query(...),
    filename: str = Query(...),
):
    """Fast ~240px cached JPEG thumbnail for the live 48-tile mosaic."""
    _check_frame_name(filename)
    ws, _ = _open(output_dir)
    jpg = get_or_build_thumb(ws, pair_name, filename)
    if not jpg:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/api/projects/cover")
def get_project_cover(path: str = Query(...)):
    ws, _ = _open(path)
    cover_p = ws.root / "cover.jpg"
    if not cover_p.is_file():
        raise HTTPException(status_code=404, detail="No cover image yet")
    return FileResponse(str(cover_p), media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


@app.post("/api/projects/cover")
def api_set_project_cover(req: SetCoverRequest):
    _check_frame_name(req.filename)
    ws, _ = _open(req.output_dir)
    try:
        dst = set_project_cover(ws, req.pair_name, req.filename, manual=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"ok": True, "cover_mtime": dst.stat().st_mtime}


@app.get("/api/projects/summary")
def api_project_summary(output_dir: str = Query(...)):
    ws, _ = _open(output_dir)
    return load_run_summaries(ws)


@app.get("/api/projects/summary/image")
def api_project_summary_image(output_dir: str = Query(...), file: str = Query("")):
    ws, _ = _open(output_dir)
    if file:
        if not is_plain_name(file):
            raise HTTPException(status_code=400, detail="Invalid summary file name.")
        target = ws.root / "summaries" / file
    else:
        target = ws.root / "summary.png"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="No run summary image yet")
    return FileResponse(str(target), media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/api/preview/aligned")
def preview_aligned(
    output_dir: str = Query(...),
    pair_name: str = Query(...),
    filename: str = Query(...),
    view: str = Query("lr", pattern="^(lr|hr|overlay|diff|ghost|variant:(LR_HRColor|HR_LRColor))$"),
    w: int = Query(0, ge=0, le=1920),   # optional thumbnail width
):
    _check_frame_name(filename)
    ws, cfg = _open(output_dir)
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
    _check_frame_name(req.filename)
    ws, _ = _open(req.output_dir)
    base = ws.frame_dir(req.pair_name, req.filename)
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
    _check_frame_name(req.filename)
    ws, _ = _open(req.output_dir)
    if not ws.set_quarantined(pair_name, [req.filename], req.quarantine):
        where = "aligned" if req.quarantine else "quarantine"
        raise HTTPException(status_code=404, detail=f"{req.filename} isn't in the {where} folder any more.")
    return {"ok": True, "status": "quarantined" if req.quarantine else "kept"}


@app.post("/api/pairs/{pair_name}/restore-all")
def restore_all(pair_name: str, req: PathRequest):
    ws, _ = _open(req.path)
    return {"restored": len(ws.set_quarantined(pair_name, None, False))}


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
        root = WEB_DIST.resolve()
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(str(candidate))
        # Always re-checked, so a refresh after an update shows the new version
        return FileResponse(str(root / "index.html"), headers={"Cache-Control": "no-cache"})
