"""
Dataset Curation Engine (Zero External Dependencies):
  1. Multi-Metric Sharpness & Cleanliness Scoring + Pareto Dominance Ranking
     (edge_sharpness, detail, blockiness, ringing, noise — from SRDC9 sharp_select)
  2. Paired Tiling:
       - Sharpness-NMS (integral |Laplacian| + greedy NMS + global percentile)
       - Uniform Grid (with configurable overlap)
  3. Diversity-Maximizing Validation Split (farthest-point 64-bit DCT pHash),
     held out: a validation frame appears in neither the training folders nor the tiles
  4. Multi-Episode Dataset Merger with full provenance manifest.json
"""

from __future__ import annotations

import hashlib
import math
import random
import shutil
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

from .color import apply_color_variant
from .config import ColorConfig, CurationConfig
from .utils import IMG_EXTS, JobCancelled, compute_phash, hamming_distance, image_size, imread_bgr, imwrite_image, write_json


# ============================================================================
# MULTI-METRIC SHARPNESS & CLEANLINESS RANKING (PARETO / SOFT-PARETO)
# ============================================================================

METRIC_HIGHER_BETTER = {
    "edge_sharpness": True,
    "detail": True,
    "blockiness": False,
    "ringing": False,
    "noise": False,
}


def _disk_kernel(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def compute_quality_metrics(hr_bgr: np.ndarray) -> Dict[str, float]:
    """
    Compute 5 full-resolution luma quality metrics (same math as SRDC9 sharp_select):
      - edge_sharpness (higher better): median normalized edge gradient
      - detail         (higher better): detail lost by 0.5x down/up round-trip on edges
      - blockiness     (lower better) : 8x8 MPEG/JPEG grid boundary gradient excess
      - ringing        (lower better) : high-pass energy beside edges vs on edges
      - noise          (lower better) : Immerkaer flat-region noise estimate
    """
    luma = cv2.cvtColor(hr_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    u8 = (luma * 255.0 + 0.5).astype(np.uint8)
    E8 = cv2.Canny(u8, 40, 120)
    E = E8 > 0
    gx = cv2.Sobel(luma, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(luma, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.hypot(gx, gy) / 4.0
    k5 = np.ones((5, 5), np.uint8)
    local_range = cv2.dilate(luma, k5) - cv2.erode(luma, k5)

    out: Dict[str, float] = {}
    min_px = 200

    # 1. Edge sharpness
    m = E & (local_range > 0.05)
    out["edge_sharpness"] = float(np.median(np.clip(grad[m] / local_range[m], 0.0, 2.0))) if int(m.sum()) >= min_px else float("nan")

    # 2. Detail (0.5x round-trip residual on edges)
    h, w = luma.shape
    small = cv2.resize(luma, (max(1, w // 2), max(1, h // 2)), interpolation=cv2.INTER_AREA)
    back = cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC)
    resid = np.abs(luma - back)
    zone = (cv2.dilate(E8, _disk_kernel(1)) > 0) & (local_range > 0.05)
    out["detail"] = float(resid[zone].mean() / (local_range[zone].mean() + 1e-6)) if int(zone.sum()) >= min_px else float("nan")

    # 3. Blockiness (8x8 grid excess)
    def _grid_excess(d: np.ndarray, axis: int) -> float:
        n = d.shape[axis]
        if n < 16:
            return 0.0
        vals = np.array([np.take(d, np.arange(o, n, 8), axis=axis).mean() for o in range(8)])
        return float(vals.max() / (float(np.median(vals)) + 1e-6) - 1.0)

    dh = np.abs(np.diff(luma, axis=1))
    dv = np.abs(np.diff(luma, axis=0))
    out["blockiness"] = 0.5 * (_grid_excess(dh, 1) + _grid_excess(dv, 0))

    # 4. Ringing (halo band 2..4px from edge vs on-edge)
    lap = np.abs(cv2.Laplacian(luma, cv2.CV_32F, ksize=3))
    near = cv2.dilate(E8, _disk_kernel(1)) > 0
    far = cv2.dilate(E8, _disk_kernel(4)) > 0
    band = far & ~near
    out["ringing"] = float(lap[band].mean() / (lap[E].mean() + 1e-6)) if (int(band.sum()) >= min_px and int(E.sum()) >= min_px) else float("nan")

    # 5. Noise (Immerkaer filter in flat regions)
    M = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float32)
    r_map = np.abs(cv2.filter2D(luma, cv2.CV_32F, M))
    not_edge = ~(cv2.dilate(E8, _disk_kernel(3)) > 0)
    flat = not_edge & (grad < 0.02)
    if int(flat.sum()) < 1000:
        flat = not_edge
    out["noise"] = float(math.sqrt(math.pi / 2.0) * r_map[flat].mean() / 6.0) if int(flat.sum()) >= min_px else float("nan")

    return out


def rank_pool_pareto(
    items_metrics: List[Dict[str, float]],
    cfg: CurationConfig,
) -> np.ndarray:
    """
    Compute unified ranking score (higher = better) across a pool of images
    using soft_pareto, strict pareto, or weighted mean percentile.
    """
    n = len(items_metrics)
    if n == 0:
        return np.empty(0, dtype=np.float64)
    if n == 1:
        return np.array([1.0], dtype=np.float64)

    weights = {
        "edge_sharpness": cfg.weight_edge_sharpness,
        "detail": cfg.weight_detail,
        "blockiness": cfg.weight_blockiness,
        "ringing": cfg.weight_ringing,
        "noise": cfg.weight_noise,
    }
    cols = list(METRIC_HIGHER_BETTER.keys())
    pct_mat = np.zeros((n, len(cols)), dtype=np.float64)
    w_vec = np.array([max(0.0, float(weights[c])) for c in cols], dtype=np.float64)

    for j, col in enumerate(cols):
        raw = np.array([m.get(col, float("nan")) for m in items_metrics], dtype=np.float64)
        good = raw if METRIC_HIGHER_BETTER[col] else -raw
        # A frame that can't be measured (no edges, nearly blank) ranks last, as in SRDC9
        good = np.where(np.isfinite(raw), good, -np.inf)
        pct_mat[np.argsort(good, kind="stable"), j] = np.linspace(0.0, 1.0, n)

    w_sum = float(w_vec.sum()) or 1.0
    weighted_mean = (pct_mat @ w_vec) / w_sum

    if cfg.ranking_method == "mean":
        return weighted_mean

    # Pareto dominance fraction against reference sample (fast vectorized broadcast)
    ref_n = min(n, 2000)
    if ref_n < n:
        rng = np.random.default_rng(0)
        ref = pct_mat[rng.choice(n, size=ref_n, replace=False)]
    else:
        ref = pct_mat

    dom_frac = np.zeros(n, dtype=np.float64)
    batch = 256
    for i0 in range(0, n, batch):
        sub = pct_mat[i0:i0 + batch]  # (B, M)
        # ref dominates sub if all >= and at least one >
        ge = np.all(ref[None, :, :] >= sub[:, None, :], axis=2)
        gt = np.any(ref[None, :, :] > sub[:, None, :], axis=2)
        dom_frac[i0:i0 + batch] = (ge & gt).mean(axis=1)

    if cfg.ranking_method == "pareto":
        return (1.0 - dom_frac) + 1e-4 * weighted_mean
    # soft_pareto (default)
    return weighted_mean * (1.0 - dom_frac)


# ============================================================================
# PAIRED TILING (SHARPNESS-NMS & UNIFORM GRID)
# ============================================================================

def _integral_laplacian(gray: np.ndarray) -> np.ndarray:
    lap = np.abs(cv2.Laplacian(gray, cv2.CV_32F)).astype(np.float64)
    return cv2.integral(lap)


def _tile_integral_score(integ: np.ndarray, r: int, c: int, size: int) -> float:
    return float(
        integ[r + size, c + size]
        - integ[r, c + size]
        - integ[r + size, c]
        + integ[r, c]
    )


def greedy_nms_tiles(
    hr_bgr: np.ndarray,
    hr_tile_size: int,
    stride: int,
    min_distance: int,
    max_tiles: int,
    local_factor: float,
) -> List[Tuple[int, int, float]]:
    """Select spatially diverse high-sharpness (r, c, score) tiles via integral |Laplacian| + NMS."""
    h, w = hr_bgr.shape[:2]
    if h < hr_tile_size or w < hr_tile_size:
        return []
    gray = cv2.cvtColor(hr_bgr, cv2.COLOR_BGR2GRAY)
    integ = _integral_laplacian(gray)
    cands = [
        (_tile_integral_score(integ, r, c, hr_tile_size), r, c)
        for r in range(0, h - hr_tile_size + 1, max(8, stride))
        for c in range(0, w - hr_tile_size + 1, max(8, stride))
    ]
    if not cands:
        return []
    cands.sort(reverse=True)
    peak = cands[0][0]
    floor = peak * local_factor
    min_d = min_distance if min_distance > 0 else hr_tile_size // 2

    selected: List[Tuple[int, int, float]] = []
    for sc, r, c in cands:
        if sc < floor or len(selected) >= max_tiles:
            break
        if not any(abs(r - sr) < min_d and abs(c - sc_c) < min_d for sr, sc_c, _ in selected):
            selected.append((r, c, sc))
    return selected


def grid_tiles_coords(h: int, w: int, tile_size: int, overlap: int) -> List[Tuple[int, int]]:
    """Return top-left (r, c) coordinates for uniform grid tiles fitting strictly inside (h, w)."""
    if h < tile_size or w < tile_size:
        return []
    stride = max(1, tile_size - overlap)
    ys = list(range(0, h - tile_size + 1, stride))
    xs = list(range(0, w - tile_size + 1, stride))
    if ys[-1] != h - tile_size:
        ys.append(h - tile_size)
    if xs[-1] != w - tile_size:
        xs.append(w - tile_size)
    return [(r, c) for r in ys for c in xs]


# ============================================================================
# DIVERSITY-MAXIMIZING VALIDATION SPLIT (FARTHEST-POINT 64-BIT PHASH)
# ============================================================================

def select_validation_indices(
    lr_paths: List[Path],
    val_size: int,
    method: str = "diversity",
    min_phash_dist: int = 8,
) -> List[int]:
    """Select indices of representative validation pairs."""
    n = len(lr_paths)
    if n == 0 or val_size <= 0:
        return []
    k = min(val_size, n)

    if method == "uniform":
        return sorted(set(int(i * n / k) for i in range(k)))
    if method == "random":
        rng = random.Random(42)
        return sorted(rng.sample(range(n), k))

    # Farthest-point pHash sampling
    hashes: List[Tuple[int, np.uint64]] = []
    for i, p in enumerate(lr_paths):
        im = imread_bgr(p)
        if im is not None:
            hashes.append((i, compute_phash(im)))
    if not hashes:
        return sorted(set(int(i * n / k) for i in range(k)))

    selected = [hashes[0]]
    chosen_set = {hashes[0][0]}
    while len(selected) < k:
        best_dist = -1
        best_item = None
        for item in hashes:
            if item[0] in chosen_set:
                continue
            d = min(hamming_distance(item[1], s[1]) for s in selected)
            if d > best_dist:
                best_dist = d
                best_item = item
        if best_item is None or best_dist < min_phash_dist:
            break
        selected.append(best_item)
        chosen_set.add(best_item[0])

    return sorted(s[0] for s in selected)


# ============================================================================
# FULL EXPORT / MERGE / RANK / TILE ORCHESTRATOR
# ============================================================================

@dataclass
class ExportSource:
    """One video's aligned folder. `kept` maps file name to record; None means every image counts."""
    pair_name: str
    folder: Path
    kept: Optional[Dict[str, dict]] = None


@dataclass
class ExportResult:
    export_dir: str
    scale: int = 0
    total_source_pairs: int = 0
    kept_after_ranking: int = 0
    train_pairs: int = 0
    val_pairs: int = 0
    tiles_created: int = 0
    skipped: int = 0                 # unreadable, or HR not an exact multiple of LR
    cross_video_dupes_removed: int = 0
    variants: List[str] = field(default_factory=list)
    manifest_path: str = ""
    top_frame: Optional[dict] = None

    def to_dict(self) -> dict:
        return asdict(self)


def free_export_dir(wanted: Path) -> Path:
    """The folder itself if it's new or empty, otherwise the first unused numbered one next to it."""
    cand, k = wanted, 2
    while cand.exists() and (not cand.is_dir() or any(cand.iterdir())):
        cand, k = wanted.with_name(f"{wanted.name}_{k}"), k + 1
    return cand


def _pair_scale(lr_path: Path, hr_path: Path) -> Optional[int]:
    """The real HR/LR scale, read from the images. None if HR isn't an exact multiple of LR."""
    lr, hr = image_size(lr_path), image_size(hr_path)
    if not lr or not hr or min(lr) < 1:
        return None
    s = hr[0] // lr[0]
    return s if s >= 1 and hr == (lr[0] * s, lr[1] * s) else None


def _collect_items(sources: List[ExportSource], res: ExportResult) -> List[dict]:
    items = []
    scales: Dict[int, List[str]] = defaultdict(list)
    for src in sources:
        lr_dir, hr_dir = src.folder / "LR", src.folder / "HR"
        if not lr_dir.is_dir() or not hr_dir.is_dir():
            continue
        for lr_p in sorted(p for p in lr_dir.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXTS):
            if src.kept is not None and lr_p.name not in src.kept:
                continue
            hr_p = hr_dir / lr_p.name
            if not hr_p.exists():
                continue
            s = _pair_scale(lr_p, hr_p)
            if s is None:
                res.skipped += 1
                continue
            if src.pair_name not in scales[s]:
                scales[s].append(src.pair_name)
            items.append({
                "pair_name": src.pair_name, "orig_name": lr_p.name, "folder": src.folder,
                "lr_path": lr_p, "hr_path": hr_p, "record": (src.kept or {}).get(lr_p.name, {}),
            })
    if len(scales) > 1:
        groups = "; ".join(f"{', '.join(names)} at {s}x" for s, names in sorted(scales.items()))
        raise ValueError(
            f"These videos were aligned at different scales ({groups}), so they can't share one dataset. "
            "Align them again with the same scale, or untick some on the Videos page."
        )
    res.scale = next(iter(scales), 0)
    return items


def _name_items(items: List[dict], scheme: str) -> None:
    used = set()
    for idx, it in enumerate(items, start=1):
        stem, prefix = Path(it["orig_name"]).stem, it["pair_name"]
        if scheme == "sequential":
            name = f"{idx:06d}"
        elif scheme == "hash":
            name = _file_md5_short(it["lr_path"])
        else:
            name = stem if stem.startswith(prefix + "_") else f"{prefix}_{stem}"
        # Windows ignores case, and two identical frames share a hash: never let one replace another
        base, k = name, 2
        while name.lower() in used:
            name, k = f"{base}_{k}", k + 1
        used.add(name.lower())
        it["name"] = f"{name}.png"


def _write_variant(it: dict, variant: str, dst: Path, color: ColorConfig) -> None:
    """Copy the regraded image, or make it now if it's missing or came from another method."""
    src = it["folder"] / variant / it["orig_name"]
    made_with = (it["record"].get("color") or {}).get(variant, {}).get("method", color.method)
    if src.is_file() and made_with == color.method:
        shutil.copyfile(src, dst)
        return
    lr, hr = imread_bgr(it["lr_path"]), imread_bgr(it["hr_path"])
    if lr is None or hr is None:
        raise OSError(f"Could not read {it['lr_path'].name} from {it['pair_name']}")
    imwrite_image(dst, apply_color_variant(lr, hr, variant, color)[0])


def _file_md5_short(path: Path, n: int = 10) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


def export_dataset(
    sources: List[ExportSource],
    export_dir: Path,
    cfg: CurationConfig,
    color: Optional[ColorConfig] = None,
    progress_cb: Optional[Callable[[str, float], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> ExportResult:
    """
    Merge kept pairs across videos, rank them, hold out a validation set, cut paired
    tiles from the training frames and write manifest.json.

    Writes into a new or empty folder only. If it fails or is stopped, the half-made
    dataset is removed again, so what's there is always complete.
    """
    if export_dir.exists() and (not export_dir.is_dir() or any(export_dir.iterdir())):
        raise ValueError(f"{export_dir} already has files in it. Choose an empty folder.")
    new_folder = not export_dir.exists()
    export_dir.mkdir(parents=True, exist_ok=True)
    try:
        return _export(sources, export_dir, cfg, color or ColorConfig(enable_variants=False), progress_cb, cancel_check)
    except BaseException:
        # Everything in here was written by this call: the folder was empty a moment ago
        for p in list(export_dir.iterdir()):
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        if new_folder:
            shutil.rmtree(export_dir, ignore_errors=True)
        raise


def _small_norm_luma(img_bgr: np.ndarray) -> Optional[np.ndarray]:
    g = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(g, (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32)
    s = float(small.std())
    if s < 3.0:
        return None
    return (small - float(small.mean())) / s


def _hr_sharpness(path: Path) -> float:
    im = imread_bgr(path)
    if im is None:
        return 0.0
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    if g.shape[1] > 512:
        sc = 512.0 / g.shape[1]
        g = cv2.resize(g, (512, max(1, int(round(g.shape[0] * sc)))), interpolation=cv2.INTER_AREA)
    return float(np.mean(np.abs(cv2.Laplacian(g, cv2.CV_32F))))


def _dedupe_across_videos(items: List[dict], phash_thr: int, min_ncc: float, step) -> tuple[List[dict], int]:
    """
    Drop frames that look the same across DIFFERENT videos (recaps, flashbacks, repeated OPs/EDs),
    keeping only the sharpest copy of each repeated scene.
    Confirms pHash hits with a quick 64x36 normalized luma NCC check so dark shots never collide.
    """
    if phash_thr < 0 or len({it["pair_name"] for it in items}) < 2:
        return items, 0
    kept: List[dict] = []
    # Track [pair_name, phash, small_luma, sharpness] per surviving entry
    kept_sigs: List[list] = []
    removed = 0
    for i, it in enumerate(items):
        if i % 16 == 0:
            step("Checking for duplicates across episodes", 0.28 + 0.03 * i / max(1, len(items)))
        im = imread_bgr(it["lr_path"])
        if im is None:
            kept.append(it)
            kept_sigs.append([it["pair_name"], np.uint64(0), None, -1.0])
            continue
        ph = compute_phash(im)
        nl = _small_norm_luma(im)
        dup_idx = -1
        for ki, (k_pair, k_ph, k_nl, _) in enumerate(kept_sigs):
            if k_pair == it["pair_name"]:
                continue
            if hamming_distance(ph, k_ph) <= phash_thr:
                if nl is None or k_nl is None:
                    dup_idx = ki
                    break
                if float(np.mean(nl * k_nl)) >= min_ncc:
                    dup_idx = ki
                    break
        if dup_idx >= 0:
            # Keep whichever copy is sharper
            if kept_sigs[dup_idx][3] < 0:
                kept_sigs[dup_idx][3] = _hr_sharpness(kept[dup_idx]["hr_path"])
            cur_sharp = _hr_sharpness(it["hr_path"])
            if cur_sharp > kept_sigs[dup_idx][3]:
                kept[dup_idx] = it
                kept_sigs[dup_idx] = [it["pair_name"], ph, nl, cur_sharp]
            removed += 1
        else:
            kept.append(it)
            kept_sigs.append([it["pair_name"], ph, nl, -1.0])
    return kept, removed


def _export(sources, export_dir, cfg, color, progress_cb, cancel_check) -> ExportResult:
    def step(msg: str, frac: float) -> None:
        if cancel_check and cancel_check():
            raise JobCancelled()
        if progress_cb:
            progress_cb(msg, frac)

    res = ExportResult(export_dir=str(export_dir))
    step("Checking frames", 0.0)
    items = _collect_items(sources, res)
    res.total_source_pairs = len(items)
    res.variants = ["HR", "LR", *(v for v in color.variants if color.enable_variants and v != "HR")]
    if not items:
        raise ValueError("No kept frames to export.")

    # 1. Score and sort sharpest-first, dedupe across episodes (keeping sharpest), then keep top fraction
    if cfg.enable_quality_ranking and len(items) > 1:
        metrics_list = []
        for i, it in enumerate(items):
            step("Scoring image sharpness and cleanliness", 0.26 * i / len(items))
            hr_im = imread_bgr(it["hr_path"])
            metrics_list.append(compute_quality_metrics(hr_im) if hr_im is not None else {})
        for it, sc in zip(items, rank_pool_pareto(metrics_list, cfg)):
            it["rank_score"] = float(sc)
        items.sort(key=lambda x: -x["rank_score"])

    if cfg.dedupe_across_videos and len(items) > 1:
        items, res.cross_video_dupes_removed = _dedupe_across_videos(
            items, cfg.cross_video_phash_threshold, cfg.cross_video_min_ncc, step,
        )

    if cfg.enable_quality_ranking and len(items) > 1:
        items = items[:max(1, math.ceil(len(items) * float(np.clip(cfg.keep_fraction, 0.05, 1.0)) - 1e-9))]
    res.kept_after_ranking = len(items)
    if items:
        res.top_frame = {"pair_name": items[0]["pair_name"], "filename": items[0]["orig_name"]}
    _name_items(items, cfg.naming_scheme)

    # 2. Hold out validation frames, at most a fifth so a small dataset keeps enough to train on
    val_idxs: List[int] = []
    if cfg.create_validation_set:
        step("Choosing validation frames", 0.31)
        val_idxs = select_validation_indices(
            [it["lr_path"] for it in items], min(cfg.val_size, len(items) // 5),
            method=cfg.val_method, min_phash_dist=cfg.val_min_phash_distance,
        )
    held_out = set(val_idxs)
    val = [items[i] for i in val_idxs]
    train = [it for i, it in enumerate(items) if i not in held_out]
    for k, it in enumerate(val, start=1):
        it["name"] = f"val_{k:03d}.png"
    res.val_pairs, res.train_pairs = len(val), len(train)

    # 3. Write the full frames
    for part in ([export_dir, export_dir / "VAL"] if val else [export_dir]):
        for v in res.variants:
            (part / v).mkdir(parents=True, exist_ok=True)
    for i, (root, it) in enumerate([(export_dir, t) for t in train] + [(export_dir / "VAL", t) for t in val]):
        step("Copying frames", 0.35 + 0.25 * i / len(items))
        shutil.copyfile(it["lr_path"], root / "LR" / it["name"])
        shutil.copyfile(it["hr_path"], root / "HR" / it["name"])
        for v in res.variants:
            if v not in ("HR", "LR"):
                _write_variant(it, v, root / v / it["name"], color)

    # 4. Cut tiles from the training frames
    if cfg.enable_tiling:
        res.tiles_created = _write_tiles(export_dir, [it["name"] for it in train], res, cfg, step)

    # 5. Say where every image came from
    if cfg.generate_manifest:
        def origin(it: dict) -> dict:
            d = {"source_pair": it["pair_name"], "original_name": it["orig_name"]}
            if "rank_score" in it:
                d["rank_score"] = round(it["rank_score"], 4)
            return d

        mpath = export_dir / "manifest.json"
        res.manifest_path = str(mpath)
        write_json(mpath, {
            "created": datetime.now().isoformat(),
            "scale": res.scale,
            "summary": res.to_dict(),
            "files": {it["name"]: origin(it) for it in train},
            "validation": {it["name"]: origin(it) for it in val},
        })

    if progress_cb:
        progress_cb("Dataset export complete", 1.0)
    return res


def _write_tiles(export_dir: Path, names: List[str], res: ExportResult, cfg: CurationConfig, step) -> int:
    scale = res.scale
    tiles_dir = export_dir / "TILES"
    for v in res.variants:
        (tiles_dir / v).mkdir(parents=True, exist_ok=True)
    lr_ts = max(16, int(cfg.hr_tile_size) // scale)
    hr_ts = lr_ts * scale  # always an exact multiple

    # Where to cut, in LR pixels, so LR and HR tiles cover exactly the same picture
    spots: List[Tuple[str, List[Tuple[str, int, int]]]] = []
    if cfg.tile_mode == "sharpness_nms":
        cands: List[Tuple[str, int, int, float]] = []
        stride = max(scale, (cfg.tile_stride // scale) * scale)
        for i, name in enumerate(names):
            step("Finding the sharpest areas", 0.60 + 0.15 * i / len(names))
            hr_im = imread_bgr(export_dir / "HR" / name)
            if hr_im is None:
                raise OSError(f"Could not read back {name}")
            cands += [(name, r // scale, c // scale, sc) for r, c, sc in greedy_nms_tiles(
                hr_im, hr_ts, stride=stride, min_distance=cfg.tile_min_distance,
                max_tiles=cfg.tile_max_per_image, local_factor=cfg.tile_local_factor,
            )]
        floor = float(np.percentile([t[3] for t in cands], cfg.tile_global_percentile)) if cands else 0.0
        by_img: Dict[str, List[Tuple[str, int, int]]] = defaultdict(list)
        for name, r, c, sc in cands:
            if sc >= floor:
                by_img[name].append((f"{r * scale}_{c * scale}", r, c))
        spots = list(by_img.items())
    else:
        for name in names:
            w, h = image_size(export_dir / "LR" / name)
            spots.append((name, [(f"tile{k:03d}", r, c) for k, (r, c) in enumerate(grid_tiles_coords(h, w, lr_ts, cfg.tile_overlap))]))

    count = 0
    for i, (name, coords) in enumerate(spots):
        step("Writing tiles", 0.75 + 0.24 * i / len(spots))
        imgs = {v: imread_bgr(export_dir / v / name) for v in res.variants}
        for v, im in imgs.items():
            if im is None:
                raise OSError(f"Could not read back {v}/{name}")
            k = 1 if v.startswith("LR") else scale
            for label, r, c in coords:
                imwrite_image(tiles_dir / v / f"{Path(name).stem}_{label}.png", im[r * k:r * k + lr_ts * k, c * k:c * k + lr_ts * k])
        count += len(coords)
    return count
