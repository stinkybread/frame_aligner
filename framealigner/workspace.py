"""
Everything FrameAligner keeps on disk for a project.

    <project>/
      project.json            settings and the list of videos (project.json.bak is the copy before the last save)
      _sync/<pair id>.json    one solved timeline per video
      _cache/                 rebuilt whenever needed
      pairs/<video>/
        aligned/LR, HR, ...   frames that passed the checks
        quarantine/LR, ...    frames set aside, restorable
        records.json          one entry per frame; its status decides what gets exported
        previous/<date time>/ what an earlier run left behind

Looking at a project never creates files; only saving does.
"""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .config import PipelineConfig, VideoPairSpec
from .sync import SyncSolution
from .utils import VIDEO_EXTS, natural_sort_key, replace_file, write_json
from .video import VideoInfo


def norm_path_key(p: str | Path) -> str:
    """Case-insensitive normalized path key for reliable equality checks on Windows."""
    try:
        return str(Path(p).resolve()).lower()
    except Exception:
        return str(p).strip().lower()


def scan_video_folders(lr_folder: str | Path, hr_folder: str | Path) -> tuple[List[VideoPairSpec], Dict[str, List[str]]]:
    """Pair videos that share a file name. Returns (pairs, names left over on each side)."""
    lr_p, hr_p = Path(lr_folder), Path(hr_folder)
    if norm_path_key(lr_p) == norm_path_key(hr_p):
        raise ValueError("LR and HR folders point to the exact same directory. Please select two different folders.")

    def videos(folder: Path) -> Dict[str, Path]:
        return {p.stem.lower(): p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS}

    lr_map, hr_map = videos(lr_p), videos(hr_p)
    pairs = [
        VideoPairSpec(
            id=f"pair_{i:03d}_{lr_map[stem].stem}",
            name=lr_map[stem].stem,
            lr_path=str(lr_map[stem]),
            hr_path=str(hr_map[stem]),
        )
        for i, stem in enumerate(sorted(set(lr_map) & set(hr_map), key=natural_sort_key), start=1)
    ]
    unmatched = {
        "lr": [lr_map[s].name for s in sorted(set(lr_map) - set(hr_map), key=natural_sort_key)],
        "hr": [hr_map[s].name for s in sorted(set(hr_map) - set(lr_map), key=natural_sort_key)],
    }
    return pairs, unmatched


# ============================================================================
# WORKSPACE
# ============================================================================

class ProjectFileError(Exception):
    """project.json exists but cannot be used."""


# Settings that decide which part of each picture is compared. A sync solved with other values
# holds crops that no longer fit, so it has to be solved again.
_GEOMETRY_FIELDS = (
    "crop_black_borders", "black_threshold", "crop_white_borders", "white_threshold",
    "border_probe_samples", "min_content_dim",
    "lr_resize_mode", "lr_resize_width", "lr_resize_height", "lr_resize_aspect", "lr_resize_aspect_base",
)


def sync_geometry(cfg: PipelineConfig) -> dict:
    return {
        **{k: getattr(cfg.preprocess, k) for k in _GEOMETRY_FIELDS},
        "enable_mutual_fov": cfg.sync.enable_mutual_fov,
    }


def pair_window(pair: VideoPairSpec) -> list:
    return [pair.lr_start, pair.lr_end, pair.hr_start, pair.hr_end]


def is_plain_name(name: str) -> bool:
    """True for a bare file name: nothing that could point to another folder or drive."""
    return bool(name) and name not in (".", "..") and not re.search(r'[\\/:\x00]', name)


_LOCKS: Dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(norm_path_key(path), threading.RLock())


class ProjectWorkspace:
    """Reads and writes one project folder."""

    def __init__(self, root_dir: str | Path):
        self.root = Path(root_dir)
        self.config_path = self.root / "project.json"
        self.backup_path = self.root / "project.json.bak"
        self.sync_dir = self.root / "_sync"
        self.cache_dir = self.root / "_cache"

    def exists(self) -> bool:
        return self.config_path.is_file() or self.backup_path.is_file()

    # ---------------------------------------------------------------- settings

    @staticmethod
    def _read_config(path: Path) -> PipelineConfig:
        with open(path, "r", encoding="utf-8") as f:
            return PipelineConfig.model_validate(json.load(f))

    def load_config(self) -> Optional[PipelineConfig]:
        """The saved settings, the backup if project.json is damaged, or None if this is no project."""
        if not self.exists():
            return None
        try:
            return self._read_config(self.config_path)
        except Exception as exc:
            try:
                return self._read_config(self.backup_path)
            except Exception:
                raise ProjectFileError(
                    f"{self.config_path} is damaged and can't be read ({type(exc).__name__}). "
                    "Your aligned frames are still in the pairs folder."
                ) from exc

    def config_is_damaged(self) -> bool:
        try:
            self._read_config(self.config_path)
            return False
        except Exception:
            return True

    def save_config(self, cfg: PipelineConfig) -> None:
        with _lock_for(self.config_path):
            cfg.output_dir = str(self.root)
            try:
                before = self._read_config(self.config_path)
            except Exception:
                before = None
            if before is not None:
                if sync_geometry(before) != sync_geometry(cfg):
                    self._stamp_old_syncs(before)
                if before.model_dump() == cfg.model_dump():
                    return
                # Only ever back up a file that was readable
                shutil.copyfile(self.config_path, self.backup_path)
            write_json(self.config_path, cfg.model_dump())

    # ---------------------------------------------------------------- sync

    def sync_file(self, pair_id: str) -> Path:
        safe = re.sub(r'[\\/:*?"<>|\x00]', "_", pair_id)
        return self.sync_dir / f"{safe}.json"

    def _stamp_old_syncs(self, cfg: PipelineConfig) -> None:
        """Syncs from before this check existed were solved with the settings that are about to change."""
        for p in self.sync_dir.glob("*.json") if self.sync_dir.is_dir() else []:
            data = self._read_sync(p)
            if data and "geometry" not in data:
                write_json(p, {**data, "geometry": sync_geometry(cfg)})

    def save_sync(
        self, pair: VideoPairSpec, cfg: PipelineConfig, lr_info: VideoInfo, hr_info: VideoInfo, sol: SyncSolution,
    ) -> dict:
        payload = {
            "pair_id": pair.id,
            "lr_info": lr_info.to_dict(),
            "hr_info": hr_info.to_dict(),
            "solution": sol.to_dict(),
            "window": pair_window(pair),
            "geometry": sync_geometry(cfg),
            "updated": time.time(),
        }
        write_json(self.sync_file(pair.id), payload)
        return payload

    def save_distortion(self, pair: VideoPairSpec, sync_data: dict, distortion: dict) -> None:
        """Keep what was measured with the sync it belongs to. A new sync starts without it."""
        sync_data["distortion"] = distortion
        write_json(self.sync_file(pair.id), sync_data)

    @staticmethod
    def _read_sync(path: Path) -> Optional[dict]:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) and data.get("solution") else None
        except (OSError, ValueError):
            return None

    def load_sync(self, pair: VideoPairSpec, cfg: PipelineConfig) -> Optional[dict]:
        """This pair's sync, only if it was solved for the same files, trims and cropping settings."""
        data = self._read_sync(self.sync_file(pair.id))
        if data is None:
            return None
        for side, path in (("lr_info", pair.lr_path), ("hr_info", pair.hr_path)):
            if norm_path_key(data.get(side, {}).get("path", "")) != norm_path_key(path):
                return None
        # Syncs from older versions carry no window or geometry; they stay valid until something changes
        if data.get("window") is not None and list(data["window"]) != pair_window(pair):
            return None
        if data.get("geometry") is not None and data["geometry"] != sync_geometry(cfg):
            return None
        return data

    # ---------------------------------------------------------------- frames

    def pair_dir(self, pair_name: str) -> Path:
        safe = "".join(c if (c.isalnum() or c in "._- ") else "_" for c in pair_name).strip()
        return self.root / "pairs" / (safe if safe.strip(". ") else "pair")

    def aligned_dir(self, pair_name: str) -> Path:
        return self.pair_dir(pair_name) / "aligned"

    def quarantine_dir(self, pair_name: str) -> Path:
        return self.pair_dir(pair_name) / "quarantine"

    def records_file(self, pair_name: str) -> Path:
        return self.pair_dir(pair_name) / "records.json"

    def load_records(self, pair_name: str) -> List[dict]:
        """One entry per frame. If the file is damaged, the list is rebuilt from the images."""
        path = self.records_file(pair_name)
        try:
            with open(path, "r", encoding="utf-8") as f:
                recs = json.load(f)
            if isinstance(recs, list):
                return recs
        except FileNotFoundError:
            return []
        except ValueError:
            pass
        return self._records_from_folders(pair_name)

    def _records_from_folders(self, pair_name: str) -> List[dict]:
        found: Dict[str, dict] = {}
        for status, folder in (("kept", self.aligned_dir(pair_name)), ("quarantined", self.quarantine_dir(pair_name))):
            for p in (folder / "LR").glob("*.png"):
                found[p.name] = {"filename": p.name, "pair_name": pair_name, "status": status, "rebuilt": True}
        return [found[k] for k in sorted(found, key=natural_sort_key)]

    def update_records(self, pair_name: str, change: Callable[[List[dict]], None]) -> None:
        """Change the list on disk, one change at a time, so a run and the Review page never overwrite each other."""
        path = self.records_file(pair_name)
        with _lock_for(path):
            recs = self.load_records(pair_name)
            change(recs)
            write_json(path, recs)

    def frame_dir(self, pair_name: str, filename: str) -> Path:
        """The folder holding this frame. If copies sit in both, its record says which one counts."""
        kept, quar = self.aligned_dir(pair_name), self.quarantine_dir(pair_name)
        in_kept, in_quar = (kept / "LR" / filename).is_file(), (quar / "LR" / filename).is_file()
        if in_kept and in_quar:
            rec = next((r for r in self.load_records(pair_name) if r.get("filename") == filename), {})
            return quar if rec.get("status") == "quarantined" else kept
        return quar if in_quar else kept

    @staticmethod
    def _move_frame(filename: str, src_root: Path, dst_root: Path) -> bool:
        """Move a frame and all its variants together, or not at all."""
        files = [d / filename for d in src_root.iterdir() if (d / filename).is_file()] if src_root.is_dir() else []
        moved = []
        try:
            for src in files:
                dst = dst_root / src.parent.name / filename
                dst.parent.mkdir(parents=True, exist_ok=True)
                replace_file(src, dst)
                moved.append((src, dst))
        except OSError:
            for src, dst in moved:
                replace_file(dst, src)
            raise
        return bool(moved)

    def set_quarantined(self, pair_name: str, filenames: Optional[List[str]], quarantined: bool) -> List[str]:
        """Move frames between aligned and quarantine. None means every frame. Returns the ones that moved."""
        kept, quar = self.aligned_dir(pair_name), self.quarantine_dir(pair_name)
        src, dst = (kept, quar) if quarantined else (quar, kept)
        with _lock_for(self.records_file(pair_name)):
            if filenames is None:
                filenames = [p.name for p in (src / "LR").glob("*.png")]
            done: List[str] = []
            try:
                for name in filenames:
                    if self._move_frame(name, src, dst):
                        done.append(name)
            finally:
                if done:
                    names, status = set(done), "quarantined" if quarantined else "kept"

                    def change(recs):
                        for r in recs:
                            if r.get("filename") in names:
                                r["status"] = status
                    self.update_records(pair_name, change)
            return done

    def kept_records(self, pair_name: str) -> Dict[str, dict]:
        """Frames that belong in an export: recorded as kept, and both images are there."""
        root = self.aligned_dir(pair_name)
        return {
            r["filename"]: r for r in self.load_records(pair_name)
            if r.get("status") == "kept" and r.get("filename")
            and (root / "LR" / r["filename"]).is_file() and (root / "HR" / r["filename"]).is_file()
        }

    _RUN_ITEMS = ("aligned", "quarantine", "records.json")

    def archive_frames(self, pair_name: str) -> Optional[Path]:
        """Move what the last run produced into previous/<date time>, so runs never mix. None if there was nothing."""
        base = self.pair_dir(pair_name)
        with _lock_for(self.records_file(pair_name)):
            has_frames = any(next((base / d).glob("*/*.png"), None) for d in ("aligned", "quarantine"))
            if not has_frames and not self.records_file(pair_name).is_file():
                return None
            stamp = time.strftime("%Y-%m-%d %H.%M.%S")
            dest, k = base / "previous" / stamp, 2
            while dest.exists():
                dest, k = base / "previous" / f"{stamp} ({k})", k + 1
            dest.mkdir(parents=True)
            self._move_run(base, dest)
            return dest

    def restore_archive(self, pair_name: str, archived: Path) -> None:
        """Put an archived run back, for when the new run produced nothing."""
        base = self.pair_dir(pair_name)
        with _lock_for(self.records_file(pair_name)):
            if any((base / n).exists() for n in self._RUN_ITEMS):
                return
            self._move_run(archived, base)
            archived.rmdir()

    def _move_run(self, src: Path, dst: Path) -> None:
        moved = []
        try:
            for name in self._RUN_ITEMS:
                if (src / name).exists():
                    replace_file(src / name, dst / name)
                    moved.append(name)
        except OSError as exc:
            for name in moved:
                replace_file(dst / name, src / name)
            raise OSError(
                f"Could not move the earlier frames in {src}. Close any window or program that has them open, then run again."
            ) from exc


# ============================================================================
# LIST OF KNOWN PROJECTS
# ============================================================================

DEFAULT_PROJECTS_ROOT = Path.home() / "FrameAligner Projects"  # until another folder is chosen
_REGISTRY_FILE = Path.home() / ".framealigner_studio.json"


def _load_registry() -> dict:
    try:
        with open(_REGISTRY_FILE, "r", encoding="utf-8") as f:
            reg = json.load(f)
        if isinstance(reg, dict):
            return reg
    except (OSError, ValueError):
        pass
    return {"base_dir": str(DEFAULT_PROJECTS_ROOT), "recent": []}


def register_recent_project(project_dir: str | Path, base_dir: Optional[str | Path] = None) -> None:
    reg = _load_registry()
    p_str = str(Path(project_dir).resolve())
    recent = [r for r in reg.get("recent", []) if norm_path_key(r) != norm_path_key(p_str)]
    new = {**reg, "recent": [p_str, *recent][:20]}
    if "hidden" in reg:
        new["hidden"] = [h for h in reg["hidden"] if h != norm_path_key(p_str)]
    if base_dir is not None:
        new["base_dir"] = str(Path(base_dir).resolve())
    if new != reg:
        try:
            write_json(_REGISTRY_FILE, new)
        except OSError:
            pass  # the list of recent projects is a convenience


def count_records(recs: List[dict]) -> dict:
    n = lambda s: sum(1 for r in recs if r.get("status") == s)  # noqa: E731
    return {"total": len(recs), "kept": n("kept"), "quarantined": n("quarantined"), "failed": n("align_failed")}


def _describe_project(root: Path) -> dict:
    ws = ProjectWorkspace(root)
    cover_p = root / "cover.jpg"
    cover_mtime = cover_p.stat().st_mtime if cover_p.is_file() else 0.0
    info = {
        "name": root.name, "path": str(root), "pair_names": [], "pair_count": 0,
        "kept_count": 0, "quarantined_count": 0, "error": None,
        "has_cover": cover_mtime > 0, "cover_mtime": cover_mtime,
        "updated": max(p.stat().st_mtime for p in (ws.config_path, ws.backup_path) if p.is_file()),
    }
    try:
        cfg = ws.load_config()
        counts = [count_records(ws.load_records(p.name)) for p in cfg.pairs]
    except (ProjectFileError, OSError) as exc:
        return {**info, "error": str(exc)}
    return {
        **info,
        "name": cfg.project_name or root.name,
        "pair_names": [p.name for p in cfg.pairs],
        "pair_count": len(cfg.pairs),
        "kept_count": sum(c["kept"] for c in counts),
        "quarantined_count": sum(c["quarantined"] for c in counts),
    }


def forget_project(project_dir: str | Path) -> None:
    """Take a project off the list. Opening it again brings it back."""
    reg, key = _load_registry(), norm_path_key(project_dir)
    write_json(_REGISTRY_FILE, {
        **reg,
        "recent": [r for r in reg.get("recent", []) if norm_path_key(r) != key],
        # Projects are also found by looking in the projects folder, so leaving the list isn't enough
        "hidden": [*(h for h in reg.get("hidden", []) if h != key), key],
    })


# Everything the app itself puts in a project folder, project.json last: if something can't be
# deleted, the project is still there to try again
_PROJECT_ITEMS = (
    ("frames", re.compile(r"pairs")),
    ("dataset", re.compile(r"EXPORT_DATASET(_\d+)?")),
    ("settings", re.compile(r"_sync|_cache|summaries|cover\.jpg|summary\.(png|md)|ai_check\.json")),
    ("settings", re.compile(r"project\.json(\.bak)?")),
)


def project_items(root: str | Path) -> List[tuple[str, Path]]:
    """What deleting a project's files would delete: (kind, path), in order."""
    root = Path(root)
    entries = sorted(root.iterdir(), key=lambda p: natural_sort_key(p.name), reverse=True) if root.is_dir() else []
    return [(kind, p) for kind, pattern in _PROJECT_ITEMS for p in entries if pattern.fullmatch(p.name) and not _is_link(p)]


def _is_link(p: Path) -> bool:
    return p.is_symlink() or bool(getattr(p, "is_junction", lambda: False)())


def describe_project_files(root: str | Path) -> dict:
    """Count of files and bytes per kind, and the names of anything in the folder that isn't the app's."""
    kinds = {k: {"files": 0, "bytes": 0} for k, _ in _PROJECT_ITEMS}
    items = project_items(root)
    for kind, p in items:
        for f in p.rglob("*") if p.is_dir() else [p]:
            if f.is_file():
                kinds[kind]["files"] += 1
                kinds[kind]["bytes"] += f.stat().st_size
    ours = {p.name for _, p in items}
    return {"kinds": kinds, "other": sorted(p.name for p in Path(root).iterdir() if p.name not in ours)}


def delete_project_files(root: str | Path) -> bool:
    """
    Permanently delete what the app made in this project. Videos and any other file stay.
    Returns True if the folder itself is gone too, which only happens when nothing else was in it.
    """
    root = Path(root)
    ws = ProjectWorkspace(root)
    if not ws.exists():
        raise ValueError(f"There is no FrameAligner project in {root}.")
    items = project_items(root)
    try:
        videos = [Path(v).resolve() for p in ws.load_config().pairs for v in (p.lr_path, p.hr_path) if v]
    except ProjectFileError:
        videos = []
    for _, item in items:
        inside = next((v for v in videos if v.is_relative_to(item.resolve())), None)
        if inside:
            raise ValueError(f"One of the project's videos is inside {item}: {inside.name}. Move it out first.")
    for _, item in items:
        shutil.rmtree(item) if item.is_dir() else item.unlink()
    try:
        root.rmdir()
        return True
    except OSError:
        return False


def list_known_projects() -> dict:
    """Recent projects plus any found directly inside the projects folder. Damaged ones are listed with the reason."""
    reg = _load_registry()
    base_dir = Path(reg.get("base_dir") or str(DEFAULT_PROJECTS_ROOT))
    candidates = [Path(r) for r in reg.get("recent", [])]
    for root in (base_dir, DEFAULT_PROJECTS_ROOT):
        try:
            candidates += [c for c in root.iterdir() if c.is_dir()]
        except OSError:
            continue

    found: Dict[str, dict] = {}
    hidden = set(reg.get("hidden", []))
    for p in candidates:
        key = norm_path_key(p)
        if key in hidden:
            continue
        try:
            if key not in found and ProjectWorkspace(p).exists():
                found[key] = _describe_project(p)
        except OSError:
            continue  # for example a drive that is no longer connected
    return {"base_dir": str(base_dir), "projects": sorted(found.values(), key=lambda x: -x["updated"])}
