"""
Advisory local VLM visual quality check (Step 5, v1.6.0).

Samples ~5% of kept frames per video (min 10, max 100) using a 50/50 mix of:
  - borderline kept frames (lowest align NCC, highest ghost score, highest misplaced_pct)
  - uniformly spaced random kept frames

Sends a composite inspection image (LR | HR | enhanced diff map | detail close-up) to a
user-chosen vision model running locally via Ollama (with thinking disabled and strict JSON
schema) or any OpenAI-compatible local server (LM Studio, vLLM, llama.cpp).

Strictly advisory: never quarantines automatically. Frees RAFT VRAM before running and
unloads the Ollama model (`keep_alive: 0`) on exit so queued alignment jobs never OOM.
"""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

from .aligner import unload_raft_model
from .config import VideoPairSpec
from .utils import JobCancelled, encode_jpeg_bytes, imread_bgr, write_json
from .workspace import ProjectWorkspace

AI_SETTINGS_FILE = Path.home() / ".framealigner_ai.json"

VERDICTS = ("ok", "misaligned", "different_picture", "ghosting", "warped", "damaged", "unsure")

_PROMPT = (
    "You are auditing an aligned super-resolution training pair.\n"
    "The image shows 4 panels:\n"
    "  Top-left: LR (low-res source)\n"
    "  Top-right: HR (high-res target)\n"
    "  Bottom-left: Enhanced difference map (bright = mismatch)\n"
    "  Bottom-right: Close-up detail crop (LR left, HR right)\n\n"
    "Judge whether LR and HR show the exact same moment and are cleanly aligned.\n"
    "Ignore normal low-res blur, noise, film grain, or slight colour/brightness differences.\n"
    "Flag only clear defects: misaligned, different_picture (wrong frame, different credits/text, "
    "missing/moved object), ghosting (double image/blend), warped (bent lines/smear), or damaged.\n"
    "Respond ONLY with JSON matching: "
    '{"verdict": "ok|misaligned|different_picture|ghosting|warped|damaged|unsure", '
    '"confidence": 0.0_to_1.0, "reason": "one short plain sentence"}'
)

_OLLAMA_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "confidence", "reason"],
}


def default_ai_settings() -> dict:
    return {
        "provider": "ollama",           # ollama | openai_compat
        "endpoint": "http://127.0.0.1:11434",
        "model": "",                    # user types their own model name
        "sample_fraction": 0.05,
        "min_per_video": 10,
        "max_per_video": 100,
        "timeout_sec": 120,
    }


def load_ai_settings() -> dict:
    out = default_ai_settings()
    try:
        with open(AI_SETTINGS_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for k in out:
                if k in raw:
                    out[k] = raw[k]
    except (OSError, ValueError):
        pass
    out["provider"] = "openai_compat" if out.get("provider") == "openai_compat" else "ollama"
    out["endpoint"] = str(out.get("endpoint") or "http://127.0.0.1:11434").strip().rstrip("/")
    out["model"] = str(out.get("model") or "").strip()
    out["sample_fraction"] = float(np.clip(float(out.get("sample_fraction") or 0.05), 0.01, 1.0))
    out["min_per_video"] = max(1, int(out.get("min_per_video") or 10))
    out["max_per_video"] = max(out["min_per_video"], int(out.get("max_per_video") or 100))
    out["timeout_sec"] = max(10, int(out.get("timeout_sec") or 120))
    return out


def save_ai_settings(patch: dict) -> dict:
    cur = load_ai_settings()
    for k in cur:
        if k in patch:
            cur[k] = patch[k]
    write_json(AI_SETTINGS_FILE, cur)
    return load_ai_settings()


def _http_json(url: str, payload: Optional[dict] = None, timeout: float = 15.0) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "FrameAligner/1.6"},
        method="POST" if data is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def test_ai_connection(settings: Optional[dict] = None) -> dict:
    """Check whether the configured local Ollama or OpenAI-compatible server is reachable."""
    cfg = settings or load_ai_settings()
    endpoint = str(cfg.get("endpoint") or "").strip().rstrip("/")
    provider = cfg.get("provider", "ollama")
    if not endpoint:
        return {"ok": False, "detail": "Enter the local server address first."}
    try:
        if provider == "ollama":
            data = _http_json(f"{endpoint}/api/tags", timeout=8.0)
            models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            return {"ok": True, "models": models, "detail": f"Connected to Ollama ({len(models)} installed model(s))."}
        # OpenAI-compatible (/v1/models)
        base = endpoint if endpoint.endswith("/v1") else f"{endpoint}/v1"
        data = _http_json(f"{base}/models", timeout=8.0)
        models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
        return {"ok": True, "models": models, "detail": f"Connected to local server ({len(models)} model(s))."}
    except Exception as exc:
        return {"ok": False, "models": [], "detail": f"Could not reach {endpoint}: {exc}"}


def unload_ollama_model(endpoint: str, model: str) -> None:
    """Ask Ollama to unload the model from VRAM immediately (keep_alive=0)."""
    if not endpoint or not model:
        return
    try:
        _http_json(
            f"{endpoint.rstrip('/')}/api/generate",
            {"model": model, "prompt": "", "keep_alive": 0, "stream": False},
            timeout=10.0,
        )
    except Exception:
        pass


# ============================================================================
# RISK-STRATIFIED SAMPLING & COMPOSITE INSPECTION IMAGE
# ============================================================================

def _num(val, default: float) -> float:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    return default


def _risk_score(rec: dict) -> float:
    """Higher score = more borderline kept frame (more valuable for VLM audit)."""
    align = rec.get("align") if isinstance(rec.get("align"), dict) else {}
    qc = rec.get("qc") if isinstance(rec.get("qc"), dict) else {}
    ncc = _num(align.get("ncc_after"), 0.95)
    ghost = _num(qc.get("ghost_score"), 0.0)
    misplaced = _num(qc.get("misplaced_pct"), 0.0)
    # In real QC records, content_score is a dict: {"moved", "far_off", "only_lr", "only_hr", "density"}
    cs = qc.get("content_score")
    if isinstance(cs, dict):
        content_risk = (
            _num(cs.get("moved"), 0.0) * 0.4
            + _num(cs.get("far_off"), 0.0) * 0.03
            + _num(cs.get("density"), 0.0) * 0.05
        )
    else:
        content_risk = (1.0 - _num(cs, 0.95)) * 2.0
    return (1.0 - ncc) * 2.5 + ghost * 3.0 + misplaced * 0.12 + content_risk


def select_ai_sample(
    records: List[dict],
    fraction: float = 0.05,
    min_n: int = 10,
    max_n: int = 100,
) -> List[Tuple[dict, str]]:
    """
    Choose ~5% of kept frames (clamped to [min_n, max_n] and available count):
      - Half borderline kept frames (highest risk score)
      - Half uniformly spaced random frames across the remainder
    """
    kept = [r for r in records if r.get("status") == "kept" and r.get("filename")]
    if not kept:
        return []
    target = min(len(kept), max(min_n, min(max_n, int(round(len(kept) * fraction)))))
    if target >= len(kept):
        return [(r, "all") for r in kept]

    n_risk = target // 2
    n_rand = target - n_risk

    ranked = sorted(kept, key=_risk_score, reverse=True)
    risk_pick = ranked[:n_risk]
    picked_names = {r["filename"] for r in risk_pick}
    rest = [r for r in kept if r["filename"] not in picked_names]

    rand_pick: List[dict] = []
    if rest and n_rand > 0:
        idxs = np.linspace(0, len(rest) - 1, min(n_rand, len(rest)), dtype=int)
        seen_idx = set()
        for i in idxs:
            ii = int(i)
            if ii not in seen_idx:
                seen_idx.add(ii)
                rand_pick.append(rest[ii])

    return [(r, "borderline") for r in risk_pick] + [(r, "random") for r in rand_pick]


def build_ai_composite(lr_bgr: np.ndarray, hr_bgr: np.ndarray, tile_w: int = 480) -> bytes:
    """
    Build a 2x2 inspection JPEG:
      [ LR (Source)       | HR (Target)        ]
      [ Enhanced Diff Map | Detail Close-up    ]
    """
    lh, lw = lr_bgr.shape[:2]
    tile_h = max(180, min(360, int(round(tile_w * lh / max(1, lw)))))

    lr_r = cv2.resize(lr_bgr, (tile_w, tile_h), interpolation=cv2.INTER_CUBIC)
    hr_r = cv2.resize(hr_bgr, (tile_w, tile_h), interpolation=cv2.INTER_AREA)

    # Enhanced difference map (luma-normalized so mild grade shifts don't scream)
    lr_f = lr_r.astype(np.float32)
    hr_f = hr_r.astype(np.float32)
    for ch in range(3):
        ls, hs = float(lr_f[:, :, ch].std()), float(hr_f[:, :, ch].std())
        if ls > 2.0 and hs > 2.0:
            lr_f[:, :, ch] = (lr_f[:, :, ch] - float(lr_f[:, :, ch].mean())) * (hs / ls) + float(hr_f[:, :, ch].mean())
    diff = np.abs(lr_f - hr_f).mean(axis=2)
    diff_map = cv2.applyColorMap(np.clip(diff * 4.5, 0, 255).astype(np.uint8), cv2.COLORMAP_INFERNO)

    # Close-up of highest-detail region (25% patch, LR on left half, HR on right half)
    gray = cv2.cvtColor(hr_r, cv2.COLOR_BGR2GRAY)
    lap = np.abs(cv2.Laplacian(gray, cv2.CV_32F))
    pw, ph = max(48, tile_w // 4), max(48, tile_h // 4)
    integ = cv2.integral(lap.astype(np.float64))
    best_sc, best_r, best_c = -1.0, 0, 0
    for r in range(0, max(1, tile_h - ph), 12):
        for c in range(0, max(1, tile_w - pw), 12):
            sc = float(integ[r + ph, c + pw] - integ[r, c + pw] - integ[r + ph, c] + integ[r, c])
            if sc > best_sc:
                best_sc, best_r, best_c = sc, r, c
    crop_lr = cv2.resize(lr_r[best_r:best_r + ph, best_c:best_c + pw], (tile_w // 2, tile_h), interpolation=cv2.INTER_NEAREST)
    crop_hr = cv2.resize(hr_r[best_r:best_r + ph, best_c:best_c + pw], (tile_w - tile_w // 2, tile_h), interpolation=cv2.INTER_AREA)
    closeup = np.hstack([crop_lr, crop_hr])
    cv2.line(closeup, (tile_w // 2, 0), (tile_w // 2, tile_h), (255, 255, 255), 1)

    def label(panel: np.ndarray, text: str) -> np.ndarray:
        out = panel.copy()
        cv2.rectangle(out, (0, 0), (len(text) * 9 + 18, 26), (20, 20, 20), -1)
        cv2.putText(out, text, (8, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (240, 240, 240), 1, cv2.LINE_AA)
        return out

    top = np.hstack([label(lr_r, "LR (Source)"), label(hr_r, "HR (Target)")])
    bot = np.hstack([label(diff_map, "Difference Map"), label(closeup, "Detail Zoom: LR | HR")])
    grid = np.vstack([top, bot])
    return encode_jpeg_bytes(grid, quality=88)


# ============================================================================
# VLM CALL & RESPONSE PARSER
# ============================================================================

def parse_vlm_response(text: str) -> dict:
    """Defensively parse structured verdict JSON from any VLM output."""
    raw = (text or "").strip()
    # Strip markdown code fences if present
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I | re.S).strip()
    obj = None
    try:
        obj = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, flags=re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
            except ValueError:
                obj = None

    if not isinstance(obj, dict):
        return {"verdict": "unsure", "confidence": 0.0, "reason": (raw[:160] or "Model did not return JSON.")}

    verdict = str(obj.get("verdict") or "unsure").strip().lower().replace(" ", "_")
    if verdict not in VERDICTS:
        verdict = "unsure"
    try:
        conf = float(np.clip(float(obj.get("confidence", 0.5)), 0.0, 1.0))
    except (TypeError, ValueError):
        conf = 0.5
    reason = str(obj.get("reason") or "").strip()[:240]
    return {"verdict": verdict, "confidence": round(conf, 2), "reason": reason}


def query_vlm(image_jpeg: bytes, settings: dict) -> dict:
    """Send one composite image to Ollama or an OpenAI-compatible local server."""
    endpoint = str(settings.get("endpoint") or "").strip().rstrip("/")
    model = str(settings.get("model") or "").strip()
    provider = settings.get("provider", "ollama")
    timeout = float(settings.get("timeout_sec") or 120)
    if not model:
        raise ValueError("Type a model name in AI check settings before running.")

    b64 = base64.b64encode(image_jpeg).decode("ascii")
    if provider == "ollama":
        payload = {
            "model": model,
            "stream": False,
            "think": False,  # disables slow reasoning on thinking models (e.g. Qwen3-VL)
            "format": _OLLAMA_SCHEMA,
            "messages": [
                {"role": "user", "content": _PROMPT, "images": [b64]},
            ],
            "options": {"temperature": 0.1},
        }
        data = _http_json(f"{endpoint}/api/chat", payload, timeout=timeout)
        content = ((data.get("message") or {}).get("content")) or data.get("response") or ""
        return parse_vlm_response(content)

    # OpenAI-compatible (LM Studio, vLLM, llama.cpp)
    base = endpoint if endpoint.endswith("/v1") else f"{endpoint}/v1"
    payload = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": 200,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _PROMPT},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            }
        ],
    }
    data = _http_json(f"{base}/chat/completions", payload, timeout=timeout)
    choices = data.get("choices") or []
    content = ((choices[0].get("message") or {}).get("content")) if choices else ""
    return parse_vlm_response(content)


# ============================================================================
# PROJECT AI CHECK RUNNER & REPORT STORAGE
# ============================================================================

def ai_report_path(ws: ProjectWorkspace) -> Path:
    return ws.root / "ai_check.json"


def load_ai_report(ws: ProjectWorkspace) -> Optional[dict]:
    p = ai_report_path(ws)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save_ai_report(ws: ProjectWorkspace, report: dict) -> None:
    write_json(ai_report_path(ws), report)


def resolve_ai_item(ws: ProjectWorkspace, pair_name: str, filename: str, action: str) -> dict:
    """User triage on an AI-flagged pair: 'quarantine' moves the frame; 'dismiss' marks it fine."""
    if action not in ("quarantine", "dismiss"):
        raise ValueError("Action must be 'quarantine' or 'dismiss'.")
    report = load_ai_report(ws)
    if not report:
        raise FileNotFoundError("No AI check report exists for this project.")
    if action == "quarantine":
        ws.set_quarantined(pair_name, [filename], True)
    found = False
    for it in report.get("items", []):
        if it.get("pair_name") == pair_name and it.get("filename") == filename:
            it["resolution"] = "quarantined" if action == "quarantine" else "dismissed"
            found = True
    if not found:
        raise KeyError("Frame not found in the AI check report.")
    save_ai_report(ws, report)
    return report


def run_ai_check_for_project(
    ws: ProjectWorkspace,
    pairs: List[VideoPairSpec],
    settings: Optional[dict] = None,
    progress_cb: Optional[Callable[[str, float], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    item_cb: Optional[Callable[[dict, dict], None]] = None,
) -> dict:
    """
    Run advisory VLM visual audit over sampled kept frames across `pairs`.
    Frees RAFT VRAM before starting and unloads Ollama when finished.
    """
    cfg = settings or load_ai_settings()
    if not cfg.get("model"):
        raise ValueError("Type a vision model name on the AI check page before starting.")

    # Gather samples across all selected videos first
    work: List[Tuple[VideoPairSpec, dict, str]] = []
    for p in pairs:
        recs = list(ws.kept_records(p.name).values())
        for rec, sample_reason in select_ai_sample(
            recs,
            fraction=cfg["sample_fraction"],
            min_n=cfg["min_per_video"],
            max_n=cfg["max_per_video"],
        ):
            work.append((p, rec, sample_reason))

    if not work:
        raise ValueError("No kept frames to check yet. Align at least one video first.")

    # Release RAFT from GPU before loading the local VLM
    unload_raft_model()

    t0 = time.time()
    items: List[dict] = []
    per_video: Dict[str, dict] = {}
    errors = 0

    try:
        for i, (pair, rec, sample_reason) in enumerate(work):
            if cancel_check and cancel_check():
                raise JobCancelled()
            fn = rec["filename"]
            if progress_cb:
                progress_cb(f"Checking {pair.name} ({i + 1}/{len(work)})", i / len(work))
            base = ws.aligned_dir(pair.name)
            lr = imread_bgr(base / "LR" / fn)
            hr = imread_bgr(base / "HR" / fn)
            if lr is None or hr is None:
                continue
            comp = build_ai_composite(lr, hr)
            try:
                ans = query_vlm(comp, cfg)
            except Exception as exc:
                errors += 1
                ans = {"verdict": "unsure", "confidence": 0.0, "reason": f"Model error: {exc}"}

            flagged = ans["verdict"] not in ("ok",)
            entry = {
                "pair_id": pair.id,
                "pair_name": pair.name,
                "filename": fn,
                "t_lr": rec.get("t_lr"),
                "sample_reason": sample_reason,
                "verdict": ans["verdict"],
                "confidence": ans["confidence"],
                "reason": ans["reason"],
                "flagged": flagged,
                "resolution": "pending" if flagged else "ok",
                "align_ncc": (rec.get("align") or {}).get("ncc_after"),
                "ghost_score": (rec.get("qc") or {}).get("ghost_score"),
            }
            items.append(entry)
            pv = per_video.setdefault(pair.name, {"pair_name": pair.name, "checked": 0, "ok": 0, "flagged": 0, "verdicts": {}})
            pv["checked"] += 1
            if flagged:
                pv["flagged"] += 1
            else:
                pv["ok"] += 1
            pv["verdicts"][ans["verdict"]] = pv["verdicts"].get(ans["verdict"], 0) + 1
            if item_cb:
                ok_so_far = sum(1 for x in items if not x["flagged"])
                fl_so_far = len(items) - ok_so_far
                item_cb(entry, {
                    "checked": len(items),
                    "ok": ok_so_far,
                    "flagged": fl_so_far,
                    "errors": errors,
                    "total": len(work),
                })
    finally:
        if cfg.get("provider") == "ollama":
            unload_ollama_model(cfg.get("endpoint", ""), cfg.get("model", ""))

    for pv in per_video.values():
        pv["pass_rate"] = round(pv["ok"] / max(1, pv["checked"]), 4)

    checked = len(items)
    flagged_n = sum(1 for it in items if it["flagged"])
    agreed = sum(1 for it in items if not it["flagged"])  # all sampled frames were kept by FrameAligner

    report = {
        "updated": time.time(),
        "elapsed_sec": round(time.time() - t0, 1),
        "provider": cfg["provider"],
        "endpoint": cfg["endpoint"],
        "model": cfg["model"],
        "checked": checked,
        "ok": agreed,
        "flagged": flagged_n,
        "errors": errors,
        "pass_rate": round(agreed / max(1, checked), 4),
        "agreement_rate": round(agreed / max(1, checked), 4),
        "per_video": sorted(per_video.values(), key=lambda x: x["pass_rate"]),
        "items": items,
    }
    save_ai_report(ws, report)
    if progress_cb:
        progress_cb(f"Checked {checked} pairs, {flagged_n} flagged", 1.0)
    return report
