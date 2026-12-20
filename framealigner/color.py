"""
Unified Color & Grade Alignment Engine (Zero External Dependencies).

Implements:
  1. Coupled Grade-Neutral Regrader (recommended — from SRDC9 color_regrade/color_solve):
         correct(X) = A @ g(X) + c
     where g is a per-channel monotonic tone curve (gain * 255 * (x/255)^gamma + lift)
     and A (3x3) + c is a Huber-weighted ridge-regularized affine matrix.
     Drives systematic color delta -> 0 while preserving ALL local degradations
     (bleed, halos, grain, line thickness) because g is monotonic and A+c is global linear.
     Supports hierarchical fallback: full -> curves_offset -> passthrough.
  2. Classic Lab Mean-Std (Chainner-compatible), Lab PDF (CDF), RGB Histogram, and Reinhard.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

import cv2
import numpy as np

from .config import ColorConfig


@dataclass
class ColorFitReport:
    method: str
    tier: str = "full"               # full | curves_offset | passthrough | classic
    delta_before: float = 0.0        # max abs mean channel shift before
    delta_after: float = 0.0         # max abs mean channel shift after
    rmse_before: float = 0.0
    rmse_after: float = 0.0

    def to_dict(self) -> dict:
        return {
            "method": self.method,
            "tier": self.tier,
            "delta_before": round(self.delta_before, 2),
            "delta_after": round(self.delta_after, 2),
            "rmse_before": round(self.rmse_before, 2),
            "rmse_after": round(self.rmse_after, 2),
        }


# ============================================================================
# COUPLED GRADE-NEUTRAL SOLVER: correct(src) = A @ g(src) + c
# ============================================================================

# Limits from SRDC9 color_regrade.py
MIN_REGRADE_PIXELS = 2000   # fewer usable pixels: leave the frame alone
MIN_COLOUR_SPREAD = 2.5     # below this: tone curves and an offset, no matrix
MAX_MATRIX_CHANGE = 1.25    # ||A - I|| above this: same fallback


def _apply_curve(v: np.ndarray, gamma: float, gain: float, lift: float) -> np.ndarray:
    return gain * 255.0 * np.power(np.clip(v / 255.0, 0.0, 1.0), gamma) + lift


def _extract_correspondences(
    hr_bgr: np.ndarray,
    lr_bgr: np.ndarray,
    max_side: int = 512,
    blur_sigma: float = 1.0,
    clip_eps: int = 3,
    edge_drop: float = 0.25,
    max_px: int = 120000,
) -> Tuple[np.ndarray, np.ndarray]:
    """Return masked (lr_bgr_f64, hr_bgr_f64) correspondences in common LR-derived space."""
    h_lr, w_lr = lr_bgr.shape[:2]
    sc = min(1.0, max_side / max(h_lr, w_lr))
    tw, th = max(8, round(w_lr * sc)), max(8, round(h_lr * sc))
    lr_w = cv2.resize(lr_bgr, (tw, th), interpolation=cv2.INTER_AREA)
    hr_w = cv2.resize(hr_bgr, (tw, th), interpolation=cv2.INTER_AREA)
    if blur_sigma > 0:
        lr_w = cv2.GaussianBlur(lr_w, (0, 0), blur_sigma)
        hr_w = cv2.GaussianBlur(hr_w, (0, 0), blur_sigma)

    lo, hi = clip_eps, 255 - clip_eps
    bad = np.any((hr_w <= lo) | (hr_w >= hi), axis=2) | np.any((lr_w <= lo) | (lr_w >= hi), axis=2)
    if edge_drop > 0:
        ly = cv2.cvtColor(hr_w, cv2.COLOR_BGR2GRAY).astype(np.float32)
        gmag = cv2.magnitude(cv2.Sobel(ly, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(ly, cv2.CV_32F, 0, 1, ksize=3))
        bad |= gmag >= np.quantile(gmag, 1.0 - edge_drop)

    keep = ~bad
    lr_rgb = lr_w[keep].astype(np.float64)
    hr_rgb = hr_w[keep].astype(np.float64)
    if lr_rgb.shape[0] > max_px:
        rng = np.random.default_rng(42)
        idx = rng.choice(lr_rgb.shape[0], size=max_px, replace=False)
        lr_rgb, hr_rgb = lr_rgb[idx], hr_rgb[idx]
    return lr_rgb, hr_rgb


def _fit_channel_curves(src: np.ndarray, dst: np.ndarray, n_bins: int = 48, min_count: int = 40) -> List[Tuple[float, float, float]]:
    curves = []
    gammas = np.linspace(0.5, 2.0, 31)
    for k in range(3):
        x, y = src[:, k], dst[:, k]
        edges = np.linspace(0.0, 255.0, n_bins + 1)
        idx = np.clip(np.digitize(x, edges) - 1, 0, n_bins - 1)
        bx, by, bw = [], [], []
        for b in range(n_bins):
            m = idx == b
            cnt = int(m.sum())
            if cnt >= min_count:
                bx.append(float(np.median(x[m])))
                by.append(float(np.median(y[m])))
                bw.append(cnt)
        if len(bx) < 4:
            curves.append((1.0, 1.0, 0.0))
            continue
        bx_a, by_a, bw_a = np.asarray(bx), np.asarray(by), np.asarray(bw, dtype=np.float64)
        best = (1.0, 1.0, 0.0, np.inf)
        for g in gammas:
            basis = 255.0 * np.power(np.clip(bx_a / 255.0, 0.0, 1.0), g)
            A = np.vstack([basis, np.ones_like(basis)]).T
            sol, *_ = np.linalg.lstsq(A * bw_a[:, None], by_a * bw_a, rcond=None)
            gain, lift = float(sol[0]), float(sol[1])
            if gain <= 0.0:
                continue
            r = float(np.sum(bw_a * (A @ sol - by_a) ** 2))
            if r < best[3]:
                best = (float(g), gain, lift, r)
        ident_r = float(np.sum(bw_a * (bx_a - by_a) ** 2))
        if best[3] >= 0.98 * ident_r:
            curves.append((1.0, 1.0, 0.0))
        else:
            curves.append((best[0], best[1], best[2]))
    return curves


def _solve_huber_ridge_matrix(x: np.ndarray, y: np.ndarray, ridge: float = 1e-3, huber_delta: float = 2.0, iters: int = 5) -> Tuple[np.ndarray, np.ndarray]:
    n = x.shape[0]
    mx = x.mean(axis=0)
    Xc = x - mx
    D = np.concatenate([Xc, np.ones((n, 1))], axis=1)
    I3 = np.eye(3)
    w = np.ones(n, dtype=np.float64)
    W = np.zeros((4, 3), dtype=np.float64)
    for _ in range(max(1, iters)):
        DtW = D.T @ (w[:, None] * D)
        R = np.zeros((4, 4), dtype=np.float64)
        R[:3, :3] = ridge * float(w.sum()) / n * I3
        target = np.zeros((4, 3), dtype=np.float64)
        target[:3, :3] = I3
        rhs = D.T @ (w[:, None] * y) + R @ target
        W = np.linalg.solve(DtW + R, rhs)
        res = np.linalg.norm(D @ W - y, axis=1)
        delta = huber_delta * (float(np.median(res)) + 1e-6)
        w = np.where(res <= delta, 1.0, delta / (res + 1e-9))
    A = W[:3, :].T
    c = W[3, :] - A @ mx
    return A, c


def coupled_regrade(
    target_bgr: np.ndarray,
    reference_bgr: np.ndarray,
    lr_bgr: np.ndarray,
    hr_bgr: np.ndarray,
    reverse_hr_to_lr: bool = False,
    use_curves: bool = True,
    edge_drop: float = 0.25,
) -> Tuple[np.ndarray, ColorFitReport]:
    """
    Physically principled neutral-grade alignment:
      - reverse_hr_to_lr=False (LR -> HR): fits HR ~ f(LR), regrades LR.
      - reverse_hr_to_lr=True  (HR -> LR): fits LR ~ f(HR), regrades HR.
    Measurement always uses true LR resolution and true HR edges.
    """
    lr_px, hr_px = _extract_correspondences(hr_bgr, lr_bgr, edge_drop=edge_drop)
    src_px, dst_px = (hr_px, lr_px) if reverse_hr_to_lr else (lr_px, hr_px)

    if src_px.shape[0] == 0:
        return target_bgr.copy(), ColorFitReport(method="coupled_regrade", tier="passthrough")

    raw_delta = float(np.abs((dst_px - src_px).mean(axis=0)).max())
    rmse_b = float(np.sqrt(np.mean(np.sum((dst_px - src_px) ** 2, axis=1))))
    if src_px.shape[0] < MIN_REGRADE_PIXELS:
        return target_bgr.copy(), ColorFitReport(
            method="coupled_regrade", tier="passthrough",
            delta_before=raw_delta, delta_after=raw_delta, rmse_before=rmse_b, rmse_after=rmse_b,
        )

    curves = _fit_channel_curves(src_px, dst_px) if use_curves else [(1.0, 1.0, 0.0)] * 3
    curved_px = src_px.copy()
    for k in range(3):
        curved_px[:, k] = _apply_curve(curved_px[:, k], *curves[k])

    # A frame with few distinct colours cannot pin down a 3x3 matrix, even when every channel varies.
    # Measured the way SRDC9 does: along the direction in which the colours vary least.
    spread = float(np.sqrt(max(np.linalg.eigvalsh(np.cov(src_px.T)).min(), 0.0)))
    use_matrix = spread >= MIN_COLOUR_SPREAD
    tier = "curves_offset"
    A = np.eye(3, dtype=np.float64)
    c = (dst_px - curved_px).mean(axis=0)

    if use_matrix:
        A_cand, c_cand = _solve_huber_ridge_matrix(curved_px, dst_px)
        if np.all(np.isfinite(A_cand)) and float(np.linalg.norm(A_cand - np.eye(3))) <= MAX_MATRIX_CHANGE:
            A, c = A_cand, c_cand
            tier = "full"

    # Evaluate post-fit residual
    corr_px = curved_px @ A.T + c
    cor_delta = float(np.abs((dst_px - corr_px).mean(axis=0)).max())
    rmse_a = float(np.sqrt(np.mean(np.sum((dst_px - corr_px) ** 2, axis=1))))

    # Apply to full-res target image
    h, w = target_bgr.shape[:2]
    flat = target_bgr.reshape(-1, 3).astype(np.float64)
    for k in range(3):
        flat[:, k] = _apply_curve(flat[:, k], *curves[k])
    out = flat @ A.T + c
    out_u8 = np.clip(out + 0.5, 0, 255).astype(np.uint8).reshape(h, w, 3)

    return out_u8, ColorFitReport(
        method="coupled_regrade",
        tier=tier,
        delta_before=raw_delta,
        delta_after=cor_delta,
        rmse_before=rmse_b,
        rmse_after=rmse_a,
    )


# ============================================================================
# CLASSIC COLOR TRANSFER METHODS (LAB MEAN-STD, LAB PDF, HISTOGRAM, REINHARD)
# ============================================================================

def _lab_meanstd(target_bgr: np.ndarray, ref_bgr: np.ndarray, preserve_luma: bool) -> np.ndarray:
    t_lab = cv2.cvtColor(target_bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab)
    r_lab = cv2.cvtColor(ref_bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab)
    out = t_lab.copy()
    for ch in ([1, 2] if preserve_luma else [0, 1, 2]):
        tm, ts = float(t_lab[:, :, ch].mean()), float(t_lab[:, :, ch].std())
        rm, rs = float(r_lab[:, :, ch].mean()), float(r_lab[:, :, ch].std())
        out[:, :, ch] = ((t_lab[:, :, ch] - tm) * (rs / ts) + rm) if ts > 1e-6 else rm
    out[:, :, 0] = np.clip(out[:, :, 0], 0.0, 100.0)
    out[:, :, 1] = np.clip(out[:, :, 1], -127.0, 127.0)
    out[:, :, 2] = np.clip(out[:, :, 2], -127.0, 127.0)
    bgr = np.clip(cv2.cvtColor(out, cv2.COLOR_Lab2BGR), 0.0, 1.0)
    return (bgr * 255.0 + 0.5).astype(np.uint8)


def _lab_pdf(target_bgr: np.ndarray, ref_bgr: np.ndarray, preserve_luma: bool) -> np.ndarray:
    t_lab = cv2.cvtColor(target_bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab)
    r_lab = cv2.cvtColor(ref_bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab)
    out = t_lab.copy()
    for ch in ([1, 2] if preserve_luma else [0, 1, 2]):
        tc = t_lab[:, :, ch].ravel()
        rc = np.sort(r_lab[:, :, ch].ravel())
        idx = np.argsort(tc)
        if rc.size != tc.size:
            rc = np.interp(np.linspace(0, 1, tc.size), np.linspace(0, 1, rc.size), rc)
        res = np.empty_like(tc)
        res[idx] = rc
        out[:, :, ch] = res.reshape(t_lab.shape[:2])
    out[:, :, 0] = np.clip(out[:, :, 0], 0.0, 100.0)
    out[:, :, 1] = np.clip(out[:, :, 1], -127.0, 127.0)
    out[:, :, 2] = np.clip(out[:, :, 2], -127.0, 127.0)
    bgr = np.clip(cv2.cvtColor(out, cv2.COLOR_Lab2BGR), 0.0, 1.0)
    return (bgr * 255.0 + 0.5).astype(np.uint8)


def _histogram_match(target_bgr: np.ndarray, ref_bgr: np.ndarray) -> np.ndarray:
    out = np.empty_like(target_bgr)
    for ch in range(3):
        th, _ = np.histogram(target_bgr[:, :, ch].ravel(), bins=256, range=(0, 256))
        rh, _ = np.histogram(ref_bgr[:, :, ch].ravel(), bins=256, range=(0, 256))
        tc = th.cumsum() / max(1, th.sum())
        rc = rh.cumsum() / max(1, rh.sum())
        lut = np.searchsorted(rc, tc).clip(0, 255).astype(np.uint8)
        out[:, :, ch] = lut[target_bgr[:, :, ch]]
    return out


def _reinhard(target_bgr: np.ndarray, ref_bgr: np.ndarray, preserve_luma: bool) -> np.ndarray:
    rgb_to_lms = np.array([[0.3811, 0.5783, 0.0402], [0.1967, 0.7244, 0.0782], [0.0241, 0.1288, 0.8444]])
    lms_to_lab = np.diag([1 / np.sqrt(3), 1 / np.sqrt(6), 1 / np.sqrt(2)]) @ np.array([[1, 1, 1], [1, 1, -2], [1, -1, 0]])
    lab_to_lms = np.linalg.inv(lms_to_lab)
    lms_to_rgb = np.linalg.inv(rgb_to_lms)

    def to_lab(bgr):
        rgb = bgr[:, :, ::-1].astype(np.float32) / 255.0
        lms = np.maximum(rgb.reshape(-1, 3) @ rgb_to_lms.T, 1e-6)
        return (np.log10(lms) @ lms_to_lab.T).reshape(rgb.shape)

    def from_lab(lab):
        lms = np.power(10.0, lab.reshape(-1, 3) @ lab_to_lms.T)
        rgb = np.clip(lms @ lms_to_rgb.T, 0.0, 1.0).reshape(lab.shape)
        return (rgb[:, :, ::-1] * 255.0 + 0.5).astype(np.uint8)

    tl, rl = to_lab(target_bgr), to_lab(ref_bgr)
    out = tl.copy()
    for ch in ([1, 2] if preserve_luma else [0, 1, 2]):
        tm, ts = float(tl[:, :, ch].mean()), float(tl[:, :, ch].std())
        rm, rs = float(rl[:, :, ch].mean()), float(rl[:, :, ch].std())
        out[:, :, ch] = ((tl[:, :, ch] - tm) * (rs / ts) + rm) if ts > 1e-6 else rm
    return from_lab(out)


# ============================================================================
# DISPATCHER
# ============================================================================

def apply_color_variant(
    lr_bgr: np.ndarray,
    hr_bgr: np.ndarray,
    variant: str,
    cfg: ColorConfig,
) -> Tuple[np.ndarray, ColorFitReport]:
    """
    Generate requested color variant for an aligned pair:
      - 'HR'         : original HR
      - 'HR_LRColor' : HR structure with LR color grade
      - 'LR_HRColor' : LR structure with HR color grade
    """
    if variant == "HR":
        return hr_bgr.copy(), ColorFitReport(method="identity", tier="identity")

    reverse = (variant == "HR_LRColor")
    target = hr_bgr if reverse else lr_bgr
    ref = lr_bgr if reverse else hr_bgr

    if cfg.method == "coupled_regrade":
        return coupled_regrade(
            target, ref, lr_bgr=lr_bgr, hr_bgr=hr_bgr,
            reverse_hr_to_lr=reverse, use_curves=cfg.use_tone_curves, edge_drop=cfg.edge_drop,
        )

    if cfg.method == "lab_meanstd":
        out = _lab_meanstd(target, ref, cfg.preserve_luminance)
    elif cfg.method == "lab_pdf":
        out = _lab_pdf(target, ref, cfg.preserve_luminance)
    elif cfg.method == "histogram":
        out = _histogram_match(target, ref)
    elif cfg.method == "reinhard":
        out = _reinhard(target, ref, cfg.preserve_luminance)
    else:
        out = _lab_meanstd(target, ref, cfg.preserve_luminance)

    return out, ColorFitReport(method=cfg.method, tier="classic")
