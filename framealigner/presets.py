"""
User-defined processing presets stored alongside recent projects in the user's home folder.

Presets hold processing settings only — never project names, paths, or video lists — so they can
be reused across projects and shared as small JSON files.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Dict, Optional

from .config import PipelineConfig, get_presets
from .utils import write_json

PRESETS_FILE = Path.home() / ".framealigner_presets.json"
PRESET_SCHEMA_VERSION = 1

_PROJECT_ONLY = ("project_name", "output_dir", "export_dir", "pairs")


def strip_project_fields(config: dict | PipelineConfig) -> dict:
    """Return a validated PipelineConfig dict with project-specific paths/videos reset."""
    raw = config.model_dump() if isinstance(config, PipelineConfig) else dict(config or {})
    cleaned = {k: v for k, v in raw.items() if k not in _PROJECT_ONLY}
    validated = PipelineConfig.model_validate(cleaned).model_dump()
    for k in _PROJECT_ONLY:
        validated.pop(k, None)
    return validated


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return f"user_{s or 'preset'}"


def load_user_presets() -> Dict[str, dict]:
    """Load saved custom presets from disk. Missing or damaged files return an empty dict."""
    try:
        with open(PRESETS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        raw = data.get("presets", data) if isinstance(data, dict) else {}
        if not isinstance(raw, dict):
            return {}
    except (OSError, ValueError):
        return {}

    out: Dict[str, dict] = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict) or not entry.get("label") or not isinstance(entry.get("config"), dict):
            continue
        try:
            cfg = strip_project_fields(entry["config"])
        except Exception:
            continue
        out[str(key)] = {
            "label": str(entry["label"]).strip(),
            "description": str(entry.get("description") or "").strip(),
            "config": cfg,
            "custom": True,
            "updated": float(entry.get("updated") or 0.0),
        }
    return out


def _save_user_presets(presets: Dict[str, dict]) -> None:
    write_json(PRESETS_FILE, {"version": PRESET_SCHEMA_VERSION, "presets": presets})


def list_all_presets() -> Dict[str, dict]:
    """Built-in presets first, followed by saved custom presets."""
    builtins = {
        k: {**v, "custom": False}
        for k, v in get_presets().items()
    }
    return {**builtins, **load_user_presets()}


def save_user_preset(
    name: str,
    config: dict | PipelineConfig,
    description: str = "",
    key: Optional[str] = None,
) -> tuple[str, dict]:
    """Create a new custom preset or update an existing custom preset."""
    label = name.strip()
    if not label:
        raise ValueError("Give the preset a name.")
    builtins = get_presets()
    customs = load_user_presets()

    if key:
        if key in builtins:
            raise ValueError("Built-in presets can't be overwritten. Save under a new name instead.")
        target_key = key
    else:
        base = _slug(label)
        target_key, n = base, 2
        while target_key in builtins or target_key in customs:
            target_key, n = f"{base}_{n}", n + 1

    entry = {
        "label": label,
        "description": description.strip(),
        "config": strip_project_fields(config),
        "custom": True,
        "updated": time.time(),
    }
    customs[target_key] = entry
    _save_user_presets(customs)
    return target_key, entry


def rename_user_preset(key: str, new_name: str, description: Optional[str] = None) -> dict:
    """Rename a saved custom preset."""
    label = new_name.strip()
    if not label:
        raise ValueError("Give the preset a name.")
    if key in get_presets():
        raise ValueError("Built-in presets can't be renamed.")
    customs = load_user_presets()
    if key not in customs:
        raise KeyError("That preset isn't there any more.")
    customs[key]["label"] = label
    if description is not None:
        customs[key]["description"] = description.strip()
    customs[key]["updated"] = time.time()
    _save_user_presets(customs)
    return customs[key]


def delete_user_preset(key: str) -> bool:
    """Delete a saved custom preset. Built-ins cannot be deleted."""
    if key in get_presets():
        raise ValueError("Built-in presets can't be deleted.")
    customs = load_user_presets()
    if key not in customs:
        return False
    del customs[key]
    _save_user_presets(customs)
    return True


def export_preset_payload(key: str) -> dict:
    """Serializable single-preset JSON object suitable for sharing with another PC."""
    all_p = list_all_presets()
    if key not in all_p:
        raise KeyError("Preset not found.")
    p = all_p[key]
    return {
        "format": "framealigner-preset",
        "version": PRESET_SCHEMA_VERSION,
        "label": p["label"],
        "description": p.get("description", ""),
        "config": strip_project_fields(p["config"]),
    }


def import_preset_payload(payload: dict, name_override: Optional[str] = None) -> tuple[str, dict]:
    """Validate and save a shared preset JSON object."""
    if not isinstance(payload, dict) or not isinstance(payload.get("config"), dict):
        raise ValueError("That file isn't a FrameAligner preset.")
    label = (name_override or payload.get("label") or payload.get("name") or "").strip()
    if not label:
        raise ValueError("The preset file has no name.")
    desc = str(payload.get("description") or "").strip()
    return save_user_preset(label, payload["config"], description=desc)
