"""
Dataset Curation Engine (Zero External Dependencies):
  1. Multi-Metric Sharpness & Cleanliness Scoring + Pareto Dominance Ranking
     (edge_sharpness, detail, blockiness, ringing, noise — from SRDC9 sharp_select)
  2. Paired Tiling:
       - Sharpness-NMS (integral |Laplacian| + greedy NMS + global percentile)
       - Uniform Grid (with configurable overlap)
  3. Diversity-Maximizing Validation Split (farthest-point 64-bit DCT pHash)
  4. Multi-Episode Dataset Merger with full provenance manifest.json
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

from .config import CurationConfig
from .utils import IMG_EXTS, compute_phash, hamming_distance, imread_bgr, imwrite_image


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
        valid = np.isfinite(raw)
        if not valid.any():
            pct_mat[:, j] = 0.5
            continue
        # Impute missing with median
        med = float(np.median(raw[valid]))
        raw = np.where(valid, raw, med)
        # Convert to [0, 1] percentile where higher is ALWAYS better
        order = np.argsort(raw)
        ranks = np.empty(n, dtype=np.float64)
        ranks[order] = np.linspace(0.0, 1.0, n)
        pct_mat[:, j] = ranks if METRIC_HIGHER_BETTER[col] else (1.0 - ranks)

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
class ExportResult:
    export_dir: str
    total_source_pairs: int = 0
    kept_after_ranking: int = 0
    tiles_created: int = 0
    val_pairs: int = 0
    variants: List[str] = field(default_factory=list)
    manifest_path: str = ""

    def to_dict(self) -> dict:
        return {
            "export_dir": self.export_dir,
            "total_source_pairs": self.total_source_pairs,
            "kept_after_ranking": self.kept_after_ranking,
            "tiles_created": self.tiles_created,
            "val_pairs": self.val_pairs,
            "variants": self.variants,
            "manifest_path": self.manifest_path,
        }


def _file_md5_short(path: Path, n: int = 10) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


def export_dataset(
    aligned_dirs: List[Tuple[str, Path]],  # list of (pair_name, aligned_folder_with_LR_HR)
    export_dir: Path,
    scale: int,
    cfg: CurationConfig,
    progress_cb: Optional[Callable[[str, float], None]] = None,
) -> ExportResult:
    """
    Merge all non-quarantined aligned pairs across episodes, optionally rank &
    filter via Pareto quality metrics, create synced tiles, split VAL set,
    and write manifest.json.
    """
    export_dir.mkdir(parents=True, exist_ok=True)
    res = ExportResult(export_dir=str(export_dir))

    # 1. Discover all active pairs & variant folders
    items = []
    all_variants = set()
    for pair_name, folder in aligned_dirs:
        lr_dir = folder / "LR"
        hr_dir = folder / "HR"
        if not lr_dir.is_dir() or not hr_dir.is_dir():
            continue
        variants_here = {}
        for sub in folder.iterdir():
            if sub.is_dir() and (sub.name in ("LR", "HR") or sub.name.startswith(("HR_", "LR_"))):
                variants_here[sub.name] = sub
                all_variants.add(sub.name)
        for lr_p in sorted(lr_dir.iterdir()):
            if lr_p.is_file() and lr_p.suffix.lower() in IMG_EXTS:
                hr_p = hr_dir / lr_p.name
                if hr_p.exists():
                    items.append({
                        "pair_name": pair_name,
                        "orig_name": lr_p.name,
                        "lr_path": lr_p,
                        "hr_path": hr_p,
                        "variants": variants_here,
                    })

    res.total_source_pairs = len(items)
    res.variants = sorted(all_variants)
    if not items:
        return res

    # 2. Optional Multi-Metric Pareto Quality Ranking
    if cfg.enable_quality_ranking and len(items) > 1:
        metrics_list = []
        for i, it in enumerate(items):
            if progress_cb and i % 10 == 0:
                progress_cb("Scoring image sharpness & cleanliness", 0.30 * (i / len(items)))
            hr_im = imread_bgr(it["hr_path"])
            m = compute_quality_metrics(hr_im) if hr_im is not None else {}
            it["quality_metrics"] = m
            metrics_list.append(m)
        scores = rank_pool_pareto(metrics_list, cfg)
        for it, sc in zip(items, scores):
            it["rank_score"] = float(sc)
        items.sort(key=lambda x: -x["rank_score"])
        keep_n = max(1, int(round(len(items) * float(np.clip(cfg.keep_fraction, 0.05, 1.0)))))
        items = items[:keep_n]

    res.kept_after_ranking = len(items)

    # 3. Copy merged full-frame dataset
    for v in res.variants:
        (export_dir / v).mkdir(parents=True, exist_ok=True)

    manifest_files = {}
    merged_lr_paths: List[Path] = []
    merged_names: List[str] = []

    for idx, it in enumerate(items, start=1):
        if progress_cb and idx % 20 == 0:
            progress_cb("Merging dataset files", 0.30 + 0.25 * (idx / len(items)))
        if cfg.naming_scheme == "sequential":
            new_name = f"{idx:06d}.png"
        elif cfg.naming_scheme == "hash":
            new_name = f"{_file_md5_short(it['lr_path'])}.png"
        else:
            stem = Path(it["orig_name"]).stem
            prefix = it["pair_name"]
            new_name = f"{stem}.png" if stem.startswith(prefix + "_") else f"{prefix}_{stem}.png"

        for vname, vdir in it["variants"].items():
            src = vdir / it["orig_name"]
            if src.exists():
                shutil.copy2(src, export_dir / vname / new_name)

        merged_lr_paths.append(export_dir / "LR" / new_name)
        merged_names.append(new_name)
        manifest_files[new_name] = {
            "source_pair": it["pair_name"],
            "original_name": it["orig_name"],
            "rank_score": round(it.get("rank_score", 0.0), 4),
        }

    # 4. Optional Diversity Validation Split (VAL/)
    if cfg.create_validation_set and merged_lr_paths:
        if progress_cb:
            progress_cb("Creating diversity validation split", 0.60)
        val_idxs = select_validation_indices(
            merged_lr_paths, cfg.val_size, method=cfg.val_method, min_phash_dist=cfg.val_min_phash_distance
        )
        val_dir = export_dir / "VAL"
        for v in res.variants:
            (val_dir / v).mkdir(parents=True, exist_ok=True)
        for vi, orig_i in enumerate(val_idxs, start=1):
            mname = merged_names[orig_i]
            vname_out = f"val_{vi:03d}.png"
            for v in res.variants:
                src = export_dir / v / mname
                if src.exists():
                    shutil.copy2(src, val_dir / v / vname_out)
        res.val_pairs = len(val_idxs)

    # 5. Optional Paired Tiling (Sharpness-NMS or Uniform Grid)
    if cfg.enable_tiling and merged_names:
        tiles_dir = export_dir / "TILES"
        for v in res.variants:
            (tiles_dir / v).mkdir(parents=True, exist_ok=True)

        hr_ts = int(cfg.hr_tile_size)
        lr_ts = max(16, hr_ts // max(1, scale))
        hr_ts = lr_ts * max(1, scale)  # exact scale multiple

        if cfg.tile_mode == "sharpness_nms":
            # Pass 1: per-image greedy NMS
            all_cands: List[Tuple[str, int, int, float]] = []
            for i, mname in enumerate(merged_names):
                if progress_cb and i % 10 == 0:
                    progress_cb("Computing Sharpness-NMS tiles", 0.65 + 0.15 * (i / len(merged_names)))
                hr_im = imread_bgr(export_dir / "HR" / mname)
                if hr_im is None:
                    continue
                # Snap stride & min_distance to scale multiples so HR/LR stay pixel-exact
                stride = max(scale, (cfg.tile_stride // scale) * scale)
                sel = greedy_nms_tiles(
                    hr_im, hr_ts, stride=stride, min_distance=cfg.tile_min_distance,
                    max_tiles=cfg.tile_max_per_image, local_factor=cfg.tile_local_factor,
                )
                for r, c, sc in sel:
                    # Snap r, c to exact scale multiples
                    r_s = (r // scale) * scale
                    c_s = (c // scale) * scale
                    all_cands.append((mname, r_s, c_s, sc))

            if all_cands:
                scores = np.array([t[3] for t in all_cands], dtype=np.float64)
                thr = float(np.percentile(scores, cfg.tile_global_percentile)) if cfg.tile_global_percentile > 0 else 0.0
                kept_tiles = [t for t in all_cands if t[3] >= thr]
                by_img: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
                for mname, r, c, _ in kept_tiles:
                    by_img[mname].append((r, c))

                t_count = 0
                for idx, (mname, coords) in enumerate(by_img.items()):
                    if progress_cb and idx % 10 == 0:
                        progress_cb("Writing paired tiles", 0.80 + 0.18 * (idx / max(1, len(by_img))))
                    stem = Path(mname).stem
                    imgs = {v: imread_bgr(export_dir / v / mname) for v in res.variants if (export_dir / v / mname).exists()}
                    for r, c in coords:
                        lr_r, lr_c = r // scale, c // scale
                        tname = f"{stem}_{r}_{c}.png"
                        for v, im in imgs.items():
                            if im is None:
                                continue
                            if v == "LR" or v.startswith("LR_"):
                                crop = im[lr_r:lr_r + lr_ts, lr_c:lr_c + lr_ts]
                            else:
                                crop = im[r:r + hr_ts, c:c + hr_ts]
                            if crop.shape[0] > 0 and crop.shape[1] > 0:
                                imwrite_image(tiles_dir / v / tname, crop)
                        t_count += 1
                res.tiles_created = t_count
        else:
            # Uniform Grid Tiling
            t_count = 0
            for idx, mname in enumerate(merged_names):
                if progress_cb and idx % 10 == 0:
                    progress_cb("Writing uniform grid tiles", 0.65 + 0.33 * (idx / len(merged_names)))
                stem = Path(mname).stem
                imgs = {v: imread_bgr(export_dir / v / mname) for v in res.variants if (export_dir / v / mname).exists()}
                lr_im = imgs.get("LR")
                if lr_im is None:
                    continue
                coords = grid_tiles_coords(lr_im.shape[0], lr_im.shape[1], lr_ts, cfg.tile_overlap)
                for ti, (lr_r, lr_c) in enumerate(coords):
                    r, c = lr_r * scale, lr_c * scale
                    tname = f"{stem}_tile{ti:03d}.png"
                    for v, im in imgs.items():
                        if im is None:
                            continue
                        if v == "LR" or v.startswith("LR_"):
                            crop = im[lr_r:lr_r + lr_ts, lr_c:lr_c + lr_ts]
                        else:
                            crop = im[r:r + hr_ts, c:c + hr_ts]
                        imwrite_image(tiles_dir / v / tname, crop)
                    t_count += 1
            res.tiles_created = t_count

    # 6. Write manifest.json
    if cfg.generate_manifest:
        mpath = export_dir / "manifest.json"
        manifest = {
            "created": datetime.now().isoformat(),
            "scale": scale,
            "summary": res.to_dict(),
            "files": manifest_files,
        }
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)
        res.manifest_path = str(mpath)

    if progress_cb:
        progress_cb("Dataset export complete", 1.0)
    return res
