"""
Ground-Up Sub-Pixel Fine Alignment Engine (replaces ImgAlign completely).

Architecture:
  1. Multi-feature global registration: SIFT + ORB -> 2D RANSAC
     (scale_shift, affine, or homography).
  2. Sub-pixel Gradient-Domain ECC refinement (invariant to color/gamma diffs).
  3. Optional Local Non-Rigid Optical Flow Refinement:
       - 'dis'  : Pure-analytical OpenCV DIS optical flow (zero neural weights)
                  with Gaussian smoothing so cel lines stay crisp while correcting
                  analog weave/jitter.
       - 'raft' : Aspect-ratio-preserving PyTorch TorchVision RAFT on CUDA with
                  automatic resolution step-down on flow tear.
  4. Degradation Preservation (Mode 0 = 'warp_hr' default):
       - Warps ONLY HR onto exact (scale * LR) grid via bicubic remap.
       - LR is NEVER resampled — only integer-cropped to the valid overlap.
  5. Exact O(H*W) Largest Inscribed Valid Rectangle crop snapped to exact scale.
  6. Built-in Warp QC (flow smoothness, Jacobian/gradient checks, post-align NCC).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Optional, Tuple

import cv2
import numpy as np

from .config import AlignConfig
from .distortion import Distortion
from .utils import Rect, largest_inscribed_rectangle

# How much edge evidence an area needs before the local warp is allowed to move it
FLOW_PRIOR = 0.05
# The global fit has already placed the frame, so anything the local warp wants beyond this many
# LR pixels is a mismatch between the pictures, not capture distortion
MAX_LOCAL_SHIFT_PX = 3.0


@dataclass
class AlignResult:
    ok: bool
    reason: str = ""
    method_used: str = ""
    ncc_before: float = 0.0
    ncc_after: float = 0.0
    flow_grad_range: float = 0.0
    flow_grad_std: float = 0.0
    lr_aligned: Optional[np.ndarray] = None
    hr_aligned: Optional[np.ndarray] = None
    valid_rect_lr: Optional[Rect] = None

    def metrics_dict(self) -> dict:
        h, w = (self.lr_aligned.shape[:2] if self.lr_aligned is not None else (0, 0))
        return {
            "ok": self.ok,
            "reason": self.reason,
            "method_used": self.method_used,
            "ncc_before": round(self.ncc_before, 4),
            "ncc_after": round(self.ncc_after, 4),
            "flow_grad_range": round(self.flow_grad_range, 4),
            "flow_grad_std": round(self.flow_grad_std, 4),
            "lr_width": w,
            "lr_height": h,
        }


# ============================================================================
# SHARED LUMA / GRADIENT / NCC PRIMITIVES
# ============================================================================

def _to_luma_f32(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3:
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    else:
        g = img
    return g.astype(np.float32)


def _gradient_mag(luma_f32: np.ndarray) -> np.ndarray:
    """Normalized Sobel gradient magnitude (color/grade invariant for ECC)."""
    b = cv2.GaussianBlur(luma_f32, (0, 0), 0.8)
    gx = cv2.Sobel(b, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(b, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    p95 = float(np.percentile(mag, 95))
    if p95 > 1e-3:
        mag = np.clip(mag / p95, 0.0, 2.0)
    return mag.astype(np.float32)


def _gradient_ncc(a: np.ndarray, b: np.ndarray) -> float:
    """Edge agreement of two same-size images, ignoring the outer 4% (grade invariant)."""
    h, w = b.shape[:2]
    my, mx = max(4, h // 25), max(4, w // 25)
    ga = _gradient_mag(_to_luma_f32(a))[my:h - my, mx:w - mx]
    gb = _gradient_mag(_to_luma_f32(b))[my:h - my, mx:w - mx]
    sa, sb = float(ga.std()), float(gb.std())
    if sa < 1e-6 or sb < 1e-6:
        return 0.0
    return float(np.mean((ga - ga.mean()) * (gb - gb.mean())) / (sa * sb))


def _norm_luma_ncc(lr_img: np.ndarray, hr_img: np.ndarray) -> float:
    """Zero-mean normalized cross-correlation between LR and area-downscaled HR."""
    h, w = lr_img.shape[:2]
    lg = cv2.GaussianBlur(_to_luma_f32(lr_img), (0, 0), 0.8)
    hg = cv2.GaussianBlur(_to_luma_f32(cv2.resize(hr_img, (w, h), interpolation=cv2.INTER_AREA)), (0, 0), 0.8)
    # Trim 4px border
    m = min(4, h // 10, w // 10)
    if m > 0:
        lg = lg[m:-m, m:-m]
        hg = hg[m:-m, m:-m]
    ls, hs = float(lg.std()), float(hg.std())
    if ls < 2.0 or hs < 2.0:
        return 0.0
    ncc = float(np.mean((lg - lg.mean()) * (hg - hg.mean())) / (ls * hs))
    return ncc if np.isfinite(ncc) else 0.0


# ============================================================================
# STEP 1: GLOBAL FEATURE REGISTRATION (SIFT + ORB + 2D RANSAC)
# ============================================================================

def _estimate_global_transform(
    src_img: np.ndarray,
    dst_img: np.ndarray,
    model: str = "scale_shift",
) -> Tuple[Optional[np.ndarray], int]:
    """
    Estimate geometric transform mapping `src_img` coordinates -> `dst_img` coordinates.
    Returns (M, n_inliers) where M is 2x3 (for scale_shift/affine) or 3x3 (for homography).
    """
    src_h, src_w = src_img.shape[:2]
    dst_h, dst_w = dst_img.shape[:2]

    # Work at comparable resolution (cap longest side to 960px for speed & scale consistency)
    work_h = min(max(src_h, dst_h), 720)
    s_sc = work_h / src_h
    d_sc = work_h / dst_h
    src_g = cv2.cvtColor(cv2.resize(src_img, (max(8, int(round(src_w * s_sc))), work_h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    dst_g = cv2.cvtColor(cv2.resize(dst_img, (max(8, int(round(dst_w * d_sc))), work_h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)

    # Slight blur on sharper side so keypoint scales match
    if src_h > dst_h:
        src_g = cv2.GaussianBlur(src_g, (0, 0), 0.8)
    elif dst_h > src_h:
        dst_g = cv2.GaussianBlur(dst_g, (0, 0), 0.8)

    sift = cv2.SIFT_create(nfeatures=2500)
    k1, d1 = sift.detectAndCompute(src_g, None)
    k2, d2 = sift.detectAndCompute(dst_g, None)

    src_pts, dst_pts = [], []
    if d1 is not None and d2 is not None and len(k1) >= 6 and len(k2) >= 6:
        bf = cv2.BFMatcher(cv2.NORM_L2)
        for pair in bf.knnMatch(d1, d2, k=2):
            if len(pair) == 2 and pair[0].distance < 0.72 * pair[1].distance:
                src_pts.append(k1[pair[0].queryIdx].pt)
                dst_pts.append(k2[pair[0].trainIdx].pt)

    # Supplement with ORB if SIFT had few points
    if len(src_pts) < 20:
        orb = cv2.ORB_create(nfeatures=3000, fastThreshold=7)
        k1, d1 = orb.detectAndCompute(src_g, None)
        k2, d2 = orb.detectAndCompute(dst_g, None)
        if d1 is not None and d2 is not None and len(k1) >= 6 and len(k2) >= 6:
            bf = cv2.BFMatcher(cv2.NORM_HAMMING)
            for pair in bf.knnMatch(d1, d2, k=2):
                if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance:
                    src_pts.append(k1[pair[0].queryIdx].pt)
                    dst_pts.append(k2[pair[0].trainIdx].pt)

    if len(src_pts) < 8:
        return None, 0

    # Map back to native src and dst coordinates
    def _native(pts, native_wh, work_wh):
        r = np.array([native_wh[0] / work_wh[0], native_wh[1] / work_wh[1]], dtype=np.float64)
        return (np.asarray(pts, dtype=np.float64) + 0.5) * r - 0.5  # pixel-centre convention

    p_src = _native(src_pts, (src_w, src_h), src_g.shape[1::-1])
    p_dst = _native(dst_pts, (dst_w, dst_h), dst_g.shape[1::-1])

    if model == "homography":
        H, mask = cv2.findHomography(p_src, p_dst, cv2.RANSAC, ransacReprojThreshold=2.5, maxIters=5000, confidence=0.999)
        if H is None or mask is None or int(mask.sum()) < 8:
            return None, 0
        return H.astype(np.float64), int(mask.sum())

    M, mask = cv2.estimateAffine2D(p_src, p_dst, method=cv2.RANSAC, ransacReprojThreshold=2.5, maxIters=5000, confidence=0.999)
    if M is None or mask is None or int(mask.sum()) < 8:
        return None, 0

    n_in = int(mask.sum())
    if model == "scale_shift":
        # Prefer clean independent X/Y scale + translation, but only when it really explains
        # the matches. Transfers are often tilted or skewed by a fraction of a degree, which is
        # several pixels at the frame edge; dropping that would leave the local warp to bend
        # artwork into place.
        in_idx = mask.ravel() > 0
        s_in, d_in = p_src[in_idx], p_dst[in_idx]
        simple = np.zeros((2, 3), dtype=np.float64)
        for k in (0, 1):
            simple[k, k], simple[k, 2] = np.polyfit(s_in[:, k], d_in[:, k], 1)
        if _needs_rotation(M, simple, s_in, d_in, (src_w, src_h)):
            return M.astype(np.float64), n_in
        M = simple

    return M, n_in


def _needs_rotation(
    affine: np.ndarray, simple: np.ndarray, s_in: np.ndarray, d_in: np.ndarray, src_wh: Tuple[int, int]
) -> bool:
    """True when matched points support a tilt/skew that scale + shift cannot represent."""
    if len(s_in) < 20:
        return False  # too few points to tell a real tilt from noise
    w, h = src_wh
    corners = np.array([[0, 0], [w, 0], [0, h], [w, h]], dtype=np.float64)
    gap = corners @ (affine[:, :2] - simple[:, :2]).T + (affine[:, 2] - simple[:, 2])
    if float(np.hypot(gap[:, 0], gap[:, 1]).max()) < 0.35:
        return False  # under a third of a pixel anywhere in the frame

    def _err(m):
        r = s_in @ m[:, :2].T + m[:, 2] - d_in
        return float(np.median(np.hypot(r[:, 0], r[:, 1])))

    return _err(affine) < 0.85 * _err(simple)


def _has_rotation(M: np.ndarray) -> bool:
    return bool(abs(M[0, 1]) > 1e-9 or abs(M[1, 0]) > 1e-9)


# ============================================================================
# STEP 2: SUB-PIXEL GRADIENT-DOMAIN ECC REFINEMENT
# ============================================================================

def _ecc_refine_affine(
    src_warped_at_dst: np.ndarray,
    dst_img: np.ndarray,
    iterations: int = 60,
    allow_rotation: bool = False,
) -> Optional[np.ndarray]:
    """
    Refine residual sub-pixel shift/scale between `src_warped_at_dst` and `dst_img`
    (same shape) using gradient-domain ECC (immune to color/gamma mismatch).
    Returns delta 2x3 warp mapping src -> dst in dst pixel coords, or None.
    """
    h, w = dst_img.shape[:2]
    g_src = _gradient_mag(_to_luma_f32(src_warped_at_dst))
    g_dst = _gradient_mag(_to_luma_f32(dst_img))

    # Mask out outer 4% border so edge boundaries don't pull ECC
    my, mx = max(4, h // 25), max(4, w // 25)
    mask = np.zeros((h, w), dtype=np.uint8)
    mask[my:h - my, mx:w - mx] = 255

    warp = np.eye(2, 3, dtype=np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, iterations, 1e-5)

    try:
        # findTransformECC finds warp such that dst(W(x)) ~ src(x) -> invert for src -> dst
        _, warp = cv2.findTransformECC(
            g_dst, g_src, warp, cv2.MOTION_AFFINE, criteria, inputMask=mask, gaussFiltSize=3
        )
        # Sanity check: ECC refinement must be a small correction
        if not np.all(np.isfinite(warp)):
            return None
        sx = float(np.hypot(warp[0, 0], warp[1, 0]))
        sy = float(np.hypot(warp[0, 1], warp[1, 1]))
        if not (0.95 <= sx <= 1.05 and 0.95 <= sy <= 1.05):
            return None
        if abs(float(warp[0, 2])) > w * 0.04 or abs(float(warp[1, 2])) > h * 0.04:
            return None
        if not allow_rotation:
            # ECC's translation belongs to the rotation it was solved with. Drop the rotation
            # about the frame centre, not the top-left corner, or the whole image shifts.
            cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
            warp[0, 2] += warp[0, 1] * cy
            warp[1, 2] += warp[1, 0] * cx
            warp[0, 1] = 0.0
            warp[1, 0] = 0.0
        # Invert affine so warp maps src -> dst
        M3 = np.vstack([warp.astype(np.float64), [0.0, 0.0, 1.0]])
        return np.linalg.inv(M3)[:2, :]
    except cv2.error:
        return None


# ============================================================================
# STEP 3: LOCAL NON-RIGID OPTICAL FLOW (DIS ANALYTICAL + GPU RAFT)
# ============================================================================

_RAFT_LOCK = threading.Lock()
_RAFT_CACHE = {"model": None, "device": None, "transforms": None}


def _get_raft_model():
    """Lazy-load TorchVision RAFT_Large on CUDA (or CPU fallback)."""
    with _RAFT_LOCK:
        if _RAFT_CACHE["model"] is not None:
            return _RAFT_CACHE["model"], _RAFT_CACHE["device"], _RAFT_CACHE["transforms"]
        import torch
        from torchvision.models.optical_flow import Raft_Large_Weights, raft_large

        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        weights = Raft_Large_Weights.DEFAULT
        model = raft_large(weights=weights, progress=False).to(device).eval()
        _RAFT_CACHE["model"] = model
        _RAFT_CACHE["device"] = device
        _RAFT_CACHE["transforms"] = weights.transforms()
        return model, device, _RAFT_CACHE["transforms"]


def unload_raft_model() -> None:
    """Release cached RAFT weights from GPU VRAM (e.g. before running a local VLM AI check)."""
    with _RAFT_LOCK:
        had_model = bool(_RAFT_CACHE)
        _RAFT_CACHE.clear()
    if had_model:
        try:
            import gc
            import torch
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


def _normalize_luma_pair_u8(src_bgr: np.ndarray, dst_bgr: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Match luma mean/std of src to dst so optical flow isn't confused by grade shifts."""
    s = _to_luma_f32(src_bgr)
    d = _to_luma_f32(dst_bgr)
    ss, ds = float(s.std()), float(d.std())
    if ss > 1e-3 and ds > 1e-3:
        s = (s - float(s.mean())) * (ds / ss) + float(d.mean())
    return np.clip(s, 0, 255).astype(np.uint8), np.clip(d, 0, 255).astype(np.uint8)


def _dis_raw(prev_u8: np.ndarray, next_u8: np.ndarray) -> np.ndarray:
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    dis.setFinestScale(1)
    dis.setGradientDescentIterations(24)
    return dis.calc(prev_u8, next_u8, None).astype(np.float32)


def _trusted_flow(
    fwd: np.ndarray, bwd: np.ndarray, dst_u8: np.ndarray, smooth_sigma: float, max_disp: float
) -> np.ndarray:
    """
    Turn raw dst -> src flow into a gentle correction backed by evidence.

    LR and HR never match perfectly (noise reduction smears, speed lines, scratches, flat cels),
    and raw flow invents motion there. Each vector is weighted by whether the reverse flow agrees
    and whether there is an edge to lock on to; vectors past `max_disp` are treated as mistakes and
    ignored, not clamped. Smoothing is a weighted average that fades to zero without evidence.
    """
    h, w = dst_u8.shape
    gy, gx = np.mgrid[0:h, 0:w].astype(np.float32)
    back = cv2.remap(bwd, gx + fwd[:, :, 0], gy + fwd[:, :, 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    disagree = np.hypot(fwd[:, :, 0] + back[:, :, 0], fwd[:, :, 1] + back[:, :, 1])
    weight = np.exp(-(disagree / 0.75) ** 2)

    edges = cv2.GaussianBlur(_gradient_mag(dst_u8.astype(np.float32)), (0, 0), 1.5)
    weight *= np.clip(edges / 0.5, 0.0, 1.0)

    max_disp = min(max_disp, MAX_LOCAL_SHIFT_PX) if max_disp > 0 else MAX_LOCAL_SHIFT_PX
    weight[np.hypot(fwd[:, :, 0], fwd[:, :, 1]) > max_disp] = 0.0
    # Capture edges carry head-switching noise and blanking, never usable geometry
    b = max(4, min(h, w) // 50)
    weight[:b] = weight[-b:] = 0.0
    weight[:, :b] = weight[:, -b:] = 0.0

    # Never finer than ~1/28 of the frame: a tighter warp can put a visible kink in a straight line
    sigma = max(float(smooth_sigma), min(h, w) / 28.0)
    weight = weight.astype(np.float32)
    total = cv2.GaussianBlur(weight, (0, 0), sigma)
    out = np.empty_like(fwd)
    for k in (0, 1):
        out[:, :, k] = cv2.GaussianBlur(fwd[:, :, k] * weight, (0, 0), sigma) / (total + FLOW_PRIOR)
    return out


def _compute_dis_flow(
    src_at_dst: np.ndarray, dst_img: np.ndarray, smooth_sigma: float, max_disp: float
) -> np.ndarray:
    """
    Pure analytical DIS optical flow computing displacement (dx, dy) from dst -> src:
    pixel (x, y) in dst corresponds to (x + dx, y + dy) in src.
    Only well-supported, smooth motion survives (see _trusted_flow), so it corrects analog
    weave/lens warp without bending cel lines.
    """
    s_u8, d_u8 = _normalize_luma_pair_u8(src_at_dst, dst_img)
    # calc(prev=dst, next=src) -> flow(x,y) points from dst pixel to matching src pixel
    return _trusted_flow(_dis_raw(d_u8, s_u8), _dis_raw(s_u8, d_u8), d_u8, smooth_sigma, max_disp)


def _compute_raft_flow(
    src_at_dst: np.ndarray, dst_img: np.ndarray, max_long_side: int, smooth_sigma: float, max_disp: float
) -> np.ndarray:
    """
    Aspect-ratio-preserving GPU RAFT optical flow (fixes ImgAlign's 4:3 squash bug!).
    Returns flow (H_dst, W_dst, 2) mapping dst -> src.
    """
    import torch

    model, device, transforms = _get_raft_model()
    h, w = dst_img.shape[:2]

    # Preserve native aspect ratio, pad/resize to multiple of 8
    sc = min(1.0, max_long_side / max(h, w))
    rw = max(64, (int(round(w * sc)) // 8) * 8)
    rh = max(64, (int(round(h * sc)) // 8) * 8)

    s_u8, d_u8 = _normalize_luma_pair_u8(src_at_dst, dst_img)
    s_r = cv2.resize(cv2.cvtColor(s_u8, cv2.COLOR_GRAY2RGB), (rw, rh), interpolation=cv2.INTER_AREA)
    d_r = cv2.resize(cv2.cvtColor(d_u8, cv2.COLOR_GRAY2RGB), (rw, rh), interpolation=cv2.INTER_AREA)

    t_dst = torch.from_numpy(d_r).permute(2, 0, 1).unsqueeze(0)
    t_src = torch.from_numpy(s_r).permute(2, 0, 1).unsqueeze(0)
    t_dst, t_src = transforms(t_dst, t_src)

    def _run(a, b):
        with torch.no_grad():
            small = model(a.to(device), b.to(device), num_flow_updates=16)[-1][0]
        small = small.permute(1, 2, 0).detach().cpu().numpy().astype(np.float32)
        # Upscale flow back to dst resolution and rescale displacements
        full = cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC)
        full[:, :, 0] *= (w / float(rw))
        full[:, :, 1] *= (h / float(rh))
        return full

    return _trusted_flow(_run(t_dst, t_src), _run(t_src, t_dst), d_u8, smooth_sigma, max_disp)


def _flow_quality_metrics(flow: np.ndarray) -> Tuple[float, float]:
    """Measure flow gradient range and std (same principle as ImgAlign's artifact gate)."""
    mag = np.hypot(flow[:, :, 0], flow[:, :, 1])
    gy = np.gradient(mag, axis=0)
    gx = np.gradient(mag, axis=1)
    grad_range = float(max(gx.max() - gx.min(), gy.max() - gy.min()))
    grad_std = float(max(gx.std(), gy.std()))
    return grad_range, grad_std


# ============================================================================
# MAIN SUB-PIXEL ALIGNMENT ENTRY POINT
# ============================================================================

EDGE_BAND = 1       # LR lines tested at a time, from each edge inwards
EDGE_DETAIL = 2.0   # less than this and a strip is flat: no lines, no texture
EDGE_AGREE = 0.1    # detail in both pictures that lines up worse than this is not the same picture (grain and noise still line up a little better)
MAX_TRIM = 0.06     # a mismatch running deeper than this is not an edge problem; the checks decide


def unmatched_edges(lr: np.ndarray, hr: np.ndarray, min_w: int = 0, min_h: int = 0) -> Tuple[int, int, int, int]:
    """
    How far in from each edge the two pictures stop showing the same thing, in LR pixels: (top, bottom, left, right).

    Alignment crops to where both pictures have pixels, but pixels can still be a black bar, a smear
    or noise that only one of them has. This compares detail strip by strip from each edge inwards
    and stops at the first strip that matches. A strip is a mismatch when:
      - one picture has detail there and the other is flat and darker than its own blacks (a bar), or
      - both have detail that doesn't line up (garbage at the edge of a tape).
    Flat in both (a black sky) counts as a match, whatever the brightness, because discs and tapes
    set their blacks differently. Never cuts below min_w x min_h.
    """
    h, w = lr.shape[:2]
    # Raw pixels say whether a line is a bar; smoothed ones compare detail, so grain and noise don't count
    ra = cv2.cvtColor(lr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    rb = cv2.cvtColor(cv2.resize(hr, (w, h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32)
    a, b = cv2.GaussianBlur(ra, (0, 0), 1.5), cv2.GaussianBlur(rb, (0, 0), 1.5)
    da, db = a - cv2.GaussianBlur(a, (0, 0), 3.0), b - cv2.GaussianBlur(b, (0, 0), 3.0)
    inner = np.s_[h // 8: h - h // 8, w // 8: w - w // 8]
    black_a, black_b = float(np.percentile(ra[inner], 1)), float(np.percentile(rb[inner], 1))

    def bar(raw: np.ndarray, black: float, cut) -> bool:
        """Flat and darker than this picture's own blacks."""
        return float(raw[cut].std()) < EDGE_DETAIL and float(raw[cut].mean()) < black - 2.0

    def mismatch(cut) -> bool:
        x, y = da[cut], db[cut]
        tx, ty = float(x.std()), float(y.std())
        bar_a, bar_b = bar(ra, black_a, cut), bar(rb, black_b, cut)
        if bar_a != bar_b:  # a bar in one picture only, with something else in the other
            return float((rb if bar_a else ra)[cut].mean()) > (black_b if bar_a else black_a) + 2.0 or max(tx, ty) >= EDGE_DETAIL
        if bar_a or max(tx, ty) < EDGE_DETAIL:  # black in both, or flat in both with grain smoothed away
            return False
        agree = float((x * y).mean() / (tx * ty + 1e-6))
        return min(tx, ty) >= 2 * EDGE_DETAIL and agree < EDGE_AGREE

    def side(n_lines: int, cut_at, limit: int) -> int:
        k = 0
        while k < limit and mismatch(cut_at(k, min(n_lines, k + EDGE_BAND))):
            k += EDGE_BAND
        if k == 0 or k >= limit:
            return 0
        return k + 1  # and the half-covered line beside it

    lim_y, lim_x = max(0, min(int(h * MAX_TRIM), (h - min_h) // 2)), max(0, min(int(w * MAX_TRIM), (w - min_w) // 2))
    return (
        side(h, lambda p, q: np.s_[p:q, :], lim_y),
        side(h, lambda p, q: np.s_[h - q:h - p, :], lim_y),
        side(w, lambda p, q: np.s_[:, p:q], lim_x),
        side(w, lambda p, q: np.s_[:, w - q:w - p], lim_x),
    )


def fit_whole_frame(src_img: np.ndarray, dst_img: np.ndarray) -> Optional[np.ndarray]:
    """2x3 matrix that places src on dst by shift and size alone, or None."""
    return _estimate_global_transform(src_img, dst_img, model="scale_shift")[0]


def _apply_matrix(m: np.ndarray, x: np.ndarray, y: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Send points through a 3x3 matrix."""
    z = m[2, 0] * x + m[2, 1] * y + m[2, 2]
    return (m[0, 0] * x + m[0, 1] * y + m[0, 2]) / z, (m[1, 0] * x + m[1, 1] * y + m[1, 2]) / z


def _distorted_map(
    x: np.ndarray, y: np.ndarray, m_inv: np.ndarray, distortion: Distortion, lr_size: Tuple[int, int], warp_hr: bool,
) -> Tuple[np.ndarray, np.ndarray]:
    """For points in the reference picture, where to read in the one being warped, through the tape's distortion."""
    look = lambda f, a, b: cv2.remap(f, a.astype(np.float32), b.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)  # noqa: E731
    if warp_hr:  # LR position -> undistorted position -> HR
        fx, fy = distortion.field(*lr_size)
        sx, sy = _apply_matrix(m_inv, x + look(fx, x, y), y + look(fy, x, y))
    else:        # HR position -> undistorted position -> LR
        qx, qy = _apply_matrix(m_inv, x, y)
        ix, iy = distortion.inverse(*lr_size)
        # Outside the picture the lookup would stick to the border and look valid
        outside = (qx < 0) | (qy < 0) | (qx > lr_size[0] - 1) | (qy > lr_size[1] - 1)
        sx, sy = np.where(outside, -100.0, look(ix, qx, qy)), np.where(outside, -100.0, look(iy, qx, qy))
    return sx.astype(np.float32), sy.astype(np.float32)


def align_pair(
    lr_img: np.ndarray,
    hr_img: np.ndarray,
    cfg: AlignConfig,
    distortion: Optional[Distortion] = None,
) -> AlignResult:
    """
    Sub-pixel align an (LR, HR) image pair.
      - mode == 'warp_hr' (default, Mode 0): warps HR onto (scale * LR), LR untouched!
      - mode == 'warp_lr' (Mode 1): warps LR onto (HR / scale), HR untouched.
    `distortion` is what distortion.measure found for this video, if anything.
    """
    scale = max(1, int(cfg.scale))
    ncc_before = _norm_luma_ncc(lr_img, hr_img)

    # Assign movable (src) and reference (dst) according to mode
    if cfg.mode == "warp_hr":
        src_img, dst_img = hr_img, lr_img
        out_scale = float(scale)      # warped src output has size scale * dst
    else:
        src_img, dst_img = lr_img, hr_img
        out_scale = 1.0 / float(scale)

    dst_h, dst_w = dst_img.shape[:2]
    src_h, src_w = src_img.shape[:2]

    # The whole-frame fit is made on an undistorted LR. The output always uses the original.
    fit_src, fit_dst = src_img, dst_img
    if distortion is not None:
        straight = distortion.straighten(lr_img)
        fit_src, fit_dst = (src_img, straight) if cfg.mode == "warp_hr" else (straight, dst_img)

    # 1. Global geometric transform: src -> dst
    M, n_inliers = _estimate_global_transform(fit_src, fit_dst, model=cfg.geometric_model)
    if M is None:
        return AlignResult(ok=False, reason="global_feature_match_failed", ncc_before=ncc_before)

    is_homography = (cfg.geometric_model == "homography")
    rotates = not is_homography and _has_rotation(M)
    # Report what was actually used: scale_shift becomes affine when the pair is tilted
    method_parts = (["tape"] if distortion is not None else []) + ["affine" if rotates else cfg.geometric_model]

    # 2. Sub-pixel gradient-domain ECC refinement (for affine / scale_shift)
    if cfg.enable_ecc_refine and not is_homography:
        src_preview = cv2.warpAffine(fit_src, M, (dst_w, dst_h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        delta_M = _ecc_refine_affine(
            src_preview, fit_dst, iterations=cfg.ecc_iterations,
            allow_rotation=rotates,
        )
        if delta_M is not None:
            # Compose: M_refined = delta_M @ M, and keep it only if the match got better
            M3 = np.vstack([M, [0.0, 0.0, 1.0]])
            D3 = np.vstack([delta_M, [0.0, 0.0, 1.0]])
            refined = (D3 @ M3)[:2, :]
            src_refined = cv2.warpAffine(fit_src, refined, (dst_w, dst_h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            if _gradient_ncc(src_refined, fit_dst) >= _gradient_ncc(src_preview, fit_dst):
                M = refined
                method_parts.append("ecc")

    # 3. Compute valid region mask in dst coords after global warp
    ones = np.full((src_h, src_w), 255, dtype=np.uint8)
    m_inv = np.linalg.inv(M if is_homography else np.vstack([M, [0.0, 0.0, 1.0]]))
    lr_size = (lr_img.shape[1], lr_img.shape[0])
    if distortion is not None:
        gx, gy = np.meshgrid(np.arange(dst_w, dtype=np.float32), np.arange(dst_h, dtype=np.float32))
        sx, sy = _distorted_map(gx, gy, m_inv, distortion, lr_size, cfg.mode == "warp_hr")
        valid_mask = ((sx >= 0) & (sy >= 0) & (sx <= src_w - 1) & (sy <= src_h - 1)).astype(np.uint8) * 255
    elif is_homography:
        valid_mask = cv2.warpPerspective(ones, M, (dst_w, dst_h), flags=cv2.INTER_NEAREST, borderValue=0)
    else:
        valid_mask = cv2.warpAffine(ones, M, (dst_w, dst_h), flags=cv2.INTER_NEAREST, borderValue=0)

    # Erode 1px to avoid boundary interpolation bleed
    valid_mask = cv2.erode(valid_mask, np.ones((3, 3), np.uint8), iterations=1)
    rect = largest_inscribed_rectangle(valid_mask)

    # Snap rect to clean multiples
    snap = 2 if cfg.mode == "warp_hr" else max(2, scale * 2)
    l = rect.left + (snap - rect.left % snap) % snap
    t = rect.top + (snap - rect.top % snap) % snap
    r = rect.right - (rect.right % snap)
    b = rect.bottom - (rect.bottom % snap)
    if r <= l or b <= t:
        return AlignResult(ok=False, reason="no_valid_overlap_rect", ncc_before=ncc_before)

    rect = Rect(l, t, r, b)

    # Check minimum LR size BEFORE doing expensive full-res warp + flow
    lr_w_est = rect.width if cfg.mode == "warp_hr" else rect.width // scale
    lr_h_est = rect.height if cfg.mode == "warp_hr" else rect.height // scale
    if lr_w_est < cfg.min_lr_width or lr_h_est < cfg.min_lr_height:
        return AlignResult(
            ok=False,
            reason=f"too_small_after_global_crop ({lr_w_est}x{lr_h_est})",
            ncc_before=ncc_before,
        )

    # Warp src into cropped dst grid * out_scale (exact pixel alignment!)
    out_w = int(round(rect.width * out_scale))
    out_h = int(round(rect.height * out_scale))

    # Build combined transform: shift by (-l, -t) then scale by out_scale. Pixel centres sit half a
    # pixel in, so one LR pixel covers HR pixels 2p and 2p+1; without this HR lands half a pixel off.
    half = (out_scale - 1.0) / 2.0
    shift_scale = np.array([
        [out_scale, 0.0, -l * out_scale + half],
        [0.0, out_scale, -t * out_scale + half],
        [0.0, 0.0, 1.0],
    ], dtype=np.float64)

    if distortion is not None:
        # Fit and distortion in one step, so HR is only resampled once
        gx, gy = np.meshgrid(np.arange(out_w, dtype=np.float32), np.arange(out_h, dtype=np.float32))
        sx, sy = _distorted_map((gx - half) / out_scale + l, (gy - half) / out_scale + t, m_inv, distortion, lr_size, cfg.mode == "warp_hr")
        src_warped = cv2.remap(src_img, sx, sy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    elif is_homography:
        M_out = shift_scale @ M
        src_warped = cv2.warpPerspective(src_img, M_out, (out_w, out_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    else:
        M3 = np.vstack([M, [0.0, 0.0, 1.0]])
        M_out = (shift_scale @ M3)[:2, :]
        src_warped = cv2.warpAffine(src_img, M_out, (out_w, out_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    dst_cropped = rect.crop(dst_img).copy()

    # 4. Optional local non-rigid optical flow refinement
    flow_grad_range, flow_grad_std = 0.0, 0.0
    if cfg.flow_method in ("dis", "raft"):
        # Compute flow at LR resolution for speed & scale stability
        flow_h = dst_cropped.shape[0] if cfg.mode == "warp_hr" else src_warped.shape[0]
        flow_w = dst_cropped.shape[1] if cfg.mode == "warp_hr" else src_warped.shape[1]

        src_low = cv2.resize(src_warped, (flow_w, flow_h), interpolation=cv2.INTER_AREA)
        dst_low = cv2.resize(dst_cropped, (flow_w, flow_h), interpolation=cv2.INTER_AREA)

        flow = None
        used_flow = ""
        if cfg.flow_method == "raft":
            qual_sides = (1280, 960, 640) if cfg.raft_auto_stepdown else (1280,)
            for side in qual_sides:
                try:
                    cand_flow = _compute_raft_flow(
                        src_low, dst_low, max_long_side=side,
                        smooth_sigma=cfg.flow_smooth_sigma,
                        max_disp=cfg.flow_max_displacement_px,
                    )
                    gr, gs = _flow_quality_metrics(cand_flow)
                    flow, flow_grad_range, flow_grad_std = cand_flow, gr, gs
                    used_flow = f"raft({side})"
                    if gr <= cfg.max_flow_grad_range and gs <= cfg.max_flow_grad_std:
                        break
                except Exception:
                    flow = None
            # Fall back to DIS if RAFT still had tearing or failed
            if flow is None or flow_grad_range > cfg.max_flow_grad_range or flow_grad_std > cfg.max_flow_grad_std:
                flow = _compute_dis_flow(src_low, dst_low, cfg.flow_smooth_sigma, cfg.flow_max_displacement_px)
                flow_grad_range, flow_grad_std = _flow_quality_metrics(flow)
                used_flow = "dis(fallback)"
        else:
            flow = _compute_dis_flow(src_low, dst_low, cfg.flow_smooth_sigma, cfg.flow_max_displacement_px)
            flow_grad_range, flow_grad_std = _flow_quality_metrics(flow)
            used_flow = "dis"

        # Apply flow only if smooth & tear-free
        if flow is not None and flow_grad_range <= cfg.max_flow_grad_range and flow_grad_std <= cfg.max_flow_grad_std:
            # Upscale flow to src_warped grid
            flow_up = cv2.resize(flow, (out_w, out_h), interpolation=cv2.INTER_CUBIC)
            flow_up[:, :, 0] *= (out_w / float(flow_w))
            flow_up[:, :, 1] *= (out_h / float(flow_h))

            grid_y, grid_x = np.mgrid[0:out_h, 0:out_w].astype(np.float32)
            map_x = grid_x + flow_up[:, :, 0]
            map_y = grid_y + flow_up[:, :, 1]

            # Valid mask after flow (pixels whose sample coords stayed inside src_warped)
            in_bounds = (map_x >= 1.0) & (map_x <= out_w - 2.0) & (map_y >= 1.0) & (map_y <= out_h - 2.0)
            in_bounds_dst = cv2.resize(in_bounds.astype(np.uint8) * 255, (dst_cropped.shape[1], dst_cropped.shape[0]),
                                       interpolation=cv2.INTER_NEAREST)

            src_flow_warped = cv2.remap(src_warped, map_x, map_y, interpolation=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

            # Keep the local warp only if it makes the pair match better, in tone and in edges
            cand_lr = dst_cropped if cfg.mode == "warp_hr" else src_flow_warped
            cand_hr = src_flow_warped if cfg.mode == "warp_hr" else dst_cropped
            ncc_global = _norm_luma_ncc(
                dst_cropped if cfg.mode == "warp_hr" else src_warped,
                src_warped if cfg.mode == "warp_hr" else dst_cropped,
            )
            ncc_flow = _norm_luma_ncc(cand_lr, cand_hr)

            low = (dst_low.shape[1], dst_low.shape[0])
            edges_global = _gradient_ncc(src_low, dst_low)
            edges_flow = _gradient_ncc(cv2.resize(src_flow_warped, low, interpolation=cv2.INTER_AREA), dst_low)
            if ncc_flow >= ncc_global and edges_flow > edges_global:
                # Crop to exact valid interior after flow
                frect = largest_inscribed_rectangle(in_bounds_dst)
                fl = frect.left + (snap - frect.left % snap) % snap
                ft = frect.top + (snap - frect.top % snap) % snap
                fr = frect.right - (frect.right % snap)
                fb = frect.bottom - (frect.bottom % snap)
                if fr > fl + 64 and fb > ft + 64:
                    dst_cropped = dst_cropped[ft:fb, fl:fr].copy()
                    sl_t, sl_b = int(round(ft * out_scale)), int(round(fb * out_scale))
                    sl_l, sl_r = int(round(fl * out_scale)), int(round(fr * out_scale))
                    src_warped = src_flow_warped[sl_t:sl_b, sl_l:sl_r].copy()
                    rect = Rect(rect.left + fl, rect.top + ft, rect.left + fr, rect.top + fb)
                    method_parts.append(used_flow)
        elif flow is not None:
            method_parts.append(f"{used_flow}:skipped_tear")

    # Assemble final LR / HR pair with exact integer scale guarantee
    if cfg.mode == "warp_hr":
        final_lr, final_hr = dst_cropped, src_warped
    else:
        final_lr, final_hr = src_warped, dst_cropped

    # Edges where the two pictures don't show the same thing (a leftover bar, smear or noise): cut from both
    hh, ww = min(final_lr.shape[0], final_hr.shape[0] // scale), min(final_lr.shape[1], final_hr.shape[1] // scale)
    t, b, l, r = unmatched_edges(final_lr[:hh, :ww], final_hr[:hh * scale, :ww * scale], cfg.min_lr_width, cfg.min_lr_height)
    if t or b or l or r:
        final_lr = final_lr[t:hh - b, l:ww - r]
        final_hr = final_hr[t * scale:(hh - b) * scale, l * scale:(ww - r) * scale]
        rect = Rect(rect.left + l, rect.top + t, rect.left + ww - r, rect.top + hh - b)
        method_parts.append("trim")

    # Enforce exact integer dimensions: HR == scale * LR, even LR
    lr_h = final_lr.shape[0] - (final_lr.shape[0] % 2)
    lr_w = final_lr.shape[1] - (final_lr.shape[1] % 2)
    lr_h = min(lr_h, final_hr.shape[0] // scale)
    lr_w = min(lr_w, final_hr.shape[1] // scale)
    lr_h -= lr_h % 2
    lr_w -= lr_w % 2

    if lr_w < cfg.min_lr_width or lr_h < cfg.min_lr_height:
        return AlignResult(
            ok=False,
            reason=f"too_small_final ({lr_w}x{lr_h})",
            method_used="+".join(method_parts),
            ncc_before=ncc_before,
            flow_grad_range=flow_grad_range,
            flow_grad_std=flow_grad_std,
        )

    final_lr = np.ascontiguousarray(final_lr[:lr_h, :lr_w])
    final_hr = np.ascontiguousarray(final_hr[:lr_h * scale, :lr_w * scale])

    ncc_after = _norm_luma_ncc(final_lr, final_hr)
    if ncc_after < cfg.min_post_align_ncc:
        return AlignResult(
            ok=False,
            reason=f"low_post_align_ncc ({ncc_after:.3f} < {cfg.min_post_align_ncc:.2f})",
            method_used="+".join(method_parts),
            ncc_before=ncc_before,
            ncc_after=ncc_after,
            flow_grad_range=flow_grad_range,
            flow_grad_std=flow_grad_std,
        )

    return AlignResult(
        ok=True,
        method_used="+".join(method_parts),
        ncc_before=ncc_before,
        ncc_after=ncc_after,
        flow_grad_range=flow_grad_range,
        flow_grad_std=flow_grad_std,
        lr_aligned=final_lr,
        hr_aligned=final_hr,
        valid_rect_lr=rect,
    )
