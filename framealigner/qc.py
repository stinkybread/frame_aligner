"""
Unified Quality Control & Blended/Ghost-Frame Detector (Zero External Dependencies).

Combines three complementary ghost/blend signals:
  1. Shifted-Copy Blend Opacity (v2/v3 kernel-residual block clustering):
     Fits a per-pair 3x3 linear kernel K: HR -> LR to absorb softness/halos/sub-pixel
     shift, then solves (LR - K*HR) ~ alpha * (K*HR(p+d) - K*HR(p)) per 64px block
     and clusters blocks sharing a single ghost displacement vector d.
  2. Foreign-Edge Opacity (v3 scene-cut / pose / mouth-flap blend check):
     Detects LR residual edges far from any HR edge and estimates blend opacity.
  3. Flat-Region Color Consistency (catches same-brightness color blends):
     Maps quantized HR colors to median LR color on HR-flat pixels and measures
     the share of flat pixels deviating strongly from their bin's color.

Also includes alignment artifact checks (black border intrusion, repeating edge
smears, exact scale mismatch) and diagnostic overlay rendering for the Web Studio.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import cv2
import numpy as np

from .config import QCConfig
from .distortion import local_shifts


@dataclass
class QCResult:
    passed: bool = True
    quarantine: bool = False
    severity: str = "clean"          # clean | light | strong | artifact
    ghost_score: float = 0.0         # max(shifted_alpha, foreign_alpha)
    shifted_alpha: float = 0.0
    ghost_blocks: int = 0
    ghost_shift_px: float = 0.0
    foreign_alpha: float = 0.0
    foreign_pct: float = 0.0
    color_ghost_share: float = 0.0
    misaligned_pct: float = 0.0
    different_content: bool = False  # the two releases don't show the same thing
    content_score: Optional[dict] = None  # None = not checked
    misplaced: bool = False          # part of the picture doesn't line up
    misplaced_pct: Optional[float] = None  # None = not checked
    artifact_flags: List[str] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "quarantine": self.quarantine,
            "severity": self.severity,
            "ghost_score": round(self.ghost_score, 4),
            "shifted_alpha": round(self.shifted_alpha, 4),
            "ghost_blocks": self.ghost_blocks,
            "ghost_shift_px": round(self.ghost_shift_px, 2),
            "foreign_alpha": round(self.foreign_alpha, 4),
            "foreign_pct": round(self.foreign_pct, 2),
            "color_ghost_share": round(self.color_ghost_share, 4),
            "misaligned_pct": round(self.misaligned_pct, 2),
            "different_content": self.different_content,
            "content_score": self.content_score,
            "misplaced": self.misplaced,
            "misplaced_pct": self.misplaced_pct,
            "artifact_flags": self.artifact_flags,
            "reasons": self.reasons,
        }


# Real pairs that line up have hardly any windows off: at most 3 percent on 208 Sherlock Hound pairs.
# Angel Cop pairs with a stretched side that still passed every other check had up to 14.
MISPLACED_PX = 1.5
MISPLACED_GAIN = 0.1
MISPLACED_PCT = 5.0


# ============================================================================
# ALIGNMENT ARTIFACT CHECKS
# ============================================================================

def check_alignment_artifacts(
    lr_img: np.ndarray, hr_img: np.ndarray, scale: int, cfg: QCConfig
) -> List[str]:
    """Detect black borders, repeating edge smears, or scale mismatch on aligned pair."""
    flags: List[str] = []
    lh, lw = lr_img.shape[:2]
    hh, hw = hr_img.shape[:2]

    if hw != lw * scale or hh != lh * scale:
        flags.append(f"scale_mismatch({lw}x{lh} vs {hw}x{hh}, expected {scale}x)")

    gray = cv2.cvtColor(hr_img, cv2.COLOR_BGR2GRAY)
    lr_gray = cv2.cvtColor(cv2.resize(lr_img, (hw, hh), interpolation=cv2.INTER_NEAREST), cv2.COLOR_BGR2GRAY)

    # 1. Black border intrusion: detect solid pure-black border strips (warp/letterbox
    #    failure), NOT dark night scenes (which have dark shadows but not solid <=3 strips)
    edge_sz = max(4, min(hh, hw) // 40)
    dark_thr = min(cfg.black_border_threshold, 4)
    for name, cut in (
        ("top", np.s_[:edge_sz, :]),
        ("bottom", np.s_[-edge_sz:, :]),
        ("left", np.s_[:, :edge_sz]),
        ("right", np.s_[:, -edge_sz:]),
    ):
        # Black in both pictures is a black background, which is part of the scene
        if float(np.mean(gray[cut] <= dark_thr)) >= 0.92 and float(np.mean(lr_gray[cut] <= dark_thr + 4)) < 0.5:
            # Verify interior actually has visible picture (not an intentional black fade)
            if float(np.percentile(gray, 90)) > 30.0:
                flags.append(f"black_border_{name}")
                break

    # 2. Repeating edge smears (BORDER_REPLICATE warp artifact: zero perpendicular
    #    gradient while the edge itself contains real texture — avoids false positives on clean skies)
    strip = 10
    if hh > 2 * strip and hw > 2 * strip:
        for name, e, perp_axis, along_axis in (
            ("top", gray[:strip, :], 0, 1),
            ("bottom", gray[-strip:, :], 0, 1),
            ("left", gray[:, :strip], 1, 0),
            ("right", gray[:, -strip:], 1, 0),
        ):
            ef = e.astype(np.float32)
            perp_diff = float(np.mean(np.abs(np.diff(ef, axis=perp_axis))))
            along_std = float(np.mean(np.std(ef, axis=along_axis)))
            if perp_diff < 0.25 and along_std > max(8.0, cfg.edge_std_threshold * 2.0):
                flags.append(f"edge_smear_{name}")
                break

    return flags


# ============================================================================
# DIFFERENT CONTENT: SAME SHOT, BUT NOT THE SAME PICTURE
# ============================================================================

def check_lines_up(lr_img: np.ndarray, hr_img: np.ndarray) -> Tuple[bool, float]:
    """
    Is any part of an aligned pair shifted? Measures many small windows on their own, because a
    stretched side hardly lowers the score of the whole frame.

    Returns (misplaced, percent of windows more than 1.5 LR pixels off).
    """
    h, w = lr_img.shape[:2]
    lr, hr = (cv2.cvtColor(i, cv2.COLOR_BGR2GRAY).astype(np.float32) for i in (lr_img, cv2.resize(hr_img, (w, h), interpolation=cv2.INTER_AREA)))
    s = local_shifts(lr, hr)
    # Blurry parts fit about as well anywhere nearby, so the other place has to fit clearly better
    off = int(np.sum((np.hypot(s[:, 2], s[:, 3]) > MISPLACED_PX) & (s[:, 4] > MISPLACED_GAIN)))
    pct = 100.0 * off / max(1, len(s))
    return off >= 12 and pct >= MISPLACED_PCT, round(pct, 1)


def check_same_content(lr_img: np.ndarray, hr_img: np.ndarray) -> Tuple[bool, dict]:
    """
    Find parts of an aligned pair that differ between the two releases: credits set in another
    font, a title card shot again with a character lying differently, something missing from one.

    The picture as a whole still matches in these, so whole-frame scores don't notice. Returns
    (differs, measurements). Limits were set on 559 real LaserDisc and Blu-ray pairs.
    """
    h, w = lr_img.shape[:2]
    if h > 620:  # the limits below are in pixels of an SD picture
        w, h = round(w * 540 / h), 540
        lr_img = cv2.resize(lr_img, (w, h), interpolation=cv2.INTER_AREA)
    lr = cv2.cvtColor(lr_img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    hr = cv2.cvtColor(cv2.resize(hr_img, (w, h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32)
    far_off, moved = _local_disagreement(cv2.GaussianBlur(lr, (0, 0), 1.3), cv2.GaussianBlur(hr, (0, 0), 1.3))
    only_lr, only_hr, density = _one_sided_edges(cv2.GaussianBlur(lr, (0, 0), 1.0), cv2.GaussianBlur(hr, (0, 0), 1.0))

    edges = only_lr + only_hr
    differs = (
        moved >= 3                                       # something sits elsewhere
        or (min(only_lr, only_hr) >= 75 and edges >= 400)  # strong lines on both sides that the other lacks
        or density >= 30.0                               # something only one of them has
        or (far_off >= 40 and edges >= 200)              # a large area disagrees, with lines to show for it
    )
    return bool(differs), {"moved": moved, "far_off": far_off, "only_lr": only_lr, "only_hr": only_hr, "density": round(density, 1)}


def _local_disagreement(lr: np.ndarray, hr: np.ndarray, size: int = 48, step: int = 16, near: int = 2, far: int = 14) -> Tuple[int, int]:
    """
    Compare small windows, allowing `near` pixels of slack. Returns the size, in windows, of the
    largest patch that doesn't agree, and of the largest patch that agrees a few pixels further away.
    """
    h, w = lr.shape
    if h < size + 16 + step or w < size + 16 + step:
        return 0, 0
    box = lambda x: cv2.boxFilter(x, cv2.CV_32F, (size, size), borderType=cv2.BORDER_REPLICATE)  # noqa: E731
    mean_l = box(lr)
    var_l = box(lr * lr) - mean_l ** 2
    best = np.full(lr.shape, -1.0, np.float32)
    for dy in range(-near, near + 1):
        for dx in range(-near, near + 1):
            s = cv2.warpAffine(hr, np.float32([[1, 0, dx], [0, 1, dy]]), (w, h), borderMode=cv2.BORDER_REPLICATE)
            mean_s = box(s)
            var_s = box(s * s) - mean_s ** 2
            if dx == dy == 0:
                detailed = (var_l > 81.0) & (var_s > 81.0)  # nothing to compare on flat colour
            best = np.maximum(best, (box(lr * s) - mean_l * mean_s) / np.sqrt(np.maximum(var_l * var_s, 1.0)))

    ys, xs = np.arange(8, h - size - 8, step), np.arange(8, w - size - 8, step)
    centres = np.ix_(ys + size // 2, xs + size // 2)
    off = detailed[centres] & (best[centres] < 0.6)
    moved = np.zeros_like(off)
    pad = cv2.copyMakeBorder(hr, far, far, far, far, cv2.BORDER_REPLICATE)
    for i, j in zip(*np.nonzero(off)):
        y, x = ys[i], xs[j]
        here = best[y + size // 2, x + size // 2]
        found = cv2.matchTemplate(pad[y:y + size + 2 * far, x:x + size + 2 * far], lr[y:y + size, x:x + size], cv2.TM_CCOEFF_NORMED).max()
        moved[i, j] = found > 0.75 and found - here > 0.25

    def largest(mask):
        n, _, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
        return int(st[1:, cv2.CC_STAT_AREA].max()) if n > 1 else 0
    return largest(off), largest(moved)


def _one_sided_edges(lr: np.ndarray, hr: np.ndarray) -> Tuple[int, int, float]:
    """
    Strong edges in one picture with nothing near them in the other: (only in LR, only in HR,
    densest spot in percent). Ghosts and noise are far weaker than this and don't count.
    """
    lr = (lr - lr.mean()) * (float(hr.std()) / max(float(lr.std()), 1.0)) + hr.mean()
    grad = lambda y: cv2.magnitude(cv2.Sobel(y, cv2.CV_32F, 1, 0), cv2.Sobel(y, cv2.CV_32F, 0, 1)) / 4.0  # noqa: E731
    gl, gh = grad(lr), grad(hr)
    strong = 0.6 * max(12.0, float(np.percentile(gh, 97)))
    reach = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    counts, density = [], 0.0
    for a, b in ((gl, gh), (gh, gl)):
        m = ((a > strong) & (cv2.dilate(b, reach) < 0.3 * a)).astype(np.uint8)
        m[:8] = m[-8:] = 0
        m[:, :8] = m[:, -8:] = 0
        n, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
        keep = np.zeros(n, bool)
        keep[1:] = st[1:, cv2.CC_STAT_AREA] >= 6
        alone = keep[lab]
        counts.append(int(alone.sum()))
        density = max(density, 100.0 * float(cv2.boxFilter(alone.astype(np.float32), -1, (48, 48)).max()))
    return counts[0], counts[1], density


# ============================================================================
# GHOST / BLENDED-FRAME DETECTION PRIMITIVES
# ============================================================================

def _luma(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2YCrCb)[:, :, 0].astype(np.float32)


def _grad(y: np.ndarray) -> np.ndarray:
    gx = cv2.Sobel(y, cv2.CV_32F, 1, 0, ksize=3) / 8.0
    gy = cv2.Sobel(y, cv2.CV_32F, 0, 1, ksize=3) / 8.0
    return cv2.magnitude(gx, gy) * 2.0


def _prep_ghost_luma(lr_img: np.ndarray, hr_img: np.ndarray, blur_sigma: float) -> Tuple[np.ndarray, np.ndarray]:
    h, w = lr_img.shape[:2]
    lr = _luma(lr_img)
    hr = _luma(cv2.resize(hr_img, (w, h), interpolation=cv2.INTER_AREA))
    if blur_sigma > 0:
        lr = cv2.GaussianBlur(lr, (0, 0), blur_sigma)
        hr = cv2.GaussianBlur(hr, (0, 0), blur_sigma)
    lv, hv = lr.ravel(), hr.ravel()
    var = float(np.var(lv))
    if var > 1e-3:
        a = float(np.clip(np.cov(lv, hv, bias=True)[0, 1] / var, 0.5, 2.0))
        b = float(hv.mean() - a * lv.mean())
        lr = lr * a + b
    return lr, hr


def _fit_hr_to_lr_kernel(lr: np.ndarray, hr: np.ndarray, r: int = 1, step: int = 3) -> np.ndarray:
    """Least-squares 3x3 linear filter + bias mapping HR -> LR to absorb softness/halos."""
    h, w = hr.shape
    hp = cv2.copyMakeBorder(hr, r, r, r, r, cv2.BORDER_REPLICATE)
    ys, xs = np.mgrid[0:h:step, 0:w:step]
    cols = [hp[ys + dy + r, xs + dx + r].ravel() for dy in range(-r, r + 1) for dx in range(-r, r + 1)]
    A = np.stack(cols + [np.ones(ys.size, dtype=np.float32)], axis=1).astype(np.float64)
    y = lr[ys, xs].ravel().astype(np.float64)
    reg = 1e-2 * np.eye(A.shape[1])
    reg[-1, -1] = 0.0
    coef = np.linalg.solve(A.T @ A + reg * len(y), A.T @ y)
    K = coef[:-1].reshape(2 * r + 1, 2 * r + 1).astype(np.float32)
    return cv2.filter2D(hr, -1, K, borderType=cv2.BORDER_REPLICATE) + float(coef[-1])


def _shifted_ghost_blocks(lr: np.ndarray, hk: np.ndarray, cfg: QCConfig):
    """Per-block shifted-copy blend opacity estimation."""
    h, w = lr.shape
    S = cfg.ghost_max_shift
    bs = max(16, cfg.ghost_block_px)
    min_shift = 4.5
    abs_floor = 5.0
    g = _grad(hk)
    strong = g > abs_floor
    if strong.mean() < 0.002:
        return None
    t = max(abs_floor, 0.10 * float(np.percentile(g[strong], 90)))
    R = lr - hk
    hp = cv2.copyMakeBorder(hk, S, S, S, S, cv2.BORDER_REPLICATE)
    hp2 = hp * hp
    yy, xx = np.mgrid[-S:S + 1, -S:S + 1]
    small = np.hypot(yy, xx) < min_shift

    blocks = []
    for y0 in range(0, h - bs // 2, bs):
        for x0 in range(0, w - bs // 2, bs):
            if (g[y0:y0 + bs, x0:x0 + bs] > t).mean() < 0.03:
                continue
            Rb = R[y0:y0 + bs, x0:x0 + bs]
            Hb = hk[y0:y0 + bs, x0:x0 + bs]
            bh, bw = Rb.shape
            n = bh * bw
            sR = float(Rb.sum())
            var_r = float((Rb * Rb).sum()) - sR * sR / n
            blk = dict(y0=y0, x0=x0, h=bh, w=bw, F=0.0, alpha=0.0, dy=0, dx=0, Fopp=0.0)
            if var_r / n < 2.0:
                blocks.append(blk)
                continue
            reg = hp[y0:y0 + bh + 2 * S, x0:x0 + bw + 2 * S]
            reg2 = hp2[y0:y0 + bh + 2 * S, x0:x0 + bw + 2 * S]
            ones = np.ones_like(Rb)
            sHs = cv2.matchTemplate(reg, ones, cv2.TM_CCORR)
            sHs2 = cv2.matchTemplate(reg2, ones, cv2.TM_CCORR)
            sRHs = cv2.matchTemplate(reg, Rb, cv2.TM_CCORR)
            sHHs = cv2.matchTemplate(reg, Hb, cv2.TM_CCORR)
            sH = float(Hb.sum())
            sD = sHs - sH
            var_d = np.maximum(sHs2 - 2.0 * sHHs + float((Hb * Hb).sum()) - sD * sD / n, 1e-3)
            cov = (sRHs - float((Rb * Hb).sum())) - sR * sD / n
            alpha = cov / var_d
            F = np.where(alpha > 0, cov * cov / var_d, 0.0) / var_r
            F[small] = -1.0
            v, u = np.unravel_index(int(np.argmax(F)), F.shape)
            dy, dx = int(v - S), int(u - S)
            ov, ou = S - dy, S - dx
            blk.update(
                F=float(F[v, u]),
                alpha=float(alpha[v, u]),
                dy=dy,
                dx=dx,
                Fopp=float(F[max(0, ov - 1):ov + 2, max(0, ou - 1):ou + 2].max()),
            )
            blocks.append(blk)
    return blocks


def _cluster_ghost_blocks(blocks: list, max_shift: int, cluster_tol: int = 2) -> list:
    # A best shift on the rim of the search is no match at all: it's what soft shading and colour
    # differences give, and it used to set aside clean frames
    good = [
        b for b in blocks
        if b["F"] >= 0.40 and 0.05 <= b["alpha"] <= 0.70 and b["Fopp"] < 0.7 * b["F"]
        and max(abs(b["dy"]), abs(b["dx"])) < max_shift - 1
    ]
    clusters = []
    for b in sorted(good, key=lambda x: -x["F"]):
        for c in clusters:
            if abs(c["dy"] - b["dy"]) <= cluster_tol and abs(c["dx"] - b["dx"]) <= cluster_tol:
                c["m"].append(b)
                break
        else:
            clusters.append(dict(dy=b["dy"], dx=b["dx"], m=[b]))
    for c in clusters:
        c["n"] = len(c["m"])
        c["alpha"] = float(np.median([b["alpha"] for b in c["m"]]))
    return clusters


def _foreign_ghost_edges(lr: np.ndarray, hk: np.ndarray) -> Tuple[float, float, Optional[np.ndarray]]:
    """Detect LR edges absent from HR (scene-cut blends, mouth-flap/pose blends)."""
    gH, gR = _grad(hk), _grad(lr - hk)
    abs_floor = 5.0
    strong = gH > abs_floor
    if strong.mean() < 0.002:
        return 0.0, 0.0, None
    ref = float(np.percentile(gH[strong], 90))
    edges = gH > 0.15 * ref
    near = cv2.dilate(edges.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))) > 0
    f = ((gR > max(abs_floor, 0.12 * ref)) & ~near).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(f, connectivity=8)
    keep = np.zeros(n, dtype=bool)
    keep[1:] = st[1:, cv2.CC_STAT_AREA] >= 12
    fmask = keep[lab]
    if not fmask.any():
        return 0.0, 0.0, fmask
    pct = 100.0 * float(fmask.sum()) / max(1, int(edges.sum()))
    return pct, float(np.median(gR[fmask]) / (ref + 1e-6)), fmask


def _color_consistency_ghost(lr_img: np.ndarray, hr_img: np.ndarray) -> Tuple[float, np.ndarray]:
    """
    Flat-region HR->LR color map consistency check.
    In a clean pair, every quantized HR color maps to ONE LR color regardless of
    grading. In a blend, a second frame showing through splits that mapping.
    """
    h, w = lr_img.shape[:2]
    Lb = cv2.GaussianBlur(lr_img.astype(np.float32), (0, 0), 1.0)
    Hb = cv2.GaussianBlur(cv2.resize(hr_img, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32), (0, 0), 1.0)
    g = _luma(Hb.astype(np.uint8))
    gm = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1))
    flat = cv2.erode((gm < 14.0).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    m = 8
    flat[:m] = flat[-m:] = False
    flat[:, :m] = flat[:, -m:] = False

    q = 16
    idx = (np.clip(Hb, 0, 255) * (q / 256.0)).astype(np.int32)
    key = (idx[..., 0] * q + idx[..., 1]) * q + idx[..., 2]
    k, Lf = key[flat], Lb[flat]
    P = np.full(Lb.shape, np.nan, dtype=np.float32)
    if k.size >= 500:
        order = np.argsort(k, kind="stable")
        ks, Ls = k[order], Lf[order]
        cut = np.flatnonzero(np.diff(ks)) + 1
        for s0, e0 in zip(np.r_[0, cut], np.r_[cut, ks.size]):
            if e0 - s0 >= 25:
                P[key == ks[s0]] = np.median(Ls[s0:e0], axis=0)
    ok = flat & ~np.isnan(P[..., 0])
    resid = np.where(ok, np.linalg.norm(np.nan_to_num(Lb - P), axis=2), 0.0).astype(np.float32)
    rf = resid[ok]
    if rf.size < 500:
        return 0.0, resid
    return float((rf > 18.0).mean()), resid


# ============================================================================
# MAIN QC ENTRY POINT & DIAGNOSTIC OVERLAY
# ============================================================================

def evaluate_pair_qc(
    lr_img: np.ndarray,
    hr_img: np.ndarray,
    scale: int,
    cfg: QCConfig,
    want_overlay: bool = False,
) -> Tuple[QCResult, Optional[np.ndarray]]:
    """Run alignment artifact checks + unified ghost/blend checks on an aligned pair."""
    res = QCResult()
    overlay = None

    # 1. Alignment artifacts
    if cfg.enable_artifact_qc:
        res.artifact_flags = check_alignment_artifacts(lr_img, hr_img, scale, cfg)
        if res.artifact_flags:
            res.passed = False
            res.quarantine = True
            res.severity = "artifact"
            res.reasons.extend(res.artifact_flags)

    # 2. Do both releases show the same picture here?
    if cfg.enable_content_check:
        res.different_content, res.content_score = check_same_content(lr_img, hr_img)
        if res.different_content:
            res.passed = False
            res.quarantine = True
            res.reasons.append("different_content")

    # 3. Does every part line up?
    if cfg.enable_lineup_check:
        res.misplaced, res.misplaced_pct = check_lines_up(lr_img, hr_img)
        if res.misplaced:
            res.passed = False
            res.quarantine = True
            res.reasons.append("misplaced")

    # 4. Unified ghost / blend detection
    if cfg.enable_ghost_check:
        lr_y, hr_y = _prep_ghost_luma(lr_img, hr_img, cfg.ghost_blur_sigma)
        hk = _fit_hr_to_lr_kernel(lr_y, hr_y, r=1)
        blocks = _shifted_ghost_blocks(lr_y, hk, cfg)

        clusters = []
        main_cluster = None
        fmask = None

        if blocks:
            nb = len(blocks)
            clusters = [c for c in _cluster_ghost_blocks(blocks, cfg.ghost_max_shift) if c["n"] >= cfg.ghost_min_blocks]
            mis = sum(1 for b in blocks if b["F"] >= 0.40 and b["alpha"] > 0.70)
            res.misaligned_pct = 100.0 * mis / max(1, nb)
            if clusters:
                main_cluster = max(clusters, key=lambda c: (c["n"] * c["alpha"], c["n"]))
                res.shifted_alpha = main_cluster["alpha"]
                res.ghost_blocks = main_cluster["n"]
                res.ghost_shift_px = float(np.hypot(main_cluster["dy"], main_cluster["dx"]))

        if cfg.ghost_check_foreign:
            fp, fa, fmask = _foreign_ghost_edges(lr_y, hk)
            res.foreign_pct = fp
            res.foreign_alpha = fa if fp >= cfg.ghost_foreign_min_pct else 0.0

        if cfg.ghost_check_color_consistency:
            c_share, _ = _color_consistency_ghost(lr_img, hr_img)
            res.color_ghost_share = c_share

        res.ghost_score = max(res.shifted_alpha, res.foreign_alpha)

        if res.severity != "artifact":
            if res.ghost_score >= cfg.ghost_strong_alpha or (
                cfg.ghost_check_color_consistency and res.color_ghost_share >= cfg.ghost_color_share_thr
            ):
                res.severity = "strong"
            elif res.ghost_score >= cfg.ghost_light_alpha:
                res.severity = "light"

        if res.severity == "strong" or (cfg.ghost_quarantine_light and res.severity == "light"):
            if res.shifted_alpha >= cfg.ghost_light_alpha:
                res.reasons.append(f"shifted_ghost(a={res.shifted_alpha:.2f}, {res.ghost_blocks}blk, {res.ghost_shift_px:.0f}px)")
            if res.foreign_alpha >= cfg.ghost_light_alpha:
                res.reasons.append(f"foreign_ghost(a={res.foreign_alpha:.2f}, {res.foreign_pct:.1f}%)")
            if cfg.ghost_check_color_consistency and res.color_ghost_share >= cfg.ghost_color_share_thr:
                res.reasons.append(f"color_blend({res.color_ghost_share:.1%})")
            if cfg.ghost_quarantine:
                res.passed = False
                res.quarantine = True

        if want_overlay:
            over = (cv2.cvtColor(np.clip(lr_y, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR) * 0.65).astype(np.uint8)
            if fmask is not None and res.foreign_pct >= cfg.ghost_foreign_min_pct:
                over[fmask] = (255, 0, 255)  # magenta = foreign ghost edges
            for c in clusters:
                t = float(np.clip((c["alpha"] - 0.10) / 0.35, 0.0, 1.0))
                col = (0, int(220 * (1.0 - t)), 255)
                th = 2 if c is main_cluster else 1
                for b in c["m"]:
                    cv2.rectangle(over, (b["x0"], b["y0"]), (b["x0"] + b["w"] - 1, b["y0"] + b["h"] - 1), col, th)
                    cx, cy = b["x0"] + b["w"] // 2, b["y0"] + b["h"] // 2
                    cv2.arrowedLine(over, (cx, cy), (cx + b["dx"], cy + b["dy"]), col, 1, tipLength=0.3)
            overlay = over

    return res, overlay
