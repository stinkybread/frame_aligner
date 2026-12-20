"""
auto_ivtc 1.16.0-vk  (CACHE_FORMAT 1.6.0)
Bit-exact, ghost-aware automatic IVTC & provenance engine for VapourSynth and Vapourkit8.

Works seamlessly across inputs in the wild:
  * 3:2 hard-telecined NTSC (29.97i) with or without 1st-field phosphor/tube lag ghosts (BGC, Goku, City Hunter, M-66),
    mirrored last-field lead ghosts (Golden Boy), NTSC dot crawl (One Piece), heavy film grain, and steady field shading.
  * Soft-pulldown & hybrid soft/hard MPEG-2 streams (both rff=1 expanded streams and Vapourkit8's default rff=0
    BestSource clips, automatically expanding hybrid RepeatField flags in-memory or fast-pathing pure 23.976p).
  * Whole-frame 29.97p deinterlaced/blended progressive transfers (Burn Up W LD) with continuous banded 4-of-5 DP
    and algebraic double-blend inversion B = ((2*AB - A) + (2*BC - C)) / 2.
  * Already-23.976p wild encodes (passes clean frames bit-exact; surgically repairs stray leftover combed frames).
  * PAL 25i (2:2 pulldown / phase-shifted field transfers -> 25p bit-exact weaves + lossless QTGMC fallback).
  * Pure native 29.97p / 59.94i video extras/interviews (kept at 29.97p when OUTPUT_RATE="auto", or VFR with timecodes).
  * Arbitrary bit depths & formats: 8, 10 (Hi10p), 12, and 16-bit integer YUV/GRAY (native 16-bit in Vapourkit8!),
    32-bit float, RGB, 4:2:0 / 4:2:2 / 4:4:4, and non-mod-4 capture heights such as 720x486 4:2:0 (losslessly padded
    at bottom and cropped back with 100% bit-exactness on woven frames).

Upgrades in 1.16.0-vk over 1.15.1+test20:
  1. 4-Field Instrumental-Variable Ghost Estimator (GHOST_ESTIMATOR="iv4", CACHE_FORMAT 1.6.0):
     Eliminates shared-reference errors-in-variables positive grain bias E[num] = +sigma^2 and cancels quadrature NTSC
     dot crawl across four independent fields (i-1, i, i+1, i+2), retiring the 4-layer grain-bias heuristic patch stack.
  2. Antisymmetric transfer field-shading estimation: enforces Top-Bottom == -(Bottom-Top) so slow (>5s) localized
     fades/glows are never absorbed as steady field shading.
  3. Dual-parity motion mask in measure_small_combing(): checks same-parity motion on BOTH field i and field i+1,
     closing the single-field/60i transient combing blind spot on odd-offset fields.
  4. Sound _sync_keeper(): runs AFTER assess_repairs(), guards empty clip-tail ranges, dynamically re-validates
     surviving neighbors after each drop (never double-dropping both copies of a drawing), and avoids 5->3 double
     decimation of 29.97p sections ahead of zero-motion SYNC_STILL holds.
  5. Strict whole-frame provenance: unavoidable WF_CUTMIX blends are marked blend_risk=True (original=no), and held-C
     fallbacks validate C's cleanliness and actual survival in kept_set.
  6. Deterministic pre-plan tcomb measurement: Run 1 == Run 2 == post-VFR Run cache idempotence regardless of
     LOOK_SWITCH or COMB_CHECK settings.
  7. Async, VOB-cell-safe soft-pulldown detection reading RepeatField directly + Trim-safe content-hashed caching.
"""
from __future__ import annotations

import bisect
import csv
import hashlib
import html
import io
import json
import os
import struct
import sys
import tempfile
import time
import zlib
from collections import Counter
from dataclasses import dataclass, replace, fields as dc_fields
from pathlib import Path
from typing import Any

__version__ = "1.16.0-vk"
CACHE_FORMAT = "1.6.0"

import numpy as np
import vapoursynth as vs
from vstools import core, initialize_clip, depth, DitherType, remap_frames
from vsdeinterlace import QTempGaussMC
from vsaa import NNEDI3


def _arg(name: str, default: Any) -> Any:
    """Allow vspipe -a KEY=VALUE injection while preserving normal top-level variable defaults."""
    if name not in globals():
        return default
    v = globals()[name]
    if isinstance(default, bool) and isinstance(v, (str, bytes)):
        s = v.decode() if isinstance(v, bytes) else v
        return s.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int) and not isinstance(default, bool) and isinstance(v, (str, bytes)):
        return int(v.decode() if isinstance(v, bytes) else v)
    if isinstance(default, float) and isinstance(v, (str, bytes)):
        return float(v.decode() if isinstance(v, bytes) else v)
    if isinstance(default, str) and isinstance(v, bytes):
        return v.decode()
    return v


# ---------------- standalone / default settings ----------------
SRC = _arg("SRC", r"")
TFF = _arg("TFF", "auto")                # "auto" | True | False
LOADER = _arg("LOADER", "auto")          # "auto" | "lsmas" | "bs"
EXPORT = _arg("EXPORT", True)            # standalone mode: True = vspipe output, False = vsview tabs
RESIZE = _arg("RESIZE", False)           # True = 720x540 Spline36 at end (marks original=no)
QTGMC_ITERATIONS = _arg("QTGMC_ITERATIONS", 3)
QTGMC_SHARPEN = _arg("QTGMC_SHARPEN", 0.0)
QTGMC_QUALITY = _arg("QTGMC_QUALITY", "best")  # "best" | "eedi3" | "fast" | "legacy"
FRAMES = _arg("FRAMES", None)            # None or (start, end)
SAFE_DECODE = _arg("SAFE_DECODE", False)
MC_FILL = _arg("MC_FILL", True)
MC_FILL_MODE = _arg("MC_FILL_MODE", "release")  # "release" | "soft" | "soft_temp"
DESHIMMER = _arg("DESHIMMER", False)     # False | "rebuilt" | "all"
OUTPUT_RATE = _arg("OUTPUT_RATE", "auto")  # "auto" | "24" | "vfr" | "keep30"
COMB_CHECK = _arg("COMB_CHECK", True)
LEAD_BOB_CLEANEST = _arg("LEAD_BOB_CLEANEST", True)
MAX_CACHE_MB = _arg("MAX_CACHE_MB", None)  # None = respect host/Vapourkit cache; int = set core.max_cache_size
REPORT = _arg("REPORT", False)           # HTML report (<source>.report.html); auto-enabled in standalone CLI if unset
WRITE_CSV = _arg("WRITE_CSV", True)      # <source>.frames.csv provenance manifest
SHOW_HUD = _arg("SHOW_HUD", False)       # burn live per-frame decision HUD onto output
CACHE_DIR = _arg("CACHE_DIR", "")        # "" = beside source_path if writable, else <temp>/auto_ivtc_cache
OUT_DIR = _arg("OUT_DIR", "")            # "" = beside source_path if writable, else CACHE_DIR

MC_FILL_FIT = 3.0
MC_FILL_AGREE = 6.0
MC_FILL_GAIN = 1.5

GHOST_ESTIMATOR = _arg("GHOST_ESTIMATOR", "iv4")  # "iv4" (zero-grain-bias 4-field IV) | "ols_legacy" (1.15.1)
CACHE_STRICT_ID = True
CLEAN_STALE_TIMECODES = True
SHAPE_STRICT_NONNEG = True
CHROMA_CHECK = _arg("CHROMA_CHECK", False)
CHROMA_MAX = 6.0
CHROMA_COMB_RATIO = 4.0
PROG_BOTH_PARITIES = _arg("PROG_BOTH_PARITIES", True)
WF_DB_GATE = (0.15, 0.25)
WF_GAP_MAX = 10
WF_CUTMIX = (0.15, 0.5, 0.35)
WHOLE_FRAME_MODE = _arg("WHOLE_FRAME_MODE", "auto")  # "auto" | "off" | "force"
FAINT_GHOST_AMP = 3.0
LEFT_PAIR_SWITCH = True
UNBLEND_DECOMB = True
UNBLEND_CLEANUP = True
VIEWING_OUTPUT = False
VIEWING_DESHIMMER = "all"

# ---------------- algorithmic tuning ----------------
PHASE_SWITCH_COST = 24.0
COMB_CLEAN_WEIGHT = 4.0
ALPHA_WEIGHT = 4.0
BLEND_MAX = (0.15, 0.30)
VIDEO_SECTION = (12, 0.6)
FADE_MAX = 1.5
LOCAL_MAX = 1.5
FIELD_SHADING_MAX = 3.0
SHADING_WINDOW = 300
PAIR_TOL = (1.35, 0.3)
SHAPE_MAX = 4.0
HOLD_MAX = 5.0
STILL_PIXELS = 4
TRIPLE_TOL = (2.0, 1.0)
LEAD_DETECTION = True
LEAD_BIAS = 0.002
LEAD_SWITCH_COST = 60.0
MIXED_ORPHAN_DROP = True
MIXED_ORPHAN_ALPHA = (0.2, 0.85, 0.25)
MIXED_ORPHAN_MOTION = 40.0
ORPHAN_KEEP_UNIQUE = True
ORPHAN_UNIQUE = (0.6, 30.0)
SYNC_KEEPER = True
SYNC_MAX = 1.0
SYNC_WINDOW = 240
SYNC_PEAK_EXTRA = 1.5
SYNC_STILL = True
SYNC_TOL = 0.4
SYNC_RANK_EXCESS = True
SYNC_FROZEN = (1.5, 15.0, 3.0)
SYNC_FROZEN_NEED = 1.0
LEAD_NEEDS_GHOST = True
F2_LEAD_GHOST = True
F2_LEAD_MIN = 0.12
VFR_MIN_SLOTS = 4
VFR_GAP = 2
VFR_VIDEO_SHARE = 0.8
VFR_COMB_EVEN = 0.88
PROGRESSIVE_SECTIONS = True
PROGRESSIVE_WINDOW = 30
CUT_PICTURE_CALM = 30
PROGRESSIVE_MOTION = 8
GHOST_FREE = 0.06
GHOST_REPEAT_ALPHA = 0.85
DOTCRAWL_CHECK = True
DOTCRAWL_SHARE = 0.02
SOFT_PULLDOWN = True
GHOST_FREE_BLUR = 0.03
FIRST_CLEAN_ALPHA = 0.05
FIRST_CLEAN_MOTION = 50
# Retired by default under iv4 (0.0 = off); automatically enabled if GHOST_ESTIMATOR == "ols_legacy"
GHOST_FREE_ALPHA = 0.0
GHOST_ALPHA_RAW_MAX = 0.5
GHOST_ALPHA_SLOT_TCOMB = 20.0
RAW_MAX_TCOMB = 0.0
GHOST_WINDOW = 60
GHOST_MIN_SAMPLES = 4
DRIFT_MIN_SLIPS = 6
DRIFT_MAX_GAP = 2500
DRIFT_SHARE = 0.75
DRIFT_MIX_MIN = 0.15
LOOK_SWITCH = True
LOOK_SWITCH_BLENDED = True
LOOK_BOB_FALLBACK = True
LOOK_BOB_TC = 100.0
LOOK_BOB_SHAPE = 2.5
LOOK_BOB_ALT = 40.0
LOOK_BOB_CLEANEST = True
LOOK_SWITCH_MIN = 24.0
COMB_LOOK = 8
REPAIR_BEFORE_NOISE_GUARD = True
LEFT_PAIR_FLASH = False
STRONG_EDGE = (20, 2)
PAIR_12_ANY_STRONG = True
BOB_SAND = None
LAST_FIELD_MIX = 0.95
ORDER_RUN_MIN = 10
REPAIR = True
REPAIR_MIN_PIXELS = 3
REPAIR_DIFF = 10
REPAIR_GROW = (12, 3)
REPAIR_ALPHA = 0.5
REPAIR_LOW_MOTION = 4.0
REPAIR_LOW_MOTION_PIXELS = 300
REPAIR_COMB_MIN = 16
REPAIR_COMB_RATIO = 3.0
REPAIR_LEAK_MAX = 80
REPAIR_MAX_SHARE = 0.25

FIELD_S = 1001.0 / 60000.0

_MESSAGES: list[str] = []
_RUN: dict[str, Any] = {}


def log(*a: Any) -> None:
    msg = " ".join(str(x) for x in a)
    print(msg, file=sys.stderr, flush=True)
    _MESSAGES.append(msg)


# ---------------------------------------------------------------- format, bit-depth & clip helpers
def _sh(c: vs.VideoNode, k: int) -> vs.VideoNode:
    """Same length as c, frame i = c[i + k] clamped to clip ends (safe for tiny clips)."""
    n = c.num_frames
    if n <= 1 or k == 0:
        return c
    if n > abs(k) + 1:
        return c[k:] + c[-1] * k if k > 0 else c[0] * (-k) + c[:k]
    return remap_frames(c, [min(max(i + k, 0), n - 1) for i in range(n)])


def _to8_gray(src: vs.VideoNode) -> vs.VideoNode:
    """Extract luma as 8-bit GRAY8 without dithering (exact bit-shift for 8->16 Point-upshifted clips)."""
    y = src if src.format.color_family == vs.GRAY else core.std.ShufflePlanes(src, 0, vs.GRAY)
    if y.format.bits_per_sample == 8 and y.format.sample_type == vs.INTEGER:
        return y
    return depth(y, 8, dither_type=DitherType.NONE)


def _to8_metric(src: vs.VideoNode) -> vs.VideoNode:
    """8-bit YUV/GRAY view strictly for metric extraction; output pixels always come from native src."""
    f = src.format
    if f.bits_per_sample == 8 and f.sample_type == vs.INTEGER:
        return src
    return depth(src, 8, dither_type=DitherType.NONE)


def _prepare_wild_clip(clip: vs.VideoNode) -> tuple[vs.VideoNode, dict[str, Any]]:
    """Normalize arbitrary wild input clips (8..16-bit YUV/GRAY, float, RGB, or non-mod-4 4:2:0 heights like 720x486)
    into a field-splittable integer YUV/GRAY clip while tracking exact restoration metadata."""
    if not isinstance(clip, vs.VideoNode):
        raise vs.Error("auto_ivtc: input is not a VapourSynth VideoNode")
    if clip.format is None or clip.width == 0 or clip.height == 0:
        raise vs.Error("auto_ivtc: variable-format or variable-resolution clips are not supported; normalize first")
    if clip.width < 64 or clip.height < 48:
        raise vs.Error(f"auto_ivtc: picture too small ({clip.width}x{clip.height}; minimum 64x48)")
    if clip.height % 2 != 0:
        raise vs.Error(f"auto_ivtc: odd frame height ({clip.width}x{clip.height}) cannot hold two interlaced fields")

    meta: dict[str, Any] = dict(
        orig_format=clip.format,
        rgb_converted=False,
        float_converted=False,
        pad_bottom=0,
        lossless_format=True,
    )
    work = clip
    if work.format.color_family == vs.RGB:
        mat = "709" if work.height >= 720 else "170m"
        log(f"auto_ivtc: NOTE: RGB input ({work.format.name}) converted to YUV444P16 (matrix={mat}) for processing; "
            f"frames are not marked bit-exact original")
        work = core.resize.Point(work, format=vs.YUV444P16, matrix_s=mat)
        meta["rgb_converted"] = True
        meta["lossless_format"] = False
    elif work.format.color_family not in (vs.YUV, vs.GRAY):
        raise vs.Error(f"auto_ivtc: unsupported color family {work.format.name}")

    if work.format.sample_type == vs.FLOAT:
        target_fmt = core.query_video_format(
            work.format.color_family, vs.INTEGER, 16, work.format.subsampling_w, work.format.subsampling_h
        )
        log(f"auto_ivtc: NOTE: float input ({work.format.name}) quantized to {target_fmt.name} for field processing")
        work = depth(work, 16, sample_type=vs.INTEGER, dither_type=DitherType.NONE)
        meta["float_converted"] = True
        meta["lossless_format"] = False
    elif work.format.bits_per_sample < 8 or work.format.bits_per_sample > 16:
        raise vs.Error(f"auto_ivtc: unsupported bit depth {work.format.bits_per_sample} ({work.format.name})")

    sub_h = 1 << work.format.subsampling_h
    mod_h = 2 * sub_h
    rem = work.height % mod_h
    if rem != 0:
        pad_b = mod_h - rem
        # Edge-repeat bottom lines so original luma [0..H-1] and chroma [0..H/sub_h-1] remain 100% bit-exact after crop
        tail = core.std.Crop(work, top=work.height - pad_b)
        work = core.std.StackVertical([work, tail])
        meta["pad_bottom"] = pad_b
        log(f"auto_ivtc: NOTE: height {clip.height} is not a multiple of {mod_h} for {work.format.name}; "
            f"temporarily padded +{pad_b} bottom lines (cropped losslessly at output; weaves stay 100% bit-exact)")

    return work, meta


def _restore_wild_output(out: vs.VideoNode, meta: dict[str, Any]) -> vs.VideoNode:
    """Undo temporary bottom padding (and restore RGB if RGB was fed in)."""
    if meta.get("pad_bottom", 0) > 0:
        out = core.std.Crop(out, bottom=int(meta["pad_bottom"]))
    if meta.get("rgb_converted"):
        orig_fmt = meta["orig_format"]
        mat = "709" if out.height >= 720 else "170m"
        out = core.resize.Bicubic(out, format=orig_fmt.id, matrix_in_s=mat)
    return out


def _clip_digest(src8: vs.VideoNode) -> str:
    """Fast (<50 ms) 16-frame 32x32 luma content signature so trimmed or filtered clips in Vapourkit8 never collide
    with full-file caches, and caching works even when source_path is unavailable."""
    nf = src8.num_frames
    y = _to8_gray(src8)
    idx = sorted({int(round(i * (nf - 1) / 15.0)) for i in range(min(16, max(1, nf)))})
    thumbs = core.resize.Bilinear(remap_frames(y, idx), 32, 32)
    h = hashlib.sha1(f"vk16:{src8.width}x{src8.height}:{nf}:{src8.fps_num}/{src8.fps_den}:".encode())
    for fr in thumbs.frames():
        h.update(np.asarray(fr[0]).tobytes())
    return h.hexdigest()[:16]


def _dir_writable(d: Path) -> bool:
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / f".auto_ivtc_probe_{os.getpid()}"
        with open(probe, "wb") as fh:
            fh.write(b"1")
        probe.unlink()
        return True
    except OSError:
        return False


def _resolve_io_paths(source_path: str | None, clip_sig: str, nf: int, is_trimmed: bool,
                      cache_dir: str = "", out_dir: str = "") -> tuple[Path, Path]:
    """Return (cache_npz_path, output_base_path) safely handling read-only media, missing source_path, and Trims."""
    fallback_dir = Path(tempfile.gettempdir()) / "auto_ivtc_cache"
    fallback_dir.mkdir(parents=True, exist_ok=True)

    stem = f"clip_{clip_sig}"
    src_dir: Path | None = None
    if source_path and Path(source_path).exists():
        sp = Path(source_path)
        stem = sp.name if not is_trimmed else f"{sp.name}.trim_{nf}f_{clip_sig[:10]}"
        src_dir = sp.parent

    c_dir = Path(cache_dir) if cache_dir else (src_dir if (src_dir and _dir_writable(src_dir)) else fallback_dir)
    if not _dir_writable(c_dir):
        c_dir = fallback_dir

    o_dir = Path(out_dir) if out_dir else (src_dir if (src_dir and _dir_writable(src_dir)) else c_dir)
    if not _dir_writable(o_dir):
        o_dir = fallback_dir

    return c_dir / f"{stem}.auto_ivtc_cache.npz", o_dir / stem


# ---------------------------------------------------------------- wild stream & RFF inspection
def _probe_rff_and_regime(clip: vs.VideoNode) -> dict[str, Any]:
    """Fast 48-sample probe to classify wild stream framerate & detect unexpanded MPEG-2 RepeatField (rff=0) clips."""
    nf = clip.num_frames
    fps = (clip.fps_num / clip.fps_den) if clip.fps_den else 0.0
    if fps > 45.0:
        raise vs.Error(
            f"auto_ivtc: input is {fps:.3f} fps (already bob-deinterlaced to field rate). "
            f"Feed the original 29.97i / 25i / soft-telecined source before bobbing."
        )
    step = max(1, (nf - 1) // 48)
    if step % 5 == 0 and nf > 6:
        step += 1
    idx = list(range(0, nf, step))[:48]
    rff_vals = []
    tff_vals = []
    fb_vals = []
    for k in idx:
        p = clip.get_frame(k).props
        rff_vals.append(int(p.get("RepeatField", 0)))
        tf = p.get("TopFieldFirst", None)
        tff_vals.append(int(tf) if tf in (0, 1) else -1)
        fb = p.get("_FieldBased", None)
        fb_vals.append(int(fb) if fb in (0, 1, 2) else -1)

    has_rff = any(v == 1 for v in rff_vals)
    rff_share = float(np.mean([v == 1 for v in rff_vals])) if rff_vals else 0.0

    # 1. Already ~23.976 / 24.0 fps (either native 24p encode or 100% soft-pulldown opened with BestSource rff=0)
    if 23.4 <= fps <= 24.6:
        return dict(regime="progressive_24", fps=fps, has_rff=has_rff, rff_share=rff_share)

    # 2. Unexpanded hybrid soft+hard telecine (e.g. Vapourkit8 core.bs.VideoSource without rff=1: VFR or 24.6..29.85 fps)
    if has_rff and (fps == 0.0 or 24.6 < fps < 29.85 or (29.85 <= fps <= 30.1 and rff_share >= 0.08)):
        return dict(regime="expand_hybrid_rff", fps=fps, has_rff=True, rff_share=rff_share)

    # 3. PAL 25i / 25p (24.8..25.2 fps without NTSC RFF)
    if 24.75 <= fps <= 25.25 and not has_rff:
        return dict(regime="pal_25", fps=fps, has_rff=False, rff_share=0.0)

    # 4. Standard NTSC 29.97i / 30p (or arbitrary unflagged rate treated as 29.97i)
    return dict(regime="ntsc_30", fps=fps, has_rff=has_rff, rff_share=rff_share)


def expand_rff_in_memory(clip: vs.VideoNode) -> tuple[vs.VideoNode, np.ndarray, bool]:
    """Expand an rff=0 MPEG-2 clip containing RepeatField=1 flags into an exact 59.94 fields/s (30000/1001) interlaced
    clip in-memory, returning (expanded_clip, exact_softpair_array, dominant_tff). Works even after Trim or 16-bit upshift!"""
    nf = clip.num_frames
    # Single metadata pass via BlankClip + CopyFrameProps + async .frames()
    meta_clip = core.std.CopyFrameProps(
        core.std.BlankClip(width=8, height=8, format=vs.GRAY8, length=nf),
        clip,
        ["RepeatField", "TopFieldFirst", "_FieldBased"],
    )
    rep = np.zeros(nf, dtype=np.int32)
    tff_arr = np.full(nf, -1, dtype=np.int32)
    for c, fr in enumerate(meta_clip.frames()):
        p = fr.props
        rf = int(p.get("RepeatField", 0))
        rep[c] = 1 if rf == 1 else 0
        tf = p.get("TopFieldFirst", None)
        if tf in (0, 1):
            tff_arr[c] = int(tf)
        else:
            fb = p.get("_FieldBased", 0)
            if fb in (1, 2):
                tff_arr[c] = 1 if fb == 2 else 0

    # Determine output field parity order (TFF=True if top fields are even display indices)
    first_valid = next((int(v) for v in tff_arr if v in (0, 1)), 1)
    out_tff = bool(first_valid == 1)

    # Separate input clip with TFF=True so field 2*c is ALWAYS Top_c and field 2*c+1 is ALWAYS Bottom_c
    f_top_first = core.std.SeparateFields(core.std.SetFieldBased(clip, 2), tff=True)
    field_map: list[int] = []
    owners: list[int] = []
    cur_want_top = out_tff

    for c in range(nf):
        top_idx, bot_idx = 2 * c, 2 * c + 1
        c_tff = bool(tff_arr[c] == 1) if tff_arr[c] in (0, 1) else cur_want_top
        seq = [top_idx, bot_idx, top_idx] if (c_tff and rep[c]) else (
            [bot_idx, top_idx, bot_idx] if (not c_tff and rep[c]) else (
                [top_idx, bot_idx] if c_tff else [bot_idx, top_idx]
            )
        )
        for f_idx in seq:
            is_top = (f_idx % 2 == 0)
            if is_top != cur_want_top:
                # Non-seamless VOB cell join parity reset: duplicate previous field or skip 1 to preserve strict T/B alternation
                if field_map:
                    field_map.append(field_map[-1])
                    owners.append(-1)
                    cur_want_top = not cur_want_top
            field_map.append(f_idx)
            owners.append(c)
            cur_want_top = not cur_want_top

    if len(field_map) % 2 == 1:
        # Pad final odd field with opposite parity from last coded frame
        last_c = nf - 1
        pad_idx = (2 * last_c) if cur_want_top else (2 * last_c + 1)
        field_map.append(pad_idx)
        owners.append(-1)

    remapped_fields = remap_frames(f_top_first, field_map)
    # Assign proper _Field prop (2=Top, 1=Bottom) matching alternating cur_want_top starting at out_tff
    even_fb = 2 if out_tff else 1
    odd_fb = 1 if out_tff else 2
    ev = core.std.SetFieldProps(remapped_fields[0::2], _Field=even_fb) if hasattr(core.std, "SetFieldProps") else \
        core.std.SetFrameProps(remapped_fields[0::2], _Field=even_fb)
    od = core.std.SetFrameProps(remapped_fields[1::2], _Field=odd_fb)
    interleaved = core.std.Interleave([ev, od])
    woven = core.std.DoubleWeave(interleaved, tff=out_tff)[0::2]
    woven = core.std.SetFieldBased(woven, 2 if out_tff else 1)
    woven = core.std.AssumeFPS(woven, fpsnum=30000, fpsden=1001)

    own = np.asarray(owners, dtype=np.int32)
    alt = np.zeros(nf, dtype=bool)
    for c in range(nf):
        w = rep[max(0, c - 4):min(nf, c + 5)]
        alt[c] = (len(w) >= 5 and bool(np.any(w == 1)))
    same = np.zeros(len(own), dtype=bool)
    same[:-1] = (own[:-1] == own[1:]) & (own[:-1] >= 0)
    softpair = (same & alt[np.maximum(own, 0)]).astype(np.float64)
    log(f"auto_ivtc: expanded hybrid RepeatField flags in-memory ({nf} coded frames -> {woven.num_frames} frames @ 29.97i, "
        f"{'TFF' if out_tff else 'BFF'}, {soft_pulldown_coverage_pct(softpair):.0f}% soft-pulldown film fields)")
    return woven, softpair, out_tff


# ---------------------------------------------------------------- measurement
def _strong_flag_expr() -> str:
    band, run = int(STRONG_EDGE[0]), int(STRONG_EDGE[1])
    if band <= 0 or run <= 1:
        return "x y - abs 40 > 1 0 ?"
    e = " ".join(f"x[{j},0] y[{j},0] - abs 40 > F{j + run}!" for j in range(-(run - 1), run))
    wins = []
    for s0 in range(-(run - 1), 1):
        w = " ".join(f"F{j + run}@" for j in range(s0, s0 + run)) + " and" * (run - 1)
        wins.append(w)
    anyrun = " ".join(wins) + " or" * (len(wins) - 1)
    return f"{e} X {band} < X width {band} - >= or {anyrun} F{run}@ ? 1 0 ?"


def _crop_margins(w: int, h: int) -> tuple[int, int, int, int]:
    """Safe border crop for arbitrary wild resolutions (standard 720x240 field -> 16,16,4,4)."""
    cx = min(16, max(2, (w // 16) * 2))
    cy = min(4, max(2, (h // 24) * 2))
    return cx, cx, cy, cy


def measure(src: vs.VideoNode, tff: bool, flags: vs.VideoNode | None = None) -> dict[str, np.ndarray]:
    """Streaming single-pass field metrics (normalized 8-bit luma units).
    Upgrades in 1.16.0-vk:
      - 4-Field Instrumental-Variable Ghost Estimator (GHOST_ESTIMATOR='iv4') eliminating grain & dot-crawl bias
      - Antisymmetric parity field-shading estimation (Top-Bottom == -(Bottom-Top)) preventing fade absorption
      - Resolution-invariant active-pixel fraction for arbitrary wild dimensions."""
    y = _to8_gray(src)
    f = core.std.SeparateFields(core.std.SetFieldBased(y, 2 if tff else 1), tff)
    n = f.num_frames
    s = core.resize.Bilinear(f, max(8, f.width // 2), max(8, f.height // 2))
    a = core.std.PlaneStats(s, _sh(s, 1), prop="A")
    b = core.std.PlaneStats(s, _sh(s, 2), prop="S")
    wc_l, wc_r, wc_t, wc_b = _crop_margins(f.width, f.height * 2)
    w = core.std.Crop(core.std.DoubleWeave(f, tff), wc_l, wc_r, min(8, wc_t * 2), min(8, wc_b * 2))
    c = core.std.PlaneStats(core.akarin.Expr(w, "x x[0,-1] x[0,1] + 2 / - abs"), prop="C")

    cl, cr, ct, cb = _crop_margins(f.width, f.height)
    fc_s = core.akarin.Expr(core.std.Crop(f, cl, cr, ct, cb), "x 255 /", format=vs.GRAYS)
    blk = core.resize.Bilinear(fc_s, max(1, fc_s.width // 8), max(1, fc_s.height // 8))
    bx = core.std.PlaneStats(core.akarin.Expr([blk, _sh(blk, 2)], "x y - abs"), prop="B")
    m = core.std.CopyFrameProps(core.std.CopyFrameProps(a, b, ["SDiff"]), c, ["CAverage"])
    m = core.std.CopyFrameProps(m, bx, ["BMax"])

    kflag = core.std.Crop(core.akarin.Expr([f, _sh(f, 2)], _strong_flag_expr(), format=vs.GRAYS), 4, 4, 2, 2)
    kx = core.std.PlaneStats(core.resize.Bilinear(kflag, max(1, kflag.width // 8), max(1, kflag.height // 8)), prop="K")
    m = core.std.CopyFrameProps(m, kx, ["KMax"])

        ff = fc_s
    up = core.resize.Bilinear(ff, src_top=-0.5)
    dn = core.resize.Bilinear(ff, src_top=0.5)
    if not tff:
        up, dn = dn, up
    prev_al = core.std.Interleave([_sh(up, -1)[0::2], _sh(dn, -1)[1::2]])
    nxt_al = core.std.Interleave([_sh(up, 1)[0::2], _sh(dn, 1)[1::2]])
    r2 = _sh(ff, 2)

    use_iv4 = (GHOST_ESTIMATOR == "iv4")
    if use_iv4:
        # 4-field Instrumental-Variable estimator: x=f_i, y=f_{i+2}, z=prev_al (f_{i-1}), a=nxt_al (f_{i+1})
        # Instrument W = z - a compares same-parity fields with identical [0.5, 0.5] vertical filter -> zero edge alias
        # and zero shared-field noise cross-terms E[(x - y) * (z - a)] = 0 under independent grain!
        num = core.akarin.Expr([ff, r2, prev_al, nxt_al], "z a - W! W@ abs 0.03137 > x y - W@ * 0 ?")
        den = core.akarin.Expr([ff, r2, prev_al, nxt_al], "z a - W! W@ abs 0.03137 > z y - W@ * 0 ?")
        gww = core.akarin.Expr([prev_al, nxt_al], "x y - W! W@ abs 0.03137 > W@ W@ * 0 ?")
        msk = core.akarin.Expr([prev_al, nxt_al], "x y - abs 0.03137 > 1 0 ?")
        g = core.std.CopyFrameProps(core.std.PlaneStats(num, prop="GN"), core.std.PlaneStats(den, prop="GD"), ["GDAverage"])
        g = core.std.CopyFrameProps(g, core.std.PlaneStats(gww, prop="GW"), ["GWAverage"])
        g = core.std.CopyFrameProps(g, core.std.PlaneStats(msk, prop="GM"), ["GMAverage"])
        m = core.std.CopyFrameProps(m, g, ["GNAverage", "GDAverage", "GWAverage", "GMAverage"])
    else:
        num = core.akarin.Expr([ff, r2, prev_al], "z y - D! D@ abs 0.03137 > x y - D@ * 0 ?")
        den = core.akarin.Expr([ff, r2, prev_al], "z y - D! D@ abs 0.03137 > D@ D@ * 0 ?")
        msk = core.akarin.Expr([ff, r2, prev_al], "z y - abs 0.03137 > 1 0 ?")
        g = core.std.CopyFrameProps(core.std.PlaneStats(num, prop="GN"), core.std.PlaneStats(den, prop="GD"), ["GDAverage"])
        g = core.std.CopyFrameProps(g, core.std.PlaneStats(msk, prop="GM"), ["GMAverage"])
        m = core.std.CopyFrameProps(m, g, ["GNAverage", "GDAverage", "GMAverage"])

    an = core.akarin.Expr([ff, nxt_al, prev_al], "z y - D! D@ abs 0.03137 > x y - D@ * 0 ?")
    ad = core.akarin.Expr([ff, nxt_al, prev_al], "z y - D! D@ abs 0.03137 > D@ D@ * 0 ?")
    am = core.akarin.Expr([ff, nxt_al, prev_al], "z y - abs 0.03137 > 1 0 ?")
    al = core.std.CopyFrameProps(core.std.PlaneStats(an, prop="AN"), core.std.PlaneStats(ad, prop="AD"), ["ADAverage"])
    al = core.std.CopyFrameProps(al, core.std.PlaneStats(am, prop="AM"), ["AMAverage"])
    m = core.std.CopyFrameProps(m, al, ["ANAverage", "ADAverage", "AMAverage"])

    bw, bh = max(1, ff.width // 16), max(1, ff.height // 8)
    blocks = core.resize.Bilinear(core.akarin.Expr([ff, nxt_al], "x y -"), bw, bh)
    tol = core.akarin.Expr(
        [ff, nxt_al],
        "x[0,-1] x 2 * - x[0,1] + abs y[0,-1] y 2 * - y[0,1] + abs max 0.5 * T! "
        "x y - D! D@ abs T@ - 0 max D@ 0 > 1 -1 ? *",
    )
    blocks_t = core.resize.Bilinear(tol, bw, bh)
    fl = src if flags is None else flags
    m = core.std.CopyFrameProps(m, core.std.Interleave([fl, fl]), ["_FieldBased", "TopFieldFirst"])

    # Resolution-invariant active-pixel fraction (exact 2000 / 159616 on 720x480)
    min_active_frac = 2000.0 / (688.0 * 232.0)
    adj, sp, comb, bmax, ghost = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n), np.full(n, np.nan)
    alpha = np.full(n, np.nan)
    offset, local, order, strong = np.zeros(n), np.zeros(n), np.full(n, -1.0), np.zeros(n)
    bright = core.resize.Bilinear(ff, bw, bh)

    sh_buf = [np.empty((SHADING_WINDOW, bh), dtype=np.float64), np.empty((SHADING_WINDOW, bh), dtype=np.float64)]
    sh_rat = [np.empty((SHADING_WINDOW, bh), dtype=np.float64), np.empty((SHADING_WINDOW, bh), dtype=np.float64)]
    sh_cnt = [0, 0]
    step = max(1, n // 10)

    for i, (fr, bl, bt, br) in enumerate(zip(m.frames(), blocks.frames(), blocks_t.frames(), bright.frames())):
        if i and i % step == 0:
            print(f"auto_ivtc:   measuring ... {100 * i // n}%", file=sys.stderr, flush=True)
        b_arr = np.asarray(bl[0]) * 255.0
        offset[i] = float(np.median(b_arr))
        lb = np.asarray(bt[0]) * 255.0
        bri = np.maximum(np.asarray(br[0]) * 255.0 - 16.0, 8.0)
        local[i] = float(np.percentile(np.abs(lb), 97))

        par = i % 2
        other = 1 - par
        cnt_p, cnt_o = sh_cnt[par], sh_cnt[other]
        if cnt_p >= 20:
            mp = min(cnt_p, SHADING_WINDOW)
            med_b_p = np.median(sh_buf[par][:mp], axis=0)
            med_r_p = np.median(sh_rat[par][:mp], axis=0)
            if cnt_o >= 20:
                # Antisymmetric transfer shading: Top-Bottom == -(Bottom-Top), rejecting unidirectional fades
                mo_len = min(cnt_o, SHADING_WINDOW)
                med_b_p = 0.5 * (med_b_p - np.median(sh_buf[other][:mo_len], axis=0))
                med_r_p = 0.5 * (med_r_p - np.median(sh_rat[other][:mo_len], axis=0))
            for expect in (med_b_p[:, None], med_r_p[:, None] * bri):
                expect = np.clip(expect, -FIELD_SHADING_MAX, FIELD_SHADING_MAX)
                local[i] = min(local[i], float(np.percentile(np.abs(lb - expect), 97)))

        pos = cnt_p % SHADING_WINDOW
        sh_buf[par][pos] = np.median(lb, axis=1)
        sh_rat[par][pos] = np.median(lb / bri, axis=1)
        sh_cnt[par] = cnt_p + 1

        fb = fr.props.get("_FieldBased", None)
        if fb not in (0, 1, 2):
            tf = fr.props.get("TopFieldFirst", None)
            fb = (2 if tf == 1 else 1) if tf in (0, 1) else -1
        order[i] = fb
        adj[i] = fr.props["ADiff"] * 255.0
        sp[i] = fr.props["SDiff"] * 255.0
        comb[i] = fr.props["CAverage"] * 255.0
        bmax[i] = float(fr.props["BMax"]) * 255.0
        strong[i] = float(fr.props["KMax"]) * 64.0

        if fr.props["GMAverage"] >= min_active_frac:
            if use_iv4:
                gw = fr.props["GWAverage"]
                gd = fr.props["GDAverage"]
                if gw > 0 and gd >= 0.25 * gw:
                    ghost[i] = fr.props["GNAverage"] / gd
            elif fr.props["GDAverage"] > 0:
                ghost[i] = fr.props["GNAverage"] / fr.props["GDAverage"]

        if fr.props["AMAverage"] >= min_active_frac and fr.props["ADAverage"] > 0:
            alpha[i] = fr.props["ANAverage"] / fr.props["ADAverage"]

    if n >= 1:
        adj[-1] = 0.0; comb[-1] = 0.0; ghost[0] = np.nan; alpha[0] = np.nan; alpha[-1] = np.nan
        offset[-1] = 0.0; local[-1] = 0.0
    if n >= 2:
        sp[-2:] = 0.0; bmax[-2:] = 0.0; strong[-2:] = 0.0; ghost[-2:] = np.nan
    return dict(adj=adj, sp=sp, comb=comb, bmax=bmax, ghost=ghost, alpha=alpha,
                offset=offset, local=local, order=order, strong=strong)


def _field_clips(src: vs.VideoNode, tff: bool) -> vs.VideoNode:
    """Luma fields in time order as GRAYS [0..1], cropped to an exact multiple of 16x8 blocks."""
    y = _to8_gray(src)
    f = core.std.SeparateFields(core.std.SetFieldBased(y, 2 if tff else 1), tff)
    cl, cr, ct, cb = _crop_margins(f.width, f.height)
    fc = core.std.Crop(f, cl, cr, ct, cb)
    bw, bh = max(1, fc.width // 16), max(1, fc.height // 8)
    rem_x = fc.width - bw * 16
    rem_y = fc.height - bh * 8
    if rem_x > 0 or rem_y > 0:
        fc = core.std.Crop(fc, left=rem_x // 2, right=rem_x - rem_x // 2,
                           top=rem_y // 2, bottom=rem_y - rem_y // 2)
    return core.akarin.Expr(fc, "x 255 /", format=vs.GRAYS)


def _tol_clip(ff: vs.VideoNode, tff: bool, extra: float = 0.0) -> vs.VideoNode:
    u = core.resize.Bilinear(ff, src_top=-0.5 + extra)
    d = core.resize.Bilinear(ff, src_top=0.5 + extra)
    if not tff:
        u, d = d, u
    nx = core.std.Interleave([_sh(u, 1)[0::2], _sh(d, 1)[1::2]])
    return core.akarin.Expr(
        [ff, nx],
        "x[0,-1] x 2 * - x[0,1] + abs y[0,-1] y 2 * - y[0,1] + abs max 0.5 * T! "
        "x y - D! D@ abs T@ - 0 max D@ 0 > 1 -1 ? *",
    )


def _block_dev(tolframe: np.ndarray) -> np.ndarray:
    d = np.array(tolframe, dtype=np.float32) * 255.0
    d[:2] = 0.0; d[-2:] = 0.0
    bh, bw = d.shape[0] // 8, d.shape[1] // 16
    d = d[:bh * 8, :bw * 16].reshape(bh, 8, bw, 16).transpose(0, 2, 1, 3).reshape(bh, bw, 128)
    return np.nan_to_num(np.abs(d - np.partition(d, (63, 64), axis=-1)[..., 63:65].mean(-1, keepdims=True)).mean(-1))


def measure_small_combing(src: vs.VideoNode, tff: bool, pairs, move: float = 3.0, busy: float = 20.0) -> np.ndarray:
    """Small-area combing score for field pairs (i, i+1).
    Bug #4 fix: motion mask checks BOTH field i (back[i], back[i+2]) AND field i+1 (back[i+1], back[i+3]) so
    single-field/60i transients on odd-offset field i+1 are never masked out."""
    ff = _field_clips(src, tff)
    n = ff.num_frames
    tol = _tol_clip(ff, tff)
    bw, bh = max(1, ff.width // 16), max(1, ff.height // 8)
    tex = core.resize.Bilinear(core.akarin.Expr(ff, "x[1,0] x[-1,0] - abs x[0,1] x[0,-1] - abs max 0.5 *"), bw, bh)
    back = core.resize.Bilinear(core.akarin.Expr([ff, _sh(ff, -2)], "x y - abs"), bw, bh)
    shifted = [_tol_clip(ff, tff, e) for e in (-0.5, 0.5)]
    out = np.full(n, np.nan)
    backs: dict[int, np.ndarray] = {}
    devs: dict[int, np.ndarray] = {}
    tols: dict[int, np.ndarray] = {}
    ffs: dict[int, np.ndarray] = {}

    def get_back(j: int) -> np.ndarray:
        if j not in backs:
            backs[j] = np.nan_to_num(np.asarray(back.get_frame(j)[0], dtype=np.float32)) * 255.0
        return backs[j]

    def get_tol(j: int) -> np.ndarray:
        if j not in tols:
            tols[j] = np.asarray(tol.get_frame(j)[0], dtype=np.float32)
        return tols[j]

    def get_ff(j: int) -> np.ndarray:
        if j not in ffs:
            ffs[j] = np.asarray(ff.get_frame(j)[0], dtype=np.float32)
        return ffs[j]

    def dev(j: int) -> np.ndarray:
        if j not in devs:
            devs[j] = _block_dev(get_tol(j))
        return devs[j]

    for i in sorted(set(int(p) for p in pairs if 0 <= p < n - 1)):
        mo0 = np.maximum(get_back(i) if i >= 2 else 0.0, get_back(i + 2) if i + 2 < n else 0.0)
        mo1 = np.maximum(get_back(i + 1) if i + 1 >= 2 else 0.0, get_back(i + 3) if i + 3 < n else 0.0)
        mo = np.maximum(mo0, mo1)
        ok = mo >= move
        if not np.any(ok):
            out[i] = 0.0
            continue
        tx = np.nan_to_num(np.asarray(tex.get_frame(i)[0], dtype=np.float32)) * 255.0
        s = dev(i)
        score = lambda dv, okm: max(0.0, float(((dv - np.median(dv)) / (1.0 + tx / busy))[okm].max())) if np.any(okm) else 0.0
        sc = score(s, ok)
        if sc >= 3.0:
            nb = [dev(j) for j in (i - 2, i - 1, i + 1, i + 2) if 0 <= j < n - 1]
            if nb:
                ok = ok & (s >= np.min(np.stack(nb), 0) - 1.0)
            for c in shifted:
                s = np.minimum(s, _block_dev(np.asarray(c.get_frame(i)[0])))
            sc_base = score(s, ok)
            if np.any(ok) and sc_base >= 3.0:
                ti = get_tol(i)
                fi0, fi1 = get_ff(i), get_ff(i + 1)
                def _st(j: int) -> np.ndarray:
                    if not (0 <= j < n - 1):
                        return np.zeros_like(ti)
                    tb = get_tol(j)
                    tchg = np.maximum(np.abs(fi0 - get_ff(j)), np.abs(fi1 - get_ff(j + 1)))
                    return np.where((ti * tb) > 0, np.maximum(0.0, np.abs(tb) - tchg), 0.0)
                st = np.minimum(_st(i - 2), _st(i + 2))
                res = np.sign(ti) * np.maximum(0.0, np.abs(ti) - st)
                sc = min(sc_base, score(np.minimum(s, _block_dev(res)), ok))
            else:
                sc = sc_base
        out[i] = sc
        for cache_d in (backs, devs, tols, ffs):
            for j in [j for j in cache_d if j < i - 3]:
                del cache_d[j]
    return out


def measure_comb_blocks_pair(src: vs.VideoNode, tff: bool, pairs) -> tuple[np.ndarray, np.ndarray]:
    """TFM/VFM-style combed-pixel count in any 17x17 block (and bottom 24 lines) in normalized 8-bit units."""
    y8 = _to8_gray(src)
    n = 2 * y8.num_frames
    out = np.full(n, np.nan)
    bot = np.full(n, np.nan)
    idx = sorted(set(int(p) for p in pairs if 0 <= p < n - 1))
    if not idx:
        return out, bot
    y = core.std.DoubleWeave(core.std.SeparateFields(core.std.SetFieldBased(y8, 2 if tff else 1), tff), tff)
    mx = min(8, max(2, (y.width // 32) * 2))
    my = min(8, max(2, (y.height // 32) * 2))
    y = core.std.Crop(y, mx, mx, my, my)
    t = 9
    px = core.akarin.Expr(
        y,
        f"x x[0,-1] - D1! x x[0,1] - D2! D1@ {t} > D2@ {t} > and D1@ -{t} < D2@ -{t} < and or "
        f"x[0,-2] x 4 * + x[0,2] + x[0,-1] x[0,1] + 3 * - abs {6 * t} > and 1 0 ?",
        format=vs.GRAYS,
    )
    run = core.akarin.Expr(px, "x[0,-1] x x[0,1] min min")
    bb = core.std.BoxBlur(run, hradius=8, hpasses=1, vradius=8, vpasses=1)
    cnt = core.std.PlaneStats(bb)
    cnt_bot = core.std.PlaneStats(core.std.Crop(bb, top=max(0, bb.height - min(24, bb.height))), prop="Bot")
    both = core.std.CopyFrameProps(cnt, cnt_bot, ["BotMax"])
    blank = core.std.BlankClip(both, length=len(idx))
    sel = core.std.FrameEval(blank, lambda k: both[idx[k]], clip_src=both)
    for k, fr in enumerate(sel.frames()):
        out[idx[k]] = round(fr.props["PlaneStatsMax"] * 289.0, 1)
        bot[idx[k]] = round(fr.props["BotMax"] * 289.0, 1)
    return out, bot


def measure_comb_blocks(src: vs.VideoNode, tff: bool, pairs) -> np.ndarray:
    return measure_comb_blocks_pair(src, tff, pairs)[0]


def measure_blurred_ghost(src: vs.VideoNode, tff: bool, fields) -> np.ndarray:
    """Dot-crawl check: ghost estimator evaluated on 3x5 box-blurred fields (picture itself is never blurred)."""
    y8 = _to8_gray(src)
    n = 2 * y8.num_frames
    out = np.full(n, np.nan)
    idx = sorted(set(int(i) for i in fields if 1 <= i < n - 2))
    if not idx:
        return out
    f = core.std.SeparateFields(core.std.SetFieldBased(y8, 2 if tff else 1), tff)
    cl, cr, ct, cb = _crop_margins(f.width, f.height)
    ff = core.akarin.Expr(core.std.Crop(f, cl, cr, ct, cb), "x 255 /", format=vs.GRAYS)
    fb = core.std.BoxBlur(ff, hradius=2, hpasses=1, vradius=1, vpasses=1)
    up = core.resize.Bilinear(fb, src_top=-0.5)
    dn = core.resize.Bilinear(fb, src_top=0.5)
    if not tff:
        up, dn = dn, up
    prev_al = core.std.Interleave([_sh(up, -1)[0::2], _sh(dn, -1)[1::2]])
    nxt_al = core.std.Interleave([_sh(up, 1)[0::2], _sh(dn, 1)[1::2]])
    r2 = _sh(fb, 2)
    min_active_frac = 2000.0 / (688.0 * 232.0)

    use_iv4 = (GHOST_ESTIMATOR == "iv4")
    if use_iv4:
        num = core.akarin.Expr([fb, r2, prev_al, nxt_al], "z a - W! W@ abs 0.03137 > x y - W@ * 0 ?")
        den = core.akarin.Expr([fb, r2, prev_al, nxt_al], "z a - W! W@ abs 0.03137 > z y - W@ * 0 ?")
        gww = core.akarin.Expr([prev_al, nxt_al], "x y - W! W@ abs 0.03137 > W@ W@ * 0 ?")
        msk = core.akarin.Expr([prev_al, nxt_al], "x y - abs 0.03137 > 1 0 ?")
        g = core.std.CopyFrameProps(core.std.PlaneStats(num, prop="GN"), core.std.PlaneStats(den, prop="GD"), ["GDAverage"])
        g = core.std.CopyFrameProps(g, core.std.PlaneStats(gww, prop="GW"), ["GWAverage"])
        g = core.std.CopyFrameProps(g, core.std.PlaneStats(msk, prop="GM"), ["GMAverage"])
    else:
        num = core.akarin.Expr([fb, r2, prev_al], "z y - D! D@ abs 0.03137 > x y - D@ * 0 ?")
        den = core.akarin.Expr([fb, r2, prev_al], "z y - D! D@ abs 0.03137 > D@ D@ * 0 ?")
        msk = core.akarin.Expr([fb, r2, prev_al], "z y - abs 0.03137 > 1 0 ?")
        g = core.std.CopyFrameProps(core.std.PlaneStats(num, prop="GN"), core.std.PlaneStats(den, prop="GD"), ["GDAverage"])
        g = core.std.CopyFrameProps(g, core.std.PlaneStats(msk, prop="GM"), ["GMAverage"])

    blank = core.std.BlankClip(g, length=len(idx))
    sel = core.std.FrameEval(blank, lambda k: g[idx[k]], clip_src=g)
    for k, fr in enumerate(sel.frames()):
        if fr.props["GMAverage"] >= min_active_frac:
            if use_iv4:
                gw = fr.props["GWAverage"]
                gd = fr.props["GDAverage"]
                if gw > 0 and gd >= 0.25 * gw:
                    out[idx[k]] = fr.props["GNAverage"] / gd
            elif fr.props["GDAverage"] > 0:
                out[idx[k]] = fr.props["GNAverage"] / fr.props["GDAverage"]
    return out


def soft_pulldown_coverage_pct(sp: np.ndarray) -> float:
    n = len(sp)
    if n == 0:
        return 0.0
    cov = np.zeros(n, bool)
    idx = np.flatnonzero(sp == 1)
    if len(idx):
        cov[idx] = True
        cov[np.minimum(idx + 1, n - 1)] = True
    return float(100.0 * cov.mean())


def soft_pulldown_pairs(coded: vs.VideoNode, n_out: int, first: int, n_full: int,
                        order_arr: np.ndarray | None = None, tff_clip: bool | None = None) -> np.ndarray:
    """Bug #5 fix: async .frames() read of RepeatField & TopFieldFirst directly from BestSource rff=0 clip, with
    local parity verification so a mid-disc VOB cell discontinuity can never shift softpair by 1 field."""
    nc = coded.num_frames
    meta = core.std.CopyFrameProps(
        core.std.BlankClip(width=8, height=8, format=vs.GRAY8, length=nc),
        coded,
        ["TopFieldFirst", "RepeatField"],
    )
    tff = np.full(nc, -1, dtype=np.int32)
    rff = np.full(nc, -1, dtype=np.int32)
    for c, fr in enumerate(meta.frames()):
        tf = fr.props.get("TopFieldFirst", None)
        if tf in (0, 1):
            tff[c] = int(tf)
        rf = fr.props.get("RepeatField", None)
        if rf in (0, 1):
            rff[c] = int(rf)

    if np.any(rff >= 0):
        rep = np.where(rff == 1, 1, 0)
    else:
        rep = np.zeros(nc, dtype=np.int32)
        rep[:-1] = ((tff[:-1] != tff[1:]) & (tff[:-1] >= 0) & (tff[1:] >= 0)).astype(np.int32)

    owner = np.repeat(np.arange(nc, dtype=np.int32), 2 + rep)
    out = np.zeros(2 * n_out, dtype=np.float64)
    lo = 2 * first
    if abs(len(owner) - 2 * n_full) > 2:
        return out
    if len(owner) < lo + 2 * n_out:
        owner = np.concatenate([owner, -1 - np.arange(lo + 2 * n_out - len(owner), dtype=np.int32)])

    alt = np.zeros(nc, dtype=bool)
    for c in range(nc):
        w = rep[max(0, c - 4):min(nc, c + 5)]
        alt[c] = len(w) >= 9 and bool(np.all(w[1:] != w[:-1]))

    own = owner[lo:lo + 2 * n_out]
    same = np.zeros(2 * n_out, dtype=bool)
    same[:-1] = (own[:-1] == own[1:]) & (own[:-1] >= 0)
    cand = same & (own >= 0) & alt[np.maximum(own, 0)]

    # Cell-join parity guard: verify coded frame's TopFieldFirst matches the field index parity in the rff=1 stream!
    if tff_clip is not None and np.any(cand):
        idx_f = np.flatnonzero(cand)
        c_ids = own[idx_f]
        valid_tf = tff[c_ids] >= 0
        # Field idx_f in SeparateFields(..., tff=tff_clip) is a Top field iff (idx_f % 2 == 0) == tff_clip
        field_is_top = ((idx_f % 2 == 0) == bool(tff_clip))
        coded_is_top = (tff[c_ids] == 1)
        desynced = valid_tf & (field_is_top != coded_is_top)
        if np.any(desynced):
            cand[idx_f[desynced]] = False

    return cand.astype(np.float64)


def measure_chroma(src: vs.VideoNode, tff: bool) -> tuple[np.ndarray, np.ndarray]:
    src8 = _to8_metric(src)
    f = core.std.SeparateFields(core.std.SetFieldBased(src8, 2 if tff else 1), tff)
    n = f.num_frames
    if src8.format.num_planes < 3:
        z = np.zeros(n, dtype=np.float32)
        return z, z.copy()
    sw, sh = src8.format.subsampling_w, src8.format.subsampling_h
    blk_w = max(2, 16 >> sw)
    blk_h = max(2, 8 >> sh)
    pb_p, cmb_p = [], []
    for pl in (1, 2):
        c_raw = core.std.ShufflePlanes(f, pl, vs.GRAY)
        mx = min(4, max(1, c_raw.width // 32))
        my = min(2, max(1, c_raw.height // 32))
        c = core.akarin.Expr(core.std.Crop(c_raw, mx, mx, my, my), "x 255 /", format=vs.GRAYS)
        up = core.resize.Bilinear(c, src_top=-0.5)
        dn = core.resize.Bilinear(c, src_top=0.5)
        if not tff:
            up, dn = dn, up
        nx_al = core.std.Interleave([_sh(up, 1)[0::2], _sh(dn, 1)[1::2]])
        pb_px = core.akarin.Expr(
            [c, nx_al],
            "x[0,-1] x 2 * - x[0,1] + abs y[0,-1] y 2 * - y[0,1] + abs max 0.5 * T! x y - abs T@ - 0 max",
        )
        c_nx = _sh(c, 1)
        if tff:
            T = core.std.Interleave([c[0::2], c_nx[1::2]])
            B = core.std.Interleave([c_nx[0::2], c[1::2]])
        else:
            T = core.std.Interleave([c_nx[0::2], c[1::2]])
            B = core.std.Interleave([c[0::2], c_nx[1::2]])
        cmb_px = core.akarin.Expr([T, B], "x 2 * y[0,-1] - y - abs y 2 * x - x[0,1] - abs + 0.5 *")
        bw = max(1, c.width // blk_w)
        bh = max(1, c.height // blk_h)
        pb_p.append(core.resize.Bilinear(pb_px, bw, bh))
        cmb_p.append(core.resize.Bilinear(cmb_px, bw, bh))
    pb_max = core.akarin.Expr(pb_p, "x y max")
    cmb_max = core.akarin.Expr(cmb_p, "x y max")
    packed = core.std.ShufflePlanes([pb_max, cmb_max, cmb_max], [0, 0, 0], vs.RGB)
    cpb = np.empty(n, dtype=np.float32)
    ccmb = np.empty(n, dtype=np.float32)
    for i, fr in enumerate(packed.frames()):
        cpb[i] = float(np.asarray(fr[0]).max()) * 255.0
        ccmb[i] = float(np.asarray(fr[1]).max()) * 255.0
    if n >= 1:
        cpb[-1] = 0.0
        ccmb[-1] = 0.0
    return cpb, ccmb


def chroma_ok(m: dict, i: int) -> bool:
    if not CHROMA_CHECK:
        return True
    cpb, ccmb = m.get("cpb"), m.get("ccmb")
    if cpb is None or ccmb is None:
        return True
    n = len(cpb)
    if i < 1 or i + 1 >= n:
        return True
    if float(cpb[i]) < CHROMA_MAX:
        return True
    ch = float(ccmb[i])
    co = float(min(ccmb[i - 1], ccmb[i + 1]))
    return (ch / (co + 1.0)) < CHROMA_COMB_RATIO


# ---------------------------------------------------------------- cache management
_ARRAYS = ("adj", "sp", "comb", "bmax", "ghost", "alpha", "offset", "local", "order", "shape", "strong",
           "tcomb", "tcomb_bot", "gblur", "softpair", "cpb", "ccmb")
_OPTIONAL = ("shape", "tcomb", "tcomb_bot", "gblur", "softpair", "cpb", "ccmb")
_WF_CACHE_KEYS = ("wf_mind", "wf_bscore", "wf_db_starts", "wf_singles", "wf_scan_ver", "wf_key_v2", "wf_cutmix")
_WF_SCAN_VER = 4
_SHAPE_VER = 3  # v3 = dual-parity motion mask + exact block-grid alignment in measure_small_combing()


def _cache_arrays_ok(m: dict, n: int) -> bool:
    for k, v in m.items():
        if v.ndim != 1 or len(v) != n or v.dtype.kind not in "fiu":
            return False
        if k in ("adj", "sp", "comb", "bmax", "offset", "local", "order", "strong", "cpb", "ccmb") and not np.isfinite(v).all():
            return False
        if k in ("alpha", "ghost", "tcomb", "tcomb_bot", "gblur") and np.isinf(v).any():
            return False
        if k in ("adj", "sp", "comb", "bmax", "strong", "local", "cpb", "ccmb") and (v < 0).any():
            return False
        if k in ("tcomb", "tcomb_bot") and (np.nan_to_num(v) < 0).any():
            return False
        if k == "shape":
            fin = v[np.isfinite(v)]
            min_ok = 0.0 if SHAPE_STRICT_NONNEG else -1.0
            if len(fin) and (fin < min_ok).any():
                return False
            if np.isneginf(v).any():
                return False
        if k == "order" and not np.isin(v, (-1, 0, 1, 2)).all():
            return False
        if k == "softpair" and not np.isin(v, (0, 1)).all():
            return False
    return True


def _fingerprint(p: Path) -> str:
    size = p.stat().st_size
    h = hashlib.sha1(f"v2:{size}:".encode())
    chunk = 1 << 17
    with open(p, "rb") as fh:
        if size <= (32 << 20):
            while True:
                b = fh.read(1 << 20)
                if not b:
                    break
                h.update(b)
        else:
            max_pos = size - chunk
            for pos in sorted({int(round(i * max_pos / 63.0)) for i in range(64)}):
                fh.seek(pos)
                h.update(fh.read(chunk))
    return h.hexdigest()[:16]


def _bs_index_path(p: Path) -> str:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "auto_ivtc_bsindex"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        root = Path(tempfile.gettempdir())
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in p.name)
    return str(root / f"{safe}.{_fingerprint(p)}")


def _make_cache_key(src: vs.VideoNode, clip_sig: str, tff: bool) -> str:
    key = f"{CACHE_FORMAT}-{GHOST_ESTIMATOR}-{src.width}x{src.height}-{src.num_frames}-tff{int(tff)}-{clip_sig}"
    if (FIELD_SHADING_MAX, SHADING_WINDOW) != (3.0, 300):
        key += f"-sh{FIELD_SHADING_MAX}-{SHADING_WINDOW}"
    if tuple(STRONG_EDGE) != (20, 2):
        key += f"-edge{int(STRONG_EDGE[0])}-{int(STRONG_EDGE[1])}"
    return key


def _save_cache(cache: Path, key: str, m: dict, extra_npz: dict | None = None) -> None:
    if extra_npz is None and cache.exists():
        try:
            with np.load(cache, allow_pickle=False) as d:
                if "wf_key_v2" in d and str(d["wf_key_v2"]) == key:
                    extra_npz = {k: np.array(d[k]) for k in _WF_CACHE_KEYS if k in d}
        except Exception:
            pass
    tmp = cache.with_name(f"{cache.name}.{os.getpid()}.tmp.npz")
    clean = {k: m[k] for k in _ARRAYS if k in m}
    payload: dict[str, Any] = {"key": key, "key_v2": key, **clean}
    if "shape" in clean:
        payload["shape_ver"] = np.array([_SHAPE_VER], dtype=np.int32)
    if extra_npz:
        for k in _WF_CACHE_KEYS:
            if k in extra_npz:
                payload[k] = extra_npz[k]
    try:
        np.savez(tmp, **payload)
        os.replace(tmp, cache)
    except OSError as e:
        log(f"auto_ivtc: could not save cache {cache.name} ({e}); continuing without persisting cache")
        try:
            tmp.unlink()
        except OSError:
            pass


def _wf_to_npz(wf: dict, wf_key: str) -> dict:
    return dict(
        wf_mind=np.asarray(wf["mind"], dtype=np.float32),
        wf_bscore=np.asarray(wf["bscore"], dtype=np.float32),
        wf_db_starts=np.array(sorted(int(v) for v in wf["db_starts"]), dtype=np.int32),
        wf_singles=np.array(sorted(int(v) for v in wf["singles"]), dtype=np.int32),
        wf_cutmix=np.array(sorted(int(v) for v in wf.get("cutmix", ())), dtype=np.int32),
        wf_scan_ver=np.array([_WF_SCAN_VER], dtype=np.int32),
        wf_key_v2=np.array(str(wf_key)),
    )


def _load_wf_cache(cache: Path, key: str, n_vid: int) -> dict | None:
    if not cache.exists():
        return None
    try:
        with np.load(cache, allow_pickle=False) as d:
            if str(d.get("wf_key_v2", "")) != key:
                return None
            req = ("wf_mind", "wf_bscore", "wf_db_starts", "wf_singles", "wf_scan_ver", "wf_cutmix")
            if any(k not in d for k in req):
                return None
            ver = np.asarray(d["wf_scan_ver"])
            if ver.size != 1 or int(ver.flat[0]) != _WF_SCAN_VER:
                return None
            mind = np.array(d["wf_mind"], dtype=np.float32)
            bscore = np.array(d["wf_bscore"], dtype=np.float32)
            dbs = np.array(d["wf_db_starts"], dtype=np.int64)
            sgs = np.array(d["wf_singles"], dtype=np.int64)
            cms = np.array(d["wf_cutmix"], dtype=np.int64)
        if mind.ndim != 1 or bscore.ndim != 1 or len(mind) != n_vid or len(bscore) != n_vid:
            return None
        if not (np.isfinite(mind).all() and np.isfinite(bscore).all()):
            return None
        for arr in (dbs, sgs, cms):
            if arr.ndim != 1 or (len(arr) and ((arr < 0).any() or (arr >= n_vid).any())):
                return None
        return dict(mind=mind, bscore=bscore, db_starts=set(int(v) for v in dbs),
                    singles=set(int(v) for v in sgs), cutmix=set(int(v) for v in cms), n_vid=n_vid)
    except Exception:
        return None


# ---------------------------------------------------------------- cadence & slot planning
def _local_median(x: np.ndarray, r: int = 15) -> np.ndarray:
    from numpy.lib.stride_tricks import sliding_window_view
    x = np.asarray(x, float)
    n = len(x)
    out = np.empty(n)
    if n >= 2 * r:
        out[r:n - r + 1] = np.median(sliding_window_view(x, 2 * r), axis=1)
    for i in list(range(min(r, n))) + list(range(max(r, n - r + 1), n)):
        out[i] = np.median(x[max(0, i - r):i + r])
    return out


def _emission(m: dict) -> np.ndarray:
    adj, comb, bmax = m["adj"], m["comb"], m["bmax"]
    alpha = m.get("alpha", np.full(len(adj), np.nan))
    n = len(adj)
    adj_in = np.concatenate([[0.0], adj[:-1]])
    a = np.minimum(adj_in / (_local_median(adj) + 1.0), 3.0)
    c = np.minimum(comb / (_local_median(comb) + 0.5), 3.0)
    motion = np.clip((np.concatenate([[0.0], bmax[:-1]]) - 10.0) / 40.0, 0.0, 1.0)
    w = motion * np.isfinite(alpha)
    al = np.clip(np.nan_to_num(alpha, nan=0.5), 0.0, 1.0)
    E = np.zeros((n, 5))
    for p in range(5):
        r = (np.arange(n) - p) % 5
        E[:, p] = (
            np.where((r == 0) | (r == 2), -a, np.where(r == 4, 1.5 * a, 0.0))
            + np.where((r == 1) | (r == 4), -c, 0.0)
            + np.where(r == 3, COMB_CLEAN_WEIGHT * c, 0.0)
            + ALPHA_WEIGHT * w * np.where(r == 3, al, np.where(r == 4, 1.0 - al, 0.0))
        )
    return E


def reverse_measure(m: dict) -> dict:
    n = len(m["adj"])
    def pair(x, fill=0.0, sign=1.0):
        x = np.asarray(x, float); o = np.full(n, fill)
        if n >= 2:
            o[:n - 1] = sign * x[n - 2::-1]
        return o
    def two(x, fill=0.0):
        x = np.asarray(x, float); o = np.full(n, fill)
        if n >= 3:
            o[:n - 2] = x[n - 3::-1]
        return o
    al_rev = 1.0 - np.asarray(m["alpha"], float)[::-1]
    r = dict(adj=pair(m["adj"]), sp=two(m["sp"]), comb=pair(m["comb"]), bmax=two(m["bmax"]),
             ghost=al_rev.copy(), alpha=al_rev)
    if "offset" in m: r["offset"] = pair(m["offset"], sign=-1.0)
    if "local" in m: r["local"] = pair(m["local"])
    if "order" in m: r["order"] = np.asarray(m["order"])[::-1].copy()
    if "shape" in m: r["shape"] = pair(m["shape"], fill=np.nan)
    if "strong" in m: r["strong"] = two(m["strong"])
    if "softpair" in m: r["softpair"] = pair(m["softpair"], fill=0.0)
    if "tcomb" in m: r["tcomb"] = pair(m["tcomb"], fill=np.nan)
    if "cpb" in m: r["cpb"] = pair(m["cpb"], fill=0.0)
    if "ccmb" in m: r["ccmb"] = pair(m["ccmb"], fill=0.0)
    return r


_CADENCE_MEMO: dict[tuple, tuple] = {}


def estimate_cadence(m: dict, allow_lead: bool | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Thread-safe memoized cadence estimator (no global LEAD_DETECTION mutation)."""
    use_lead = LEAD_DETECTION if allow_lead is None else bool(allow_lead)
    keys = ("adj", "comb", "bmax", "alpha", "ghost")
    arrays = tuple(m.get(k) for k in keys)
    tuning = (PHASE_SWITCH_COST, COMB_CLEAN_WEIGHT, ALPHA_WEIGHT, use_lead, LEAD_BIAS, LEAD_SWITCH_COST,
              LEAD_NEEDS_GHOST, GHOST_FREE, F2_LEAD_GHOST, F2_LEAD_MIN)
    hit = _CADENCE_MEMO.get(tuning)
    if hit is not None and len(hit[0]) == len(arrays) and all(a is b for a, b in zip(hit[0], arrays)):
        phase, lead = hit[1]
        return phase.copy(), lead.copy()
    phase, lead = _estimate_cadence(m, use_lead=use_lead)
    if len(_CADENCE_MEMO) >= 6:
        _CADENCE_MEMO.clear()
    _CADENCE_MEMO[tuning] = (arrays, (phase.copy(), lead.copy()))
    return phase, lead


def _estimate_cadence(m: dict, use_lead: bool = True, _f2_done: bool = False) -> tuple[np.ndarray, np.ndarray]:
    n = len(m["adj"])
    if n == 0:
        return np.zeros(0, int), np.zeros(0, bool)
    E_lag = _emission(m)
    if not use_lead or n < 10:
        E = np.concatenate([E_lag, np.full((n, 5), 1e9)], 1)
    else:
        E_rev = _emission(reverse_measure(m))
        E_lead = np.empty((n, 5))
        for p in range(5):
            E_lead[:, p] = E_rev[::-1, (n - 2 - p) % 5]
        E = np.concatenate([E_lag, E_lead + LEAD_BIAS], 1)
        if m.get("_lead_ban") is not None:
            E[m["_lead_ban"], 5:] = 1e9
    S = E.shape[1]
    layout = np.arange(S) >= 5
    T = np.where(np.eye(S, dtype=bool), 0.0,
                 PHASE_SWITCH_COST + np.where(layout[:, None] != layout[None, :], LEAD_SWITCH_COST, 0.0))
    cost = E[0].copy()
    back = np.zeros((n, S), int)
    for i in range(1, n):
        tot = cost[:, None] + T
        back[i] = tot.argmin(0)
        cost = tot[back[i], np.arange(S)] + E[i]
    st = np.zeros(n, int)
    st[-1] = int(cost.argmin())
    for i in range(n - 1, 0, -1):
        st[i - 1] = back[i, st[i]]
    phase, lead = st % 5, st >= 5

    if LEAD_NEEDS_GHOST and use_lead and lead.any() and not _f2_done:
        slots, gs = _slots_and_ghost_samples(m, phase)
        g_f = np.array([slots[int(k)][0] for k in gs[:, 0]]) if len(gs) else np.zeros(0, int)
        g_v = gs[:, 1] if len(gs) else np.zeros(0)
        clip_g = float(np.median(g_v)) if len(g_v) >= 30 else -1.0
        r_f, r_v, clip_r = np.zeros(0, int), np.zeros(0), -1.0
        if F2_LEAD_GHOST:
            ph_r = ((n - 2 - phase) % 5)[::-1].copy()
            slots_r, gs_r = _slots_and_ghost_samples(reverse_measure(m), ph_r)
            if len(gs_r):
                r_f = np.array([n - 1 - slots_r[int(k)][0] for k in gs_r[:, 0]])
                r_v = gs_r[:, 1]
                clip_r = float(np.median(r_v)) if len(r_v) >= 30 else -1.0
        ban = np.zeros(n, bool)
        i = 0
        while i < n:
            if not lead[i]:
                i += 1
                continue
            j = i
            while j < n and lead[j]:
                j += 1
            sel = g_v[(g_f >= i) & (g_f < j)]
            g = float(np.median(sel)) if len(sel) >= GHOST_MIN_SAMPLES else clip_g
            if F2_LEAD_GHOST:
                sel_r = r_v[(r_f >= i) & (r_f < j)]
                g_r = float(np.median(sel_r)) if len(sel_r) >= GHOST_MIN_SAMPLES else clip_r
                if g_r >= F2_LEAD_MIN:
                    g = max(g, g_r)
            if not g >= GHOST_FREE:
                ban[i:j] = True
            i = j
        if ban.any():
            m2 = dict(m)
            m2["_lead_ban"] = ban
            return _estimate_cadence(m2, use_lead=use_lead, _f2_done=True)
    return phase, lead


def estimate_phase(m: dict) -> np.ndarray:
    return estimate_cadence(m)[0]


def soft_pair(m: dict, i: int) -> bool:
    sp = m.get("softpair")
    return bool(SOFT_PULLDOWN and sp is not None and 0 <= i < len(sp) and sp[i] == 1)


def same_moment(m: dict, i: int) -> bool:
    off, loc = m.get("offset"), m.get("local")
    if (off is not None and abs(off[i]) > FADE_MAX) or (loc is not None and loc[i] > LOCAL_MAX and not soft_pair(m, i)):
        return False
    al = m.get("alpha")
    if al is None or i < 1 or not np.isfinite(al[i]):
        return True
    change = m["bmax"][i - 1]
    return not ((al[i] >= BLEND_MAX[0] and change >= 30) or (al[i] >= BLEND_MAX[1] and change >= 16))


def still(m: dict, i: int) -> bool:
    if m["bmax"][i] > HOLD_MAX:
        return False
    st = m.get("strong")
    return st is None or st[i] < STILL_PIXELS


def small_ok(m: dict, i: int) -> bool:
    sh = m.get("shape")
    if SHAPE_MAX <= 0 or sh is None or np.isnan(sh[i]):
        return True
    min_ok = 0.0 if SHAPE_STRICT_NONNEG else -1.0
    return bool(np.isfinite(sh[i]) and min_ok <= sh[i] < SHAPE_MAX)


def _why_pair_failed(m: dict, s: int, ref: float) -> str:
    if m["comb"][s] > ref * PAIR_TOL[0] + PAIR_TOL[1]:
        return "the two fields do not fit (comb check)"
    off, loc = m.get("offset"), m.get("local")
    if off is not None and abs(off[s]) > FADE_MAX:
        return "brightness differs between the fields (fade)"
    if loc is not None and loc[s] > LOCAL_MAX and not soft_pair(m, s):
        return "light flickers between the fields"
    if not same_moment(m, s):
        return "the fields show different moments"
    if not small_ok(m, s):
        return "small-area combing"
    if not chroma_ok(m, s):
        return "colour-only combing between the fields"
    return ""


def _slots_and_ghost_samples(m: dict, phase: np.ndarray) -> tuple[list, np.ndarray]:
    bmax = m["bmax"]
    n = len(bmax)
    ghost = m.get("ghost", np.full(n, np.nan))
    al = m.get("alpha", np.full(n, np.nan))
    starts = [i for i in range(n) if (i - phase[i]) % 5 in (0, 2)]
    if not starts or starts[0] != 0:
        starts = [0] + starts
    slots = [(s, e) for s, e in zip(starts, starts[1:] + [n])]
    role = (np.arange(n) - phase) % 5
    gs = np.array([
        (k, ghost[s]) for k, (s, e) in enumerate(slots)
        if e - s >= 3 and role[s] == 2 and s >= 1 and bmax[s - 1] > 15 and np.isfinite(ghost[s])
        and not (np.isfinite(al[s]) and al[s] > GHOST_REPEAT_ALPHA)
    ])
    return slots, gs


def _dotcrawl_samples(m: dict, slots: list, gs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    gb = m.get("gblur")
    empty = (np.zeros((0, 2)), np.array([]))
    if not DOTCRAWL_CHECK or gb is None or len(gs) < 30 or not float(np.median(gs[:, 1])) < GHOST_FREE:
        return empty
    first = [slots[int(k)][0] for k in gs[:, 0]]
    b = np.array([gb[s] for s in first])
    ok = np.isfinite(b)
    if ok.sum() < 30:
        return empty
    share = float(np.mean((gs[ok, 1] >= GHOST_FREE) & (b[ok] < GHOST_FREE_BLUR)))
    if share < DOTCRAWL_SHARE:
        return empty
    gsb = np.column_stack([gs[ok, 0], b[ok]])
    return gsb, gsb[:, 0]


def _window_medians(keys: np.ndarray, vals: np.ndarray, n_slots: int, before: int, after: int) -> tuple[np.ndarray, np.ndarray]:
    ks = np.arange(n_slots)
    if len(keys) == 0:
        return np.full(n_slots, np.nan), np.zeros(n_slots, int)
    lo = np.searchsorted(keys, ks - before)
    hi = np.searchsorted(keys, ks + after, "right")
    cnt = hi - lo
    med = np.full(n_slots, np.nan)
    width = int(cnt.max()) if len(cnt) else 0
    if width == 0:
        return med, cnt
    step = 20000
    for b0 in range(0, n_slots, step):
        b1 = min(n_slots, b0 + step)
        idx = lo[b0:b1, None] + np.arange(width)[None, :]
        ok = idx < hi[b0:b1, None]
        win = np.where(ok, vals[np.minimum(idx, len(vals) - 1)], np.inf)
        win.sort(axis=1)
        c = cnt[b0:b1]
        has = c > 0
        r = np.arange(b1 - b0)
        a = win[r, np.maximum((c - 1) // 2, 0)]
        bb = win[r, np.maximum(c // 2, 0)]
        med[b0:b1] = np.where(has, np.where(c % 2 == 1, a, (a + bb) / 2.0), np.nan)
    return med, cnt


def _unique_orphan(m: dict, f: int, ref: float) -> bool:
    n = len(m["adj"])
    if not (1 <= f <= n - 3):
        return False
    bm, comb, al = m["bmax"], m["comb"], m.get("alpha")
    if not (np.isfinite(bm[f]) and np.isfinite(bm[f - 1]) and np.isfinite(comb[f])):
        return False
    if al is not None and np.isfinite(al[f]) and al[f] >= MIXED_ORPHAN_ALPHA[0]:
        return False
    return bool(bm[f] >= ORPHAN_UNIQUE[1] and bm[f] >= ORPHAN_UNIQUE[0] * bm[f - 1]
                and comb[f] > ref * PAIR_TOL[0] + PAIR_TOL[1])


def _mixed_orphan(m: dict, f: int) -> bool:
    n = len(m["adj"])
    if not (2 <= f <= n - 3):
        return False
    al, adj, sp, bmax = m["alpha"], m["adj"], m["sp"], m["bmax"]
    a0, a1, a2 = al[f - 1], al[f], al[f + 1]
    if not (np.isfinite(a0) and np.isfinite(a1) and np.isfinite(a2)):
        return False
    if not (a0 >= MIXED_ORPHAN_ALPHA[1] and a2 <= MIXED_ORPHAN_ALPHA[2]
            and MIXED_ORPHAN_ALPHA[0] <= a1 <= 1.0 - MIXED_ORPHAN_ALPHA[0] and bmax[f - 1] >= MIXED_ORPHAN_MOTION):
        return False
    d = float(sp[f - 1])
    return adj[f - 1] <= 1.3 * (1.0 - a1) * d + 5.0 and adj[f] <= 1.3 * a1 * d + 5.0


def _eff_ghost_alpha() -> float:
    if GHOST_FREE_ALPHA > 0:
        return GHOST_FREE_ALPHA
    return 0.03 if GHOST_ESTIMATOR == "ols_legacy" else 0.0


def _slot_combs_ghosted(m: dict, s: int) -> bool:
    if not GHOST_ALPHA_SLOT_TCOMB:
        return False
    tc, gh = m.get("tcomb"), m.get("ghost")
    if tc is None or gh is None or not (0 <= s < len(tc)) or not np.isfinite(tc[s]) or not np.isfinite(gh[s]):
        return False
    return bool(tc[s] >= GHOST_ALPHA_SLOT_TCOMB and gh[s] > GHOST_ALPHA_RAW_MAX)


def _plan_slots(m: dict, phase: np.ndarray, mirrored: bool = False) -> list[dict]:
    adj, comb, bmax = m["adj"], m["comb"], m["bmax"]
    n = len(adj)
    slots, gs = _slots_and_ghost_samples(m, phase)
    clean_pairs = np.array([(k, comb[e - 2]) for k, (s, e) in enumerate(slots) if e - s >= 3])
    role = (np.arange(n) - phase) % 5
    alpha_ = m.get("alpha", np.full(n, np.nan))
    offset_ = m.get("offset", np.zeros(n))
    tc = m.get("tcomb")
    cp_k = clean_pairs[:, 0] if len(clean_pairs) else np.array([])
    gs_k = gs[:, 0] if len(gs) else np.array([])
    gsb, gsb_k = _dotcrawl_samples(m, slots, gs)
    disc_clean = len(gs) >= 30 and float(np.median(gs[:, 1])) < GHOST_FREE

    ns = len(slots)
    ref_med, ref_cnt = _window_medians(cp_k, clean_pairs[:, 1] if len(clean_pairs) else np.array([]), ns, 8, 8)
    g_med, g_cnt = _window_medians(gs_k, gs[:, 1] if len(gs) else np.array([]), ns, GHOST_WINDOW, GHOST_WINDOW)
    clip_g = float(np.median(gs[:, 1])) if len(gs) >= 30 else None
    if len(gsb):
        gb_med, gb_cnt = _window_medians(gsb_k, gsb[:, 1], ns, GHOST_WINDOW, GHOST_WINDOW)
        clip_gb = float(np.median(gsb[:, 1])) if len(gsb) >= 30 else None

    eff_gfa = _eff_ghost_alpha()
    al_med, al_cnt = np.full(ns, np.nan), np.zeros(ns, int)
    if eff_gfa > 0 and disc_clean and not mirrored and len(gs):
        gs_a = np.array([alpha_[slots[int(kk)][0]] for kk in gs[:, 0]])
        ok_a = np.isfinite(gs_a)
        if ok_a.any():
            al_med, al_cnt = _window_medians(gs[ok_a, 0], gs_a[ok_a], ns, GHOST_WINDOW, GHOST_WINDOW)

    out = []
    for k, (s, e) in enumerate(slots):
        size = e - s
        ref = float(ref_med[k]) if ref_cnt[k] else 3.0
        d: dict[str, Any] = dict(slot=k, first=s, size=size, ref=ref, phase=int(phase[s]),
                                 change=float(bmax[s - 1]) if s else 0.0)
        if g_cnt[k] >= GHOST_MIN_SAMPLES:
            gl_n, gl_med = int(g_cnt[k]), float(g_med[k])
        elif clip_g is not None:
            gl_n, gl_med = len(gs), clip_g
        else:
            gl_n, gl_med = 0, float("nan")
        ghost_free = gl_n >= GHOST_MIN_SAMPLES and gl_med < GHOST_FREE
        d["scene_ghost"] = gl_med if gl_n else -1.0

        if not ghost_free and len(gsb):
            if gb_cnt[k] >= GHOST_MIN_SAMPLES:
                gb_n, gbm = int(gb_cnt[k]), float(gb_med[k])
            elif clip_gb is not None:
                gb_n, gbm = len(gsb), clip_gb
            else:
                gb_n, gbm = 0, float("nan")
            if gb_n >= GHOST_MIN_SAMPLES and gbm < GHOST_FREE_BLUR:
                ghost_free = True
                d["scene_ghost_raw"] = d["scene_ghost"]
                d["scene_ghost"] = gbm

        fc_ok = (disc_clean and s >= 1 and role[s] in (0, 2) and np.isfinite(alpha_[s])
                 and alpha_[s] <= FIRST_CLEAN_ALPHA and bmax[s - 1] >= FIRST_CLEAN_MOTION)
        if (not ghost_free and eff_gfa > 0 and al_cnt[k] >= GHOST_MIN_SAMPLES and al_med[k] < eff_gfa
                and gl_med < GHOST_ALPHA_RAW_MAX and not _slot_combs_ghosted(m, s)):
            ghost_free = True
            d["scene_ghost_raw"] = d["scene_ghost"]
            d["scene_ghost"] = float(al_med[k])
            d["alpha_clean"] = True
        if not ghost_free and fc_ok:
            ghost_free = True
            d["first_clean"] = True

        clean = [i for i in range(s, e) if role[i] in (1, 3, 4)]
        pairs = [i for i in clean if i - 1 in clean]
        edge = k == 0 or k == len(slots) - 1
        if pairs:
            a = pairs[-1] - 1
            if comb[a] > ref * TRIPLE_TOL[0] + TRIPLE_TOL[1]:
                fail = "weave failed comb check"
            elif not same_moment(m, a):
                fail = "fields from different moments (fade / video-rate motion)"
            elif not small_ok(m, a):
                fail = "small-area combing (part of the picture from another moment)"
            elif not chroma_ok(m, a):
                fail = "colour-only combing (fields differ in chroma)"
            else:
                fail = None

            if fail is None:
                if (LEFT_PAIR_SWITCH and size == 3 and a == s + 1 and s >= 1 and s + 2 < n - 1
                        and tc is not None and np.isfinite(tc[s]) and np.isfinite(tc[s + 1]) and np.isfinite(tc[s + 2])):
                    a_tc, b_tc, c_tc = float(tc[s]), float(tc[s + 1]), float(tc[s + 2])
                    ghost_ok = (np.isfinite(alpha_[s]) and alpha_[s] < 0.05) or bmax[s - 1] < 16
                    if (ghost_ok and b_tc >= 8 and a_tc <= 8 and 3 * a_tc <= b_tc
                            and c_tc >= min(200, max(50, 2 * b_tc))
                            and comb[s] <= comb[s + 1] + 0.5
                            and comb[s] <= ref * PAIR_TOL[0] + PAIR_TOL[1]
                            and same_moment(m, s) and small_ok(m, s) and chroma_ok(m, s)):
                        d.update(kind="weave", field=s, comb=float(comb[s]),
                                 reason="3rd field differs locally: 1st+2nd field woven")
                    else:
                        d.update(kind="weave", field=a, comb=float(comb[a]))
                else:
                    d.update(kind="weave", field=a, comb=float(comb[a]))
            elif (size == 3 and a == s + 1 and ghost_free
                  and ((fail == "weave failed comb check" and adj[s] < 0.5 * adj[s + 1])
                       or (fail.startswith("fields from different moments") and abs(offset_[s + 1]) <= FADE_MAX))
                  and (PAIR_12_ANY_STRONG or m["strong"][s] >= STILL_PIXELS)
                  and np.isfinite(alpha_[s + 1]) and alpha_[s + 1] > GHOST_REPEAT_ALPHA
                  and comb[s] <= ref * PAIR_TOL[0] + PAIR_TOL[1] and same_moment(m, s) and small_ok(m, s) and chroma_ok(m, s)):
                d.update(
                    kind="weave", field=s, comb=float(comb[s]),
                    reason=("3rd field belongs to the next picture: 1st and 2nd field woven"
                            if m["strong"][s] >= STILL_PIXELS
                            else "3rd field: same drawing, changed light / small change: 1st and 2nd field woven"),
                )
            elif (LEFT_PAIR_FLASH and not mirrored and size == 3 and a == s + 1 and ghost_free and s >= 1
                  and fail.startswith("fields from different moments")
                  and np.isfinite(alpha_[s]) and alpha_[s] <= 0.15
                  and (bmax[s] < 16 or (np.isfinite(alpha_[s + 1]) and alpha_[s + 1] > GHOST_REPEAT_ALPHA))
                  and comb[s] <= ref * PAIR_TOL[0] + PAIR_TOL[1] and same_moment(m, s) and small_ok(m, s) and chroma_ok(m, s)):
                d.update(kind="weave", field=s, comb=float(comb[s]),
                         reason="3rd field brightened (flash/fade): 1st and 2nd field woven")
            else:
                d.update(kind="bob", field=pairs[-1], comb=float(comb[a]), reason=fail)
        elif (size >= 2 and s >= 1 and role[s] in (0, 2) and still(m, s - 1)
              and comb[s] <= ref * PAIR_TOL[0] + PAIR_TOL[1] and same_moment(m, s) and small_ok(m, s) and chroma_ok(m, s)):
            d.update(kind="weave", field=s, comb=float(comb[s]))
        elif (size >= 2 and ghost_free and role[s] in (0, 2) and comb[s] <= ref * PAIR_TOL[0] + PAIR_TOL[1]
              and same_moment(m, s) and small_ok(m, s) and chroma_ok(m, s)):
            d.update(kind="weave", field=s, comb=float(comb[s]), reason="scene without ghost")
        elif clean:
            why = _why_pair_failed(m, s, ref) if size >= 2 and ghost_free and role[s] in (0, 2) else ""
            d.update(
                kind="bob", field=clean[-1], comb=float(comb[s]) if size >= 2 else -1.0,
                reason=(("picture changed (ghost-free scene): " + why if why else "picture changed: 1st field ghosted")
                        if role[s] in (0, 2) else "only one clean field"),
            )
        elif edge:
            d.update(kind="drop", field=s, comb=-1.0, reason="incomplete film frame at clip edge, ghosted field only")
        elif ORPHAN_KEEP_UNIQUE and s >= 1 and _unique_orphan(m, e - 1, ref):
            d.update(kind="bob", field=e - 1, comb=-1.0,
                     reason="no clean field (cadence break): a lone field with a drawing of its own, kept")
        elif s >= 1 and adj[e - 1] < 0.5 * adj[s - 1]:
            d.update(kind="drop", field=s, comb=-1.0,
                     reason="orphan field at cadence break (ghost test failed), picture continues")
        elif MIXED_ORPHAN_DROP and _mixed_orphan(m, e - 1):
            d.update(kind="drop", field=e - 1, comb=-1.0, reason="orphan mixed field: both pictures already shown")
        else:
            d.update(kind="bob", field=e - 1, comb=-1.0, reason="no clean field (cadence break)")
        out.append(d)
    return out


def _progressive_sections_with_parity(m: dict) -> list[tuple[int, int, int]]:
    if not PROGRESSIVE_SECTIONS:
        return []
    al, bm = m["alpha"], m["bmax"]
    n, w = len(al), PROGRESSIVE_WINDOW
    if n < w:
        return []
    i = np.arange(n)
    box = lambda x: np.convolve(x.astype(float), np.ones(w), "same")
    parities = (0, 1) if PROG_BOTH_PARITIES else (0,)
    sec_by_par = {}
    for par in parities:
        sec = np.zeros(n, bool)
        for motion in (15.0, float(PROGRESSIVE_MOTION)):
            mv = np.isfinite(al) & (np.concatenate([[0.0], bm[:-1]]) >= motion)
            ok = mv & np.where(i % 2 == par, al < 0.15, al > 0.85)
            bad = mv & np.where(i % 2 == par, al > 0.5, al < 0.5)
            nm, no, nb = box(mv), box(ok), box(bad)
            sec |= (nm >= 0.6 * w) & (no >= 0.9 * nm) & (nb <= 0.05 * nm)
        sec_by_par[par] = sec
    runs = []
    if len(parities) == 1:
        sec = sec_by_par[0]
        k = 0
        while k < n:
            if sec[k]:
                s0 = k
                while k < n and sec[k]:
                    k += 1
                if k - s0 >= w:
                    runs.append((s0, k, 0))
            else:
                k += 1
        return runs
    lab = np.where(sec_by_par[0], 0, np.where(sec_by_par[1], 1, -1))
    k = 0
    while k < n:
        p = int(lab[k])
        if p >= 0:
            s0 = k
            while k < n and int(lab[k]) == p:
                k += 1
            if k - s0 >= w:
                runs.append((s0, k, p))
        else:
            k += 1
    return runs


def progressive_sections(m: dict) -> list[tuple[int, int]]:
    return [(s0, e0) for s0, e0, _ in _progressive_sections_with_parity(m)]


def detect_whole_frame(m: dict) -> dict[str, Any]:
    comb, al, bm = m["comb"], m["alpha"], m["bmax"]
    nv = len(comb) // 2
    if nv < 50:
        return dict(is_whole_frame=False, n_moving=0, cross_better=1.0, alpha_ev=0.0, alpha_od=0.0,
                    med_comb_ratio=1.0, med_rsp=1.0, n_rsp_win=0)
    c_in = comb[0:2 * nv:2]
    c_out = comb[1:2 * nv:2]
    c_prev = np.concatenate([[c_out[0]], c_out[:-1]])
    bm_out = bm[1:2 * nv:2]
    mv = bm_out >= 15.0
    n_mv = int(mv.sum())
    if n_mv < 200:
        return dict(is_whole_frame=False, n_moving=n_mv, cross_better=1.0, alpha_ev=0.0, alpha_od=0.0,
                    med_comb_ratio=1.0, med_rsp=1.0, n_rsp_win=0)
    best_cross = np.minimum(c_prev, c_out)
    cross_better = float(np.mean(c_in[mv] > 1.3 * best_cross[mv] + 1.0))
    med_ratio = float(np.median(c_in[mv] / np.maximum(c_out[mv], 0.1)))
    al_ev = al[0:2 * nv:2]
    al_od = al[1:2 * nv:2]
    mv_ev = (np.concatenate([[0.0], bm[:-1]])[0:2 * nv:2] >= 15.0) & np.isfinite(al_ev)
    mv_od = (np.concatenate([[0.0], bm[:-1]])[1:2 * nv:2] >= 15.0) & np.isfinite(al_od)
    ev_clean = float(np.mean(al_ev[mv_ev] < 0.20)) if mv_ev.sum() >= 50 else 0.0
    od_clean = float(np.mean(al_od[mv_od] > 0.80)) if mv_od.sum() >= 50 else 0.0
    sp_ev = m["sp"][0:2 * nv:2]
    bm_ev = bm[0:2 * nv:2]
    rsp = [float(sp_ev[w:w + 5].min()) / max(float(np.median(sp_ev[w:w + 5])), 1e-6)
           for w in range(0, nv - 4, 5) if float(bm_ev[w:w + 5].max()) >= 15.0]
    n_rsp_win = len(rsp)
    med_rsp = float(np.median(rsp)) if n_rsp_win else 1.0
    is_wf = (cross_better < 0.02 and ev_clean >= 0.90 and od_clean >= 0.90
             and med_ratio < 0.70 and n_rsp_win >= 30 and med_rsp < 0.80)
    return dict(is_whole_frame=is_wf, n_moving=n_mv, cross_better=cross_better,
                alpha_ev=ev_clean, alpha_od=od_clean, med_comb_ratio=med_ratio,
                med_rsp=med_rsp, n_rsp_win=n_rsp_win)


def detect_pure_video_30(m: dict) -> dict[str, Any]:
    """Wild-input detector: identifies clips that are genuinely native 29.97p progressive OR pure 59.94i interlaced
    video throughout (e.g., DVD interviews, live-action extras, 100% 30p CG promos) with NO 3:2 film cadence."""
    comb, al, bm, sp = m["comb"], m["alpha"], m["bmax"], m["sp"]
    nv = len(comb) // 2
    if nv < 60:
        return dict(is_pure_30=False, kind="none")
    bm_ev = bm[0:2 * nv:2]
    sp_ev = sp[0:2 * nv:2]
    mv_frames = bm_ev >= 12.0
    if int(mv_frames.sum()) < 80:
        return dict(is_pure_30=False, kind="none")
    rsp = [float(sp_ev[w:w + 5].min()) / max(float(np.median(sp_ev[w:w + 5])), 1e-6)
           for w in range(0, nv - 4, 5) if float(bm_ev[w:w + 5].max()) >= 15.0]
    if len(rsp) < 12 or float(np.median(rsp)) < 0.86:
        # 5-frame duplicate dip present -> 24-in-30 telecine/pulldown, NOT pure 30p/60i
        return dict(is_pure_30=False, kind="none")

    # Check 1: >= 88% of clip covered by 29.97 progressive sections
    prog_cov = sum(e - s for s, e in progressive_sections(m)) / max(1, len(comb))
    if prog_cov >= 0.88:
        return dict(is_pure_30=True, kind="30p", coverage=prog_cov, med_rsp=float(np.median(rsp)))

    # Check 2: Pure 59.94i video throughout (every moving field is its own moment, no clean pair in 5)
    moving_f = np.isfinite(al) & (np.concatenate([[0.0], bm[:-1]]) >= 15.0)
    between_f = moving_f & (al > 0.20) & (al < 0.80)
    nm = int(moving_f.sum())
    if nm >= 120 and float(between_f.sum()) >= 0.80 * nm:
        r_comb = [float(comb[w:w + 5].min()) / max(float(np.median(comb[w:w + 5])), 1e-6)
                  for w in range(0, len(comb) - 4, 5) if float(np.median(bm[w:w + 5])) >= 10.0]
        if len(r_comb) >= 12 and float(np.median(r_comb)) >= VFR_COMB_EVEN:
            return dict(is_pure_30=True, kind="60i", video_share=float(between_f.sum()) / nm,
                        comb_even=float(np.median(r_comb)))
    return dict(is_pure_30=False, kind="none")


def compute_whole_frame_blends(src: vs.VideoNode) -> dict[str, Any]:
    src8 = _to8_metric(src)
    n = src8.num_frames
    y8 = _to8_gray(src8)
    sm = core.resize.Bilinear(core.akarin.Expr(y8, "x", format=vs.GRAYS), 180, 120)
    mind = np.zeros(n, dtype=np.float32)
    bscore = np.zeros(n, dtype=np.float32)
    ring: list[np.ndarray | None] = [None] * 5
    dcand = []
    scand = []
    cmcand = []

    def _check_double_cand(vd: int) -> None:
        b0, b1 = float(bscore[vd]), float(bscore[vd + 1])
        if (min(b0, b1) > WF_DB_GATE[0] and max(b0, b1) > WF_DB_GATE[1]
                and float(bscore[vd - 1]) < 0.35 and float(bscore[vd + 2]) < 0.35):
            fa, fab, fbc, fc = ring[(vd - 1) % 5], ring[vd % 5], ring[(vd + 1) % 5], ring[(vd + 2) % 5]
            chk = float(np.abs((2.0 * fab - fa) - (2.0 * fbc - fc)).mean())
            ac = float(np.abs(fa - fc).mean())
            dcand.append((vd, chk, ac))

    for i, fr in enumerate(sm.frames()):
        ring[i % 5] = np.asarray(fr[0], dtype=np.float32)
        if i >= 2:
            v = i - 1
            p, x, nx = ring[(v - 1) % 5], ring[v % 5], ring[(v + 1) % 5]
            dp = float(np.abs(x - p).mean())
            dn = float(np.abs(x - nx).mean())
            md = min(dp, dn)
            mind[v] = md
            if md > 0.03:
                d = p - nx
                den = float((d * d).sum())
                al = min(1.0, max(0.0, float(((x - nx) * d).sum() / den))) if den > 1e-9 else 0.5
                r = float(np.abs(x - (al * p + (1.0 - al) * nx)).mean())
                bscore[v] = 1.0 - r / md
                if WF_CUTMIX and md >= 5.0 and bscore[v] < 0.25:
                    P, X, N = p - 16.0, x - 16.0, nx - 16.0
                    pp, nn, pn = float((P * P).sum()), float((N * N).sum()), float((P * N).sum())
                    det = pp * nn - pn * pn
                    if det > 1e-6 * max(pp * nn, 1e-9):
                        px_, nx_ = float((P * X).sum()), float((N * X).sum())
                        a_ = (px_ * nn - nx_ * pn) / det
                        b_ = (nx_ * pp - px_ * pn) / det
                        r2 = float(np.abs(X - a_ * P - b_ * N).mean())
                        s_ = pn / nn if nn > 1e-9 else 0.0
                        ml_p, ml_n = float(np.abs(P).mean()), float(np.abs(N).mean())
                        coll = float(np.abs(P - s_ * N).mean()) / max(ml_p, 1e-6)
                        cmcand.append((v, a_, b_, 1.0 - r2 / md, coll, ml_p, ml_n))
        if i >= 4:
            vs_ = i - 2
            if float(bscore[vs_]) > 0.50 and float(bscore[vs_ - 1]) < 0.35 and float(bscore[vs_ + 1]) < 0.35:
                fp_, fx_, fn_ = ring[(vs_ - 1) % 5], ring[vs_ % 5], ring[(vs_ + 1) % 5]
                mid = 0.5 * (fp_ + fn_)
                r_ = float(np.abs(fx_ - mid).mean())
                pn_ = float(np.abs(fp_ - fn_).mean())
                scand.append((vs_, r_, pn_))
        if i >= 5:
            _check_double_cand(i - 3)
    if n >= 5:
        _check_double_cand(n - 3)

    mm = mind[1:-1] if n > 2 else np.array([], dtype=np.float32)
    sub = mm[mm < 1.5]
    if len(sub) >= 20:
        nf = float(np.median(sub))
        mind_min = min(2.0, max(0.6, 2.5 * nf))
        pn_min = 2.0 * mind_min
    else:
        nf, mind_min, pn_min = float("nan"), 2.0, 4.0

    db_starts = set()
    for vd, chk, ac in dcand:
        if (vd - 1) in db_starts:
            continue
        if float(mind[vd]) > mind_min and float(mind[vd + 1]) > mind_min and ac > 1e-4 and chk < 0.25 * ac:
            db_starts.add(vd)

    singles = set()
    for vs_, r_, pn_ in scand:
        if vs_ in db_starts or (vs_ - 1) in db_starts:
            continue
        if float(mind[vs_]) > mind_min and pn_ > pn_min and r_ < 0.20 * pn_:
            singles.add(vs_)

    cutmix = set()
    for v, a_, b_, q_, coll, ml_p, ml_n in cmcand:
        if (a_ >= WF_CUTMIX[0] and b_ >= WF_CUTMIX[0] and a_ + b_ <= 1.6 and q_ >= WF_CUTMIX[1]
                and coll >= WF_CUTMIX[2] and ml_p >= 5.0 and ml_n >= 5.0
                and v not in db_starts and (v - 1) not in db_starts):
            cutmix.add(v)

    return dict(mind=mind, bscore=bscore, db_starts=db_starts, singles=singles, cutmix=cutmix,
                n_vid=n, noise_floor=nf, mind_min=mind_min, pn_min=pn_min)


def plan_whole_frame(m: dict, wf: dict | None = None) -> list[dict]:
    """Bug #1 fix + adaptive band: marks unavoidable WF_CUTMIX blends blend_risk=True (original=no), validates
    held-C cleanliness & actual survival in kept_set, and widens DP band gracefully on multi-cut long clips."""
    n_fields = len(m["adj"])
    n_vid = n_fields // 2
    wf_missing = wf is None
    if wf_missing:
        sp_ev = m["sp"][0:2 * n_vid:2]
        mind = np.minimum(sp_ev, np.concatenate([[sp_ev[0]], sp_ev[:-1]])) if n_vid else np.array([], dtype=np.float32)
        bscore = np.zeros(n_vid, dtype=np.float32)
        db_starts, singles, cutmix = set(), set(), set()
    else:
        mind, bscore = wf["mind"], wf["bscore"]
        db_starts, singles = wf["db_starts"], wf["singles"]
        cutmix = set(wf.get("cutmix", ()))

    M = n_vid
    n_keep = max(1, round(M * 4 / 5)) if M else 0
    n_drop = M - n_keep
    if n_drop <= 0:
        selected = list(range(M))
    else:
        def dcost(v: int) -> float:
            if v in singles:
                return -80.0
            if v in db_starts or (v - 1) in db_starts:
                return -20.0
            if v in cutmix:
                return -15.0
            md = float(mind[v])
            bs = float(bscore[v])
            if md >= 5.0 and bs < 0.25:
                return 60.0 + min(md, 40.0)
            if bs > 0.35 and md > 1.5:
                return -10.0
            return min(md, 35.0)

        band = max(6, min(24, 4 + M // 3000))
        INF = 1e12
        dp: list[dict[int, float]] = [{} for _ in range(n_drop)]
        par: list[dict[int, int]] = [{} for _ in range(n_drop)]
        for d in range(n_drop):
            ideal = int(round((d + 0.5) * M / n_drop))
            lo = max(d * 2, ideal - band)
            hi = min(M - 1 - (n_drop - 1 - d) * 2, ideal + band)
            if lo > hi:
                lo = hi = min(M - 1, max(0, ideal))
            for j in range(lo, hi + 1):
                c_here = dcost(j) + 0.25 * abs(j - ideal)
                if d == 0:
                    pen = 45.0 * sum(1 for u in range(0, j) if u in db_starts and u + 1 < j)
                    dp[0][j] = c_here + pen
                    par[0][j] = -1
                else:
                    best = INF
                    best_p = -1
                    for jp, prev_c in dp[d - 1].items():
                        gap = j - jp
                        if gap < 2 or gap > WF_GAP_MAX:
                            continue
                        trans = 0.4 * abs(gap - 5)
                        for u in range(jp + 1, j - 1):
                            if u in db_starts:
                                trans += 45.0
                        tot = prev_c + trans + c_here
                        if tot < best:
                            best = tot
                            best_p = jp
                    if best < INF:
                        dp[d][j] = best
                        par[d][j] = best_p

        best_end = INF
        last_j = -1
        for j, c_val in dp[n_drop - 1].items():
            tail_pen = 45.0 * sum(1 for u in range(j + 1, M - 1) if u in db_starts)
            if c_val + tail_pen < best_end:
                best_end = c_val + tail_pen
                last_j = j
        dropped = set()
        if last_j >= 0:
            cur = last_j
            for d in range(n_drop - 1, -1, -1):
                dropped.add(cur)
                cur = par[d][cur]
        else:
            for d in range(n_drop):
                dropped.add(min(M - 1, d * 5 + 2))
        selected = [v for v in range(M) if v not in dropped]

    kept_set = set(selected)
    contaminated = singles | cutmix | db_starts | {u + 1 for u in db_starts}
    out = []
    for k, v in enumerate(selected):
        e = 2 * v
        if wf_missing:
            out.append(dict(slot=k, first=e, size=2, phase=0, ref=0.0, change=0.0, scene_ghost=-1.0,
                            kind="weave", field=e, comb=float(m["comb"][e]), blend_risk=True,
                            reason="whole-frame mode: blend scan missing (not verified original)"))
            continue
        a = v if v in db_starts else (v - 1 if (v - 1) in db_starts else None)
        if a is not None:
            c_frame = a + 2
            if v == a + 1 and a in kept_set and c_frame < M and c_frame not in contaminated:
                # Clean C exists; only set held=True if C itself is actually emitted next in kept_set!
                is_held_next = (c_frame in kept_set)
                out.append(dict(
                    slot=k, first=2 * c_frame, size=2, phase=0, ref=0.0, change=0.0, scene_ghost=-1.0,
                    kind="weave", field=2 * c_frame, comb=float(m["comb"][min(2 * c_frame, n_fields - 1)]),
                    **({"held": True} if is_held_next else {}),
                    reason="whole-frame mode: clean C held (both double-blend frames in window)",
                ))
            else:
                out.append(dict(slot=k, first=e, size=2, phase=0, ref=0.0, change=0.0, scene_ghost=-1.0,
                                kind="unblend", field=e, unblend_v=a, comb=float(m["comb"][e]),
                                reason="whole-frame mode: picture B unblended from A, AB, BC, C"))
        elif v in singles:
            out.append(dict(slot=k, first=e, size=2, phase=0, ref=0.0, change=0.0, scene_ghost=-1.0,
                            kind="weave", field=e, comb=float(m["comb"][e]), blend_risk=True,
                            reason="whole-frame mode: unavoidable single-blend frame (not original)"))
        elif v in cutmix:
            out.append(dict(slot=k, first=e, size=2, phase=0, ref=0.0, change=0.0, scene_ghost=-1.0,
                            kind="weave", field=e, comb=float(m["comb"][e]), blend_risk=True,
                            reason="whole-frame mode: unavoidable cut-mix blend frame (not original)"))
        else:
            out.append(dict(slot=k, first=e, size=2, phase=0, ref=0.0, change=0.0, scene_ghost=-1.0,
                            kind="weave", field=e, comb=float(m["comb"][e]),
                            reason="whole-frame mode: clean progressive video frame"))
    return out


def plan_pal_22(m: dict) -> list[dict]:
    """2:2 PAL / 25i phase-tracking field matcher (in-phase pair 2k vs 1-field-shifted pair 2k+1 via 2-state Viterbi)
    with lossless QTGMC bob fallback on combed/blended frames. Output stays 25p."""
    comb, al, bm = m["comb"], m["alpha"], m["bmax"]
    n = len(comb)
    nv = n // 2
    if nv == 0:
        return []
    c_norm = np.minimum(comb / (_local_median(comb) + 0.5), 4.0)
    mot = np.clip((np.concatenate([[0.0], bm[:-1]]) - 10.0) / 40.0, 0.0, 1.0) * np.isfinite(al)
    al_c = np.clip(np.nan_to_num(al, nan=0.5), 0.0, 1.0)

    # Cost per video frame k for parity 0 (pair 2k) vs parity 1 (pair 2k+1)
    E = np.zeros((nv, 2))
    for k in range(nv):
        e0 = 2 * k
        e1 = min(n - 2, 2 * k + 1)
        E[k, 0] = 2.0 * c_norm[e0] + 2.0 * mot[e0] * al_c[e0]
        E[k, 1] = (2.0 * c_norm[e1] + 2.0 * mot[e1] * al_c[e1]) + 0.02 if (2 * k + 2 < n) else 1e6

    sw_cost = 12.0
    cost = E[0].copy()
    back = np.zeros((nv, 2), int)
    for k in range(1, nv):
        for s_to in (0, 1):
            c0 = cost[0] + (0.0 if s_to == 0 else sw_cost)
            c1 = cost[1] + (0.0 if s_to == 1 else sw_cost)
            back[k, s_to] = 0 if c0 <= c1 else 1
            cost[s_to] = (c0 if c0 <= c1 else c1) + E[k, s_to]
    par = np.zeros(nv, int)
    par[-1] = int(cost.argmin())
    for k in range(nv - 1, 0, -1):
        par[k - 1] = back[k, par[k]]

    ref_arr = _local_median(np.minimum(comb[0:2 * nv:2], comb[1:2 * nv:2]), r=12)
    out = []
    for k in range(nv):
        p = int(par[k])
        f_pair = 2 * k + p
        ref = float(ref_arr[k])
        if f_pair < n - 1 and comb[f_pair] <= ref * TRIPLE_TOL[0] + TRIPLE_TOL[1] and same_moment(m, f_pair) \
                and small_ok(m, f_pair) and chroma_ok(m, f_pair):
            out.append(dict(slot=k, first=2 * k, size=2, phase=p, ref=ref, change=0.0, scene_ghost=0.0,
                            kind="weave", field=f_pair, comb=float(comb[f_pair]),
                            reason="PAL 2:2 woven" if p == 0 else "PAL 2:2 phase-shifted weave"))
        else:
            keep_f = min(n - 1, 2 * k + 1)
            out.append(dict(slot=k, first=2 * k, size=2, phase=p, ref=ref, change=0.0, scene_ghost=0.0,
                            kind="bob", field=keep_f, comb=float(comb[min(f_pair, n - 1)]),
                            reason="PAL 2:2 pair combed or mixed: clean field kept"))
    return out


def plan_keep30(m: dict) -> list[dict]:
    """Keep 29.97p frame rate for pure native 30p/60i non-film video: weave clean progressive pairs bit-exact,
    rebuild interlaced 60i frames via lossless QTGMC."""
    comb = m["comb"]
    n = len(comb)
    nv = n // 2
    ev_comb = comb[0:2 * nv:2]
    ref_med = _local_median(ev_comb, r=12) if nv else np.zeros(0)
    out = []
    for v in range(nv):
        e = 2 * v
        ref = min(float(ref_med[v]), 4.0)
        ok = (e + 1 < n and comb[e] <= ref * PAIR_TOL[0] + PAIR_TOL[1]
              and same_moment(m, e) and small_ok(m, e) and chroma_ok(m, e))
        if ok:
            out.append(dict(slot=v, first=e, size=2, phase=0, ref=ref, change=0.0, scene_ghost=0.0,
                            kind="weave", field=e, comb=float(comb[e]),
                            reason="native 29.97p frame: woven bit-exact"))
        else:
            out.append(dict(slot=v, first=e, size=2, phase=0, ref=ref, change=0.0, scene_ghost=0.0,
                            kind="bob", field=min(n - 1, e + 1), comb=float(comb[e]),
                            reason="native 59.94i video motion: rebuilt at 29.97p"))
    return out


def drift_sections(phase: np.ndarray, m: dict | None = None) -> list[dict]:
    if m is not None and LEAD_DETECTION:
        phase = estimate_cadence(m, allow_lead=False)[0]
    n = len(phase)
    if n < 2:
        return []
    sw = np.flatnonzero(np.diff(phase) != 0)
    steps = (phase[sw + 1] - phase[sw]) % 5
    out = []
    for d in (1, 4):
        chain: list[int] = []
        other = 0
        def close():
            if len(chain) < DRIFT_MIN_SLIPS or len(chain) < DRIFT_SHARE * (len(chain) + other):
                return
            gaps = np.diff(chain)
            g = float(np.median(gaps))
            if g <= 0 or np.mean(np.abs(gaps - g) <= 0.35 * g) < 0.5:
                return
            out.append(dict(start=max(0, int(chain[0] - g)), end=min(n, int(chain[-1] + g)), slips=len(chain), gap=g))
        for i, s in zip(sw, steps):
            if s == 5 - d:
                close(); chain, other = [], 0
            elif s == d:
                if chain and i - chain[-1] > DRIFT_MAX_GAP:
                    close(); chain, other = [], 0
                chain.append(int(i))
            elif chain:
                other += 1
        close()
    if m is not None:
        out = [s for s in out if _drift_is_blended(m, phase, s["start"], s["end"])]
    return sorted(out, key=lambda s: s["start"])


def _drift_is_blended(m: dict, phase: np.ndarray, start: int, end: int) -> bool:
    n = len(m["adj"])
    role = (np.arange(n) - phase) % 5
    al, bm = m["alpha"], m["bmax"]
    sel = np.zeros(n, bool)
    sel[start:end] = True
    moving = np.concatenate([[False], bm[:-1] >= 30]) & np.isfinite(al)
    a = al[sel & moving & (role == 4)]
    if len(a) < 30:
        return True
    return float(np.mean((a > 0.2) & (a < 0.8))) >= DRIFT_MIX_MIN


def _fields_of(d: dict) -> set[int]:
    if d["kind"] == "drop":
        return set()
    return {d["field"], d["field"] + 1} if d["kind"] in ("weave", "unblend") else {d["field"]}


def _lead_bob_cleanest(m: dict, out: list[dict]) -> None:
    al, bm = m.get("alpha"), m["bmax"]
    if al is None:
        return
    n = len(al)
    def mix(f: int) -> float:
        if not (1 <= f < n - 1) or not np.isfinite(al[f]) or bm[f - 1] < 16 or not (-0.35 <= al[f] <= 1.35):
            return float("nan")
        return max(0.0, float(min(al[f], 1.0 - al[f])))
    for d in out:
        if d["kind"] != "bob" or d.get("layout") != "lead":
            continue
        f = d["field"]
        mk = mix(f)
        if not (mk >= 0.15):
            continue
        lo, hi = d["first"], d["first"] + d["size"]
        cands = []
        for g in range(lo, hi):
            if g == f or not np.isfinite(mix(g)):
                continue
            if (al[g] >= 0.94 and g - 1 >= lo) or (al[g] <= 0.06 and g + 1 < hi):
                cands.append((mix(g), min(abs(al[g]), abs(al[g] - 1.0)), g))
        if not cands:
            continue
        mg, _, g = min(cands)
        if mg <= 0.06:
            d["field"] = g
            d["reason"] = (d.get("reason") or "rebuilt") + "; least-mixed field of the picture kept"


def _keep_picture_before_cut(m: dict, out: list[dict], phase: np.ndarray) -> None:
    n = len(m["adj"])
    adj, comb = m["adj"], m["comb"]
    switches = np.flatnonzero(np.diff(phase) != 0) + 1
    prog = progressive_sections(m)
    w = CUT_PICTURE_CALM
    for k, d in enumerate(out[:-1]):
        if d["kind"] != "drop" or not d.get("reason", "").startswith("orphan") or d.get("layout") == "lead":
            continue
        s = d["first"]
        if s < 2 or s + 2 >= n or (s + 1) in _fields_of(out[k + 1]):
            continue
        if np.sum(np.abs(switches - (s + 1)) <= w) > 1 or any(a - 2 * w <= s < b + 2 * w for a, b in prog):
            continue
        if not (adj[s] < 0.5 * adj[s + 1] and not still(m, s) and not still(m, s - 2)):
            continue
        ghost_free = 0 <= d.get("scene_ghost", -1.0) < GHOST_FREE
        if ghost_free and comb[s] <= d["ref"] * PAIR_TOL[0] + PAIR_TOL[1] and same_moment(m, s) and small_ok(m, s) and chroma_ok(m, s):
            d.update(kind="weave", field=s, comb=float(comb[s]), reason="picture before a scene cut (its own two fields)")
        else:
            why = _why_pair_failed(m, s, d["ref"]) if ghost_free else ""
            d.update(
                kind="bob", field=s + 1, comb=float(comb[s]),
                reason=(("picture changed (ghost-free scene): " + why if why else "picture changed: 1st field ghosted")
                        + " (picture before a scene cut)"),
            )


def _no_shared_fields(out: list[dict], before: list[dict]) -> None:
    for _ in range(len(out) + 1):
        ks = [k for k, d in enumerate(out) if d["kind"] != "drop"]
        changed = False
        for a, b in zip(ks, ks[1:]):
            da, db = out[a], out[b]
            if not (_fields_of(da) & _fields_of(db)):
                continue
            if da.get("held") or db.get("held"):
                continue
            for k in (b, a):
                if out[k].get("reason", "").startswith("29.97 progressive") and out[k] != before[k]:
                    out[k] = dict(before[k])
                    changed = True
                    break
            if changed:
                break
        if not changed:
            return


def _translate_lead_reason(rsn: str) -> str:
    """Bug #6a fix: accurately invert field numbers & direction when mapping reversed lead decisions back to forward time."""
    rsn = rsn.replace("1st field ghosted", "last field carries the next picture")
    rsn = rsn.replace("3rd field differs locally: 1st+2nd field woven", "1st field differs locally: 2nd+3rd field woven")
    rsn = rsn.replace("3rd field belongs to the next picture: 1st and 2nd field woven",
                      "1st field belongs to the previous picture: 2nd and 3rd field woven")
    rsn = rsn.replace("3rd field: same drawing, changed light / small change: 1st and 2nd field woven",
                      "1st field: same drawing, changed light / small change: 2nd and 3rd field woven")
    return rsn


def _plan_core(m: dict, phase: np.ndarray, lead: np.ndarray) -> list[dict]:
    n = len(m["adj"])
    out = _plan_slots(m, phase)
    if lead.any():
        mr = reverse_measure(m)
        rev = {(d["first"], d["size"]): d for d in _plan_slots(mr, (n - 2 - phase[::-1]) % 5, mirrored=True)}
        for k, d in enumerate(out):
            s, size = d["first"], d["size"]
            if not lead[s:s + size].mean() > 0.5 or (n - s - size, size) not in rev:
                continue
            r = rev[(n - s - size, size)]
            nd = dict(d, kind=r["kind"], comb=r["comb"], ref=r["ref"], layout="lead",
                      scene_ghost=r.get("scene_ghost", -1.0),
                      field=(n - 2 - r["field"]) if r["kind"] == "weave" else (n - 1 - r["field"]))
            for stale in ("reason", "scene_ghost_raw", "first_clean", "alpha_clean"):
                nd.pop(stale, None)
            if r.get("reason"):
                nd["reason"] = _translate_lead_reason(r["reason"])
            out[k] = nd
        if LEAD_BOB_CLEANEST:
            _lead_bob_cleanest(m, out)

    comb = m["comb"]
    _keep_picture_before_cut(m, out, phase)
    bad = np.array([
        d.get("reason", "").startswith("fields from different")
        or (d.get("reason", "").startswith(("3rd field belongs to the next picture", "3rd field: same drawing"))
            and d.get("layout") != "lead" and d["size"] == 3
            and comb[d["first"] + 1] <= d["ref"] * TRIPLE_TOL[0] + TRIPLE_TOL[1]
            and not same_moment(m, d["first"] + 1))
        for d in out
    ], float)
    tri = np.array([d["size"] >= 3 for d in out], float)
    r_win = VIDEO_SECTION[0]
    for k, d in enumerate(out):
        if d["kind"] != "weave":
            continue
        lo, hi = max(0, k - r_win), k + r_win + 1
        if tri[lo:hi].sum() >= 6 and bad[lo:hi].sum() >= VIDEO_SECTION[1] * tri[lo:hi].sum():
            s0, e0 = d["first"], d["first"] + d["size"]
            if d.get("reason", "").startswith("picture before a scene cut"):
                e0 = d["field"] + 2
            last_is_bad = d.get("layout") == "lead" and d["field"] + 2 >= e0
            d.update(kind="bob", field=d["field"] + 1 if d["field"] + 1 < e0 and not last_is_bad else d["field"],
                     reason="inside a video-rate section")

    for k in range(len(out) - 1):
        d, nx = out[k], out[k + 1]
        if (d["kind"] == "bob" and nx["kind"] == "weave" and nx["first"] >= 1 and still(m, nx["first"] - 1)
                and d.get("reason", "").startswith(("picture changed", "fields from different", "only one clean"))):
            d.update(kind="weave", field=nx["field"], held=True,
                     reason="held drawing: same picture as the next film frame, its clean fields used")

    before_prog = [dict(d) for d in out]
    for s0, e0, par in _progressive_sections_with_parity(m):
        st_f = max(par, s0 - (s0 - par) % 2)
        ev = np.arange(st_f, max(st_f, e0 - 1), 2)
        ref = float(np.median(comb[ev])) if len(ev) else 0.0
        last = -1
        for d in out:
            a, b = d["first"], d["first"] + d["size"]
            if d["kind"] == "drop" or a < s0 or b > e0:
                continue
            c_lo = max(0, (a - par) // 2)
            c_hi = (b - 1 - par) // 2
            cands = [c for c in range(c_lo, c_hi + 1) if c > last and 2 * c + par + 1 < n]
            if not cands:
                continue
            c = max(cands, key=lambda c: (len({2 * c + par, 2 * c + par + 1} & set(range(a, b))), -c))
            e = 2 * c + par
            if same_moment(m, e) and small_ok(m, e) and chroma_ok(m, e) and comb[e] <= ref * TRIPLE_TOL[0] + TRIPLE_TOL[1]:
                d.update(kind="weave", field=e, prog_parity=par,
                         reason="29.97 progressive section: the video frame's own two fields")
                d.pop("held", None)
                last = c

    for k in range(len(out) - 2, -1, -1):
        d = out[k]
        if d["kind"] == "weave" and d.get("held"):
            nx = next((x for x in out[k + 1:] if x["kind"] != "drop"), None)
            if nx is not None and nx["kind"] == "weave" and nx["field"] != d["field"]:
                d.update(field=nx["field"], comb=float(comb[nx["field"]]))
    _no_shared_fields(out, before_prog)
    return out


REPAIR_REASON = {
    "change": "part of the picture changes between the two fields: that area rebuilt",
    "before": "the 1st field still shows the picture before: the changed area rebuilt",
}


def _first_field_from_before(m: dict, d: dict) -> bool:
    if d["kind"] != "weave" or d.get("blend_risk") or d.get("layout") == "lead":
        return False
    if (d.get("reason") or "").startswith("29.97 progressive"):
        return False
    i, n = d["field"], len(m["adj"])
    al = m.get("alpha")
    if al is None or i < 2 or i + 1 >= n - 2 or not np.isfinite(al[i]):
        return False
    if REPAIR_BEFORE_NOISE_GUARD and still(m, i - 1):
        tcv = m.get("tcomb")
        if tcv is None or not np.isfinite(tcv[i]) or tcv[i] < LOOK_SWITCH_MIN:
            return False
    return bool(al[i] >= REPAIR_ALPHA and m["bmax"][i - 1] < 16)


def _changes_between_fields(m: dict, d: dict) -> bool:
    if d["kind"] != "weave" or d.get("blend_risk") or d.get("layout") == "lead":
        return False
    if d.get("reason") not in (None, "", "scene without ghost"):
        return False
    i, n = d["field"], len(m["adj"])
    if i < 2 or i + 1 >= n - 2 or not d.get("scene_ghost", 1.0) < GHOST_FREE or d.get("scene_ghost", 1.0) < 0:
        return False
    st = m.get("strong")
    return bool(still(m, i - 2) and m["bmax"][i - 1] > HOLD_MAX and st is not None and st[i - 1] >= REPAIR_MIN_PIXELS)


def _look_switch(m: dict, out: list[dict]) -> int:
    tc = m.get("tcomb")
    if tc is None:
        return 0
    n = len(m["adj"])
    comb = m["comb"]
    live = [k for k, d in enumerate(out) if d["kind"] != "drop"]
    def fl(d):
        return {d["field"], d["field"] + 1} if d["kind"] == "weave" else {d["field"]}
    done = 0
    lb_cands = []
    for pos, k in enumerate(live):
        d = out[k]
        if d["kind"] != "weave" or d.get("held") or d.get("look_switch") or (d.get("blend_risk") and not LOOK_SWITCH_BLENDED):
            continue
        r = d.get("reason", "") or ""
        if r.startswith(("29.97 progressive", "inside a video-rate")):
            continue
        f = d["field"]
        if not (0 <= f < n - 1 and np.isfinite(tc[f]) and tc[f] >= LOOK_SWITCH_MIN):
            continue
        nb = set()
        if pos > 0: nb |= fl(out[live[pos - 1]])
        if pos + 1 < len(live): nb |= fl(out[live[pos + 1]])
        best = None
        for j in (f - 1, f + 1):
            if not (1 <= j < n - 2 and np.isfinite(tc[j]) and tc[j] < LOOK_SWITCH_MIN and 3 * tc[j] <= tc[f]):
                continue
            if {j, j + 1} & nb:
                continue
            if not (comb[j] <= d["ref"] * TRIPLE_TOL[0] + TRIPLE_TOL[1] and same_moment(m, j) and small_ok(m, j) and chroma_ok(m, j)):
                continue
            if best is None or tc[j] < tc[best]:
                best = j
        if best is not None:
            d.update(field=best, comb=float(comb[best]), look_switch=True,
                     reason=(r + "; " if r else "") + "look switch: the neighbouring pair of fields is clean")
            done += 1
        elif LOOK_BOB_FALLBACK and not d.get("repair"):
            shp = m.get("shape")
            if shp is not None and tc[f] >= LOOK_BOB_TC and np.isfinite(shp[f]) and shp[f] >= LOOK_BOB_SHAPE:
                alt = [(float(tc[j]), j) for j in (f - 1, f + 1)
                       if 0 <= j < n - 1 and np.isfinite(tc[j]) and tc[j] < LOOK_BOB_ALT and 5 * tc[j] <= tc[f]]
                if alt:
                    _, j = min(alt)
                    keep = f if j == f + 1 else f + 1
                    d.update(
                        kind="bob", field=keep, look_bob=True,
                        reason=(r + "; " if r else "") + "woven pair combs (one field already shows the next "
                               "drawing, the neighbouring pairing is clean but cannot be used): one field kept",
                    )
                    done += 1
                    lb_cands.append((pos, f, j))
                    q = pos - 1
                    while q >= 0:
                        h = out[live[q]]
                        if not (h.get("held") and h["kind"] == "weave" and h["field"] == f):
                            break
                        h.update(kind="bob", field=keep, look_bob=True,
                                 reason=(h.get("reason") or "") + "; repeats the next frame, rebuilt the same way")
                        q -= 1
    if LOOK_BOB_CLEANEST and lb_cands:
        al = m.get("alpha")
        for pos, f, j in lb_cands:
            d = out[live[pos]]
            keep = d["field"]
            other = f + 1 if keep == f else f
            chain = []
            q = pos - 1
            while q >= 0 and out[live[q]].get("look_bob") and out[live[q]]["kind"] == "bob" and out[live[q]]["field"] == keep \
                    and "rebuilt the same way" in (out[live[q]].get("reason") or ""):
                chain.append(q)
                q -= 1
            nb_real = set()
            if q >= 0: nb_real |= fl(out[live[q]])
            if pos + 1 < len(live): nb_real |= fl(out[live[pos + 1]])
            if (al is not None and other not in nb_real and 1 <= keep < n - 1 and np.isfinite(al[keep])
                    and m["bmax"][keep - 1] >= 8
                    and ((j == f + 1 and al[keep] < 0.5) or (j == f - 1 and al[keep] > 0.5))):
                for idx in [pos] + chain:
                    out[live[idx]]["field"] = other
                    out[live[idx]]["reason"] = (out[live[idx]].get("reason") or "") + "; the clean field of the picture"
    return done


def _bob_sand(m: dict, out: list[dict]) -> int:
    comb, bmax, tcomb = m["comb"], m["bmax"], m.get("tcomb")
    live = [k for k, d in enumerate(out) if d["kind"] != "drop"]
    def motion_bob(d):
        r = d.get("reason") or ""
        return d["kind"] == "bob" and not ("1st field ghosted" in r or "last field carries" in r or "no clean field" in r)
    def cb(d):
        return max(float(comb[d["field"]]), float(comb[d["first"]]))
    hits = []
    for q in range(1, len(live) - 1):
        d = out[live[q]]
        if d["kind"] != "weave" or d.get("held") or d.get("look_switch"):
            continue
        if (d.get("reason") or "").startswith("29.97 progressive"):
            continue
        f = d["field"]
        if not (comb[f] >= BOB_SAND[1] and bmax[f] >= BOB_SAND[2]):
            continue
        if tcomb is None or not np.isfinite(tcomb[f]) or tcomb[f] < LOOK_SWITCH_MIN:
            continue
        dp, dn = out[live[q - 1]], out[live[q + 1]]
        if motion_bob(dp) and motion_bob(dn) and min(cb(dp), cb(dn)) >= BOB_SAND[0]:
            hits.append(d)
    for d in hits:
        if d.get("repair"):
            d["reason"] = d.get("reason_unrepaired", d.get("reason", ""))
            for k in ("repair", "repair_need", "reason_unrepaired"):
                d.pop(k, None)
        r = d.get("reason") or ""
        d.update(kind="bob", field=d["field"] + 1, bob_sand=True,
                 reason=(r + "; " if r else "") + "combs between two combing rebuilt frames (camera shake at video rate): one field kept")
    return len(hits)


def _sync_keeper(m: dict, out: list[dict]) -> int:
    """Bug #2 overhaul:
      - Executed AFTER assess_repairs() so cleared flat repair candidates are eligible
      - Guards empty rng (`if rng and all(...)`) at clip tail
      - Dynamically evaluates redundancy against SURVIVING (`not in gone`) neighbors so a unique drawing can never be
        erased by dropping both frames of a pair
      - Does NOT double-decimate 29.97p progressive sections ahead of zero-motion SYNC_STILL holds."""
    live = [i for i, d in enumerate(out) if d["kind"] != "drop"]
    nl = len(live)
    if nl == 0:
        return 0
    n_fields = len(m["adj"])

    # Detect any 29.97p frame that sits in a local surplus (>4 frames emitted within 10 fields due to phase switch)
    prog_surplus: set[int] = set()
    for q in range(nl):
        d = out[live[q]]
        if d["kind"] == "weave" and (d.get("reason") or "").startswith("29.97 progressive"):
            f0 = d["first"]
            cnt10 = sum(1 for u in range(max(0, q - 4), min(nl, q + 5))
                        if f0 <= out[live[u]]["first"] < f0 + 10)
            if cnt10 > 4:
                prog_surplus.add(q)

    gone: set[int] = set()
    gone_sorted: list[int] = []

    def prev_alive(p: int) -> int | None:
        q = p - 1
        while q >= 0 and q in gone:
            q -= 1
        return q if q >= 0 else None

    def next_alive(p: int) -> int | None:
        q = p + 1
        while q < nl and q in gone:
            q += 1
        return q if q < nl else None

    def cand_live(p: int) -> float | None:
        if p in gone:
            return None
        d = out[live[p]]
        if d.get("repair"):
            return None
        nxt_p = next_alive(p)
        prv_p = prev_alive(p)
        if d["kind"] == "weave" and d.get("held"):
            # Valid class 0 ONLY if the next surviving frame still shows the identical woven pair!
            if nxt_p is not None and out[live[nxt_p]]["kind"] == "weave" and out[live[nxt_p]]["field"] == d["field"]:
                return 0.0
            return None
        r = d.get("reason") or ""
        if d["kind"] == "bob" and r.startswith("no clean field"):
            f = d["field"]
            match_prev = (prv_p is not None and f >= 2 and abs(f - out[live[prv_p]]["field"]) <= 3 and still(m, f - 2))
            match_next = (nxt_p is not None and f + 2 < n_fields and abs(out[live[nxt_p]]["field"] - f) <= 3 and still(m, f))
            return 1.0 if (match_prev or match_next) else 3.0
        if d["kind"] == "weave" and r.startswith("29.97 progressive") and p in prog_surplus:
            return 2.0
        if SYNC_STILL and d["kind"] in ("weave", "bob") and not d.get("held") and nxt_p is not None:
            e = out[live[nxt_p]]
            if e["kind"] in ("weave", "bob") and e["field"] > d["field"] and (e["field"] - d["field"]) <= 6:
                rng = [j for j in range(d["field"], e["field"] + 1) if j + 2 < n_fields]
                if rng and all(still(m, j) for j in rng):
                    return 2.5
                if SYNC_FROZEN is not None and d["kind"] == "weave" and rng and all(
                        m["sp"][j] < SYNC_FROZEN[0] and m["bmax"][j] <= SYNC_FROZEN[1] and m["comb"][j] <= SYNC_FROZEN[2]
                        for j in rng):
                    return 3.5
        if d["kind"] == "weave" and r.startswith("29.97 progressive") and not d.get("held"):
            return 3.2
        return None

    ftime = np.array([out[i]["first"] / 2.5 for i in live])
    base = np.arange(nl, dtype=np.float64) - ftime
    # Fast pre-filter of indices that COULD ever be candidates
    potential = np.array([p for p in range(nl) if cand_live(p) is not None], dtype=int)
    done = 0

    for k in range(nl):
        if k in gone:
            continue
        if base[k] - len(gone_sorted) <= SYNC_MAX:
            continue
        cands: list[tuple[int, float]] = []
        lo, hi = k, k + 1
        for wmul in (1, 4):
            lo, hi = max(0, k - wmul * SYNC_WINDOW), min(nl, k + wmul * SYNC_WINDOW + 1)
            sub_idx = potential[(potential >= lo) & (potential < hi)]
            cands = []
            for p_raw in sub_idx:
                p_int = int(p_raw)
                c_val = cand_live(p_int)
                if c_val is not None:
                    cands.append((p_int, c_val))
            if cands:
                break
        if not cands:
            continue

        w = np.arange(lo, hi)
        dev = base[lo:hi] - np.searchsorted(np.array(gone_sorted, int), w, side="left")
        alive = np.array([j not in gone for j in w])
        best = None
        best_n = None
        for p, c in cands:
            if p < k:
                seg = (w > p) & (w <= k) & alive
                exc = max(0.0, -(float(dev[seg].min()) - 1.0) - SYNC_MAX) if seg.any() else 0.0
            elif p > k:
                seg = (w >= k) & (w < p) & alive
                exc = max(0.0, float(dev[seg].max()) - SYNC_MAX) if seg.any() else 0.0
            else:
                exc = 0.0
            sp_key = (float(m["sp"][out[live[p]]["field"] - 1]) if out[live[p]]["field"] >= 1 else 0.0) if c in (2.0, 3.2) else 0.0
            over = exc > SYNC_TOL
            if SYNC_RANK_EXCESS:
                key = (over, round(exc, 2) if over else 0.0, c, round(exc, 2), sp_key, abs(p - k), p)
            else:
                key = (over, c, round(exc, 2), sp_key, abs(p - k), p)
            if c != 3.5 and (best_n is None or key < best_n[0]):
                best_n = (key, p, exc, c)
            if best is None or key < best[0]:
                best = (key, p, c)

        if best_n is not None and SYNC_FROZEN_NEED is not None and best_n[2] <= SYNC_FROZEN_NEED:
            chosen_p, chosen_c = best_n[1], best_n[3]
        else:
            chosen_p, chosen_c = best[1], best[2]

        d = out[live[chosen_p]]
        # If chosen_p was the target of a surviving held predecessor, transfer ownership cleanly so held invariant holds
        prv_p = prev_alive(chosen_p)
        if prv_p is not None:
            dp_prev = out[live[prv_p]]
            if dp_prev.get("held") and dp_prev["field"] == d["field"]:
                nxt_p = next_alive(chosen_p)
                if nxt_p is None or out[live[nxt_p]]["field"] != dp_prev["field"]:
                    dp_prev.pop("held", None)

        d["sync_dropped_kind"] = d["kind"]
        d["sync_class"] = chosen_c
        what = {
            0.0: "held drawing",
            1.0: "lone field, same picture as a neighbour",
            2.0: "surplus 29.97p video frame",
            2.5: "same drawing as the next picture",
            3.0: "lone field with its own in-between picture",
            3.2: "29.97p video frame",
            3.5: "frozen-looking frame (still test failed: jitter / dot crawl)",
        }[chosen_c]
        d.update(kind="drop", reason=f"sync keeper: {what} not output (" + (d.get("reason") or "held drawing") + ")")
        gone.add(chosen_p)
        bisect.insort(gone_sorted, chosen_p)
        done += 1
    return done


def plan(m: dict, wf_info: dict | None = None, run_sync: bool = False,
         effective_rate: str = "24") -> list[dict]:
    """Build frame decision list. Note: when REPAIR is enabled in 24p mode, _sync_keeper runs AFTER assess_repairs()
    so cleared flat repair candidates are eligible (Bug #2d fix)."""
    if effective_rate == "pal_25":
        return plan_pal_22(m)
    if effective_rate == "keep30":
        return plan_keep30(m)
    if WHOLE_FRAME_MODE == "force" or (WHOLE_FRAME_MODE == "auto" and detect_whole_frame(m)["is_whole_frame"]):
        return plan_whole_frame(m, wf_info)

    phase, lead = estimate_cadence(m)
    out = _plan_core(m, phase, lead)
    for sec in drift_sections(phase, m):
        for d in out:
            f = d["field"]
            if d["kind"] == "weave" and sec["start"] <= f < sec["end"] and not (f >= 1 and still(m, f - 1) and still(m, f)):
                d["blend_risk"] = True
    if LOOK_SWITCH:
        _look_switch(m, out)
    if REPAIR:
        kinds: dict[int, str] = {}
        for d in out:
            kind = "change" if _changes_between_fields(m, d) else ("before" if _first_field_from_before(m, d) else None)
            if kind:
                kinds.setdefault(d["field"], kind)
        for d in out:
            kind = kinds.get(d["field"]) if d["kind"] == "weave" else None
            if kind:
                d["repair"] = kind
                low = kind == "before" and m["bmax"][d["field"] - 1] < REPAIR_LOW_MOTION
                d["repair_need"] = REPAIR_LOW_MOTION_PIXELS if low else REPAIR_COMB_MIN
                d["reason_unrepaired"] = d.get("reason", "")
                d["reason"] = ((d.get("reason", "") + "; ") if d.get("reason") else "") + REPAIR_REASON[kind]
    if BOB_SAND is not None:
        _bob_sand(m, out)
    if run_sync and SYNC_KEEPER and effective_rate == "24":
        _sync_keeper(m, out)
    return out


# ---------------------------------------------------------------- pre-plan measurement passes
def _check_dotcrawl(src: vs.VideoNode, tff: bool, m: dict) -> bool:
    if not DOTCRAWL_CHECK:
        return False
    phase, _ = estimate_cadence(m)
    _, gs = _slots_and_ghost_samples(m, phase)
    if len(gs) < 30 or not float(np.median(gs[:, 1])) < GHOST_FREE:
        return False
    if m.get("gblur") is not None:
        return False
    n = len(m["adj"])
    gh, al, bm = m["ghost"], m["alpha"], m["bmax"]
    need = [s for s in range(1, n - 2) if np.isfinite(gh[s]) and bm[s - 1] > 15
            and not (np.isfinite(al[s]) and al[s] > GHOST_REPEAT_ALPHA)]
    if not need:
        return False
    log(f"auto_ivtc: disc median ghost < {GHOST_FREE}; checking {len(need)} fields on blurred fields (dot-crawl guard)...")
    m["gblur"] = measure_blurred_ghost(src, tff, need)
    return True


def _check_chroma(src: vs.VideoNode, tff: bool, m: dict) -> bool:
    if not CHROMA_CHECK or all(k in m for k in ("cpb", "ccmb")):
        return False
    log("auto_ivtc: CHROMA_CHECK: measuring per-field chroma...")
    m["cpb"], m["ccmb"] = measure_chroma(src, tff)
    return True


def _check_decision_tcomb(src: vs.VideoNode, tff: bool, m: dict, effective_rate: str) -> bool:
    """Bug #3 fix: deterministically pre-measure tcomb for every decision rule that reads m['tcomb'] (_slot_combs_ghosted,
    REPAIR_BEFORE_NOISE_GUARD, BOB_SAND), regardless of LOOK_SWITCH or COMB_CHECK settings."""
    if effective_rate in ("pal_25", "keep30"):
        return False
    if WHOLE_FRAME_MODE == "force" or (WHOLE_FRAME_MODE == "auto" and detect_whole_frame(m)["is_whole_frame"]):
        return False
    n = len(m["adj"])
    tc = m.get("tcomb")
    need: set[int] = set()

    if _eff_ghost_alpha() > 0 and GHOST_ALPHA_SLOT_TCOMB > 0:
        gh = m["ghost"]
        for s in range(n - 1):
            if np.isfinite(gh[s]) and gh[s] > GHOST_ALPHA_RAW_MAX and (tc is None or np.isnan(tc[s])):
                need.add(s)

    if (REPAIR and REPAIR_BEFORE_NOISE_GUARD) or (BOB_SAND is not None):
        al, bm = m.get("alpha"), m["bmax"]
        for d in plan(m, run_sync=False, effective_rate=effective_rate):
            if d["kind"] != "weave":
                continue
            i = d["field"]
            if not (0 <= i < n - 1):
                continue
            if REPAIR and REPAIR_BEFORE_NOISE_GUARD and i >= 2 and al is not None and np.isfinite(al[i]) \
                    and al[i] >= REPAIR_ALPHA and bm[i - 1] < 16 and still(m, i - 1):
                if tc is None or np.isnan(tc[i]):
                    need.add(i)
            if BOB_SAND is not None and (tc is None or np.isnan(tc[i])):
                need.add(i)

    if not need:
        return False
    if tc is None:
        m["tcomb"] = tc = np.full(n, np.nan)
    tcb = m.get("tcomb_bot")
    if tcb is None:
        m["tcomb_bot"] = tcb = np.full(n, np.nan)
    new_tc, new_tcb = measure_comb_blocks_pair(src, tff, sorted(need))
    ok = np.isfinite(new_tc); tc[ok] = new_tc[ok]
    okb = np.isfinite(new_tcb); tcb[okb] = new_tcb[okb]
    return True


def _check_planned_weaves(src: vs.VideoNode, tff: bool, m: dict, effective_rate: str = "24") -> bool:
    if SHAPE_MAX <= 0:
        return False
    if effective_rate == "24" and (WHOLE_FRAME_MODE == "force" or (WHOLE_FRAME_MODE == "auto" and detect_whole_frame(m)["is_whole_frame"])):
        return False
    n = len(m["adj"])
    added = False
    for _ in range(3):
        sh = m.get("shape")
        need = sorted({d["field"] for d in plan(m, run_sync=False, effective_rate=effective_rate)
                       if d["kind"] == "weave" and d["field"] < n - 1 and (sh is None or np.isnan(sh[d["field"]]))})
        if not need:
            break
        log(f"auto_ivtc: checking {len(need)} planned weave pair(s) for small-area combing...")
        new = measure_small_combing(src, tff, need)
        if sh is None:
            m["shape"] = new
        else:
            ok = np.isfinite(new)
            sh[ok] = new[ok]
        added = True
    total = 0
    for _ in range(max(16, n)):
        left = sorted({d["field"] for d in plan(m, run_sync=False, effective_rate=effective_rate)
                       if d["kind"] == "weave" and d["field"] < n - 1
                       and (m.get("shape") is None or np.isnan(m["shape"][d["field"]]))})
        if not left:
            break
        if m.get("shape") is None:
            m["shape"] = np.full(n, np.nan)
        m["shape"][left] = np.inf
        total += len(left)
        added = True
    if total:
        log(f"auto_ivtc: {total} pair(s) could not be checked for small-area combing; rebuilt instead of woven")
    return added


def _check_left_pair_switch(src: vs.VideoNode, tff: bool, m: dict, effective_rate: str = "24") -> bool:
    if not LEFT_PAIR_SWITCH or effective_rate in ("pal_25", "keep30"):
        return False
    if WHOLE_FRAME_MODE == "force" or (WHOLE_FRAME_MODE == "auto" and detect_whole_frame(m)["is_whole_frame"]):
        return False
    n = len(m["adj"])
    comb, bmax = m["comb"], m["bmax"]
    alpha_ = m.get("alpha", np.full(n, np.nan))
    added = False
    tried_tc: set[int] = set()
    for _ in range(3):
        dec = plan(m, run_sync=False, effective_rate=effective_rate)
        cand_slots = [d for d in dec if d["kind"] == "weave" and d["size"] == 3
                      and d.get("layout", "lag") != "lead" and not d.get("held")
                      and not (d.get("reason") or "").startswith("29.97 progressive")
                      and d["field"] == d["first"] + 1 and 1 <= d["first"] and d["first"] + 2 < n - 1]
        tc = m.get("tcomb")
        need_tc = sorted({j for d in cand_slots for j in (d["first"], d["first"] + 1, d["first"] + 2)
                          if j not in tried_tc and (tc is None or np.isnan(tc[j]))})
        _ph, _ld = estimate_cadence(m)
        if _ld.any():
            _mr = reverse_measure(m)
            for r in _plan_slots(_mr, (n - 2 - _ph[::-1]) % 5, mirrored=True):
                s_r, z = r["first"], r["size"]
                fs = n - s_r - z
                if (r["kind"] == "weave" and z == 3 and r["field"] == s_r + 1 and 1 <= s_r and s_r + 2 < n - 1
                        and 0 <= fs and _ld[fs:fs + z].mean() > 0.5):
                    for j in (s_r, s_r + 1, s_r + 2):
                        fj = n - 2 - j
                        if 0 <= fj < n - 1 and fj not in tried_tc and (tc is None or np.isnan(tc[fj])):
                            need_tc.append(fj)
            need_tc = sorted(set(need_tc))
        round_added = False
        if need_tc:
            if tc is None:
                m["tcomb"] = tc = np.full(n, np.nan)
            log(f"auto_ivtc: LEFT_PAIR_SWITCH: measuring small-area combing on {len(need_tc)} 3-field pair(s)...")
            new_tc, new_tcb = measure_comb_blocks_pair(src, tff, need_tc)
            ok = np.isfinite(new_tc); tc[ok] = new_tc[ok]
            tcb = m.get("tcomb_bot")
            if tcb is None:
                m["tcomb_bot"] = tcb = np.full(n, np.nan)
            okb = np.isfinite(new_tcb); tcb[okb] = new_tcb[okb]
            tried_tc.update(need_tc)
            added = round_added = True
        if SHAPE_MAX > 0 and tc is not None:
            sh = m.get("shape")
            need_sh = []
            for d in cand_slots:
                s = d["first"]
                if sh is not None and not np.isnan(sh[s]):
                    continue
                if not (np.isfinite(tc[s]) and np.isfinite(tc[s + 1]) and np.isfinite(tc[s + 2])):
                    continue
                a_tc, b_tc, c_tc = float(tc[s]), float(tc[s + 1]), float(tc[s + 2])
                ghost_ok = (np.isfinite(alpha_[s]) and alpha_[s] < 0.05) or bmax[s - 1] < 16
                if (ghost_ok and b_tc >= 8 and a_tc <= 8 and 3 * a_tc <= b_tc
                        and c_tc >= min(200, max(50, 2 * b_tc))
                        and comb[s] <= comb[s + 1] + 0.5
                        and comb[s] <= d["ref"] * PAIR_TOL[0] + PAIR_TOL[1]
                        and same_moment(m, s) and chroma_ok(m, s)):
                    need_sh.append(s)
            need_sh = sorted(set(need_sh))
            if need_sh:
                if sh is None:
                    m["shape"] = sh = np.full(n, np.nan)
                new_sh = measure_small_combing(src, tff, need_sh)
                for s in need_sh:
                    sh[s] = new_sh[s] if np.isfinite(new_sh[s]) else np.inf
                added = round_added = True
        if not round_added:
            break
    return added


def _check_look_switch(src: vs.VideoNode, tff: bool, m: dict, effective_rate: str = "24") -> bool:
    if not LOOK_SWITCH or effective_rate in ("pal_25", "keep30"):
        return False
    if WHOLE_FRAME_MODE == "force" or (WHOLE_FRAME_MODE == "auto" and detect_whole_frame(m)["is_whole_frame"]):
        return False
    n = len(m["adj"])
    added = False
    tried: set[int] = set()
    for _ in range(3):
        tc = m.get("tcomb")
        need = sorted({j for d in plan(m, run_sync=False, effective_rate=effective_rate)
                       if d["kind"] == "weave"
                       for j in (d["field"] - 1, d["field"], d["field"] + 1)
                       if 0 <= j < n - 1 and j not in tried and (tc is None or np.isnan(tc[j]))})
        if not need:
            break
        if tc is None:
            m["tcomb"] = tc = np.full(n, np.nan)
        tcb = m.get("tcomb_bot")
        if tcb is None:
            m["tcomb_bot"] = tcb = np.full(n, np.nan)
        log(f"auto_ivtc: LOOK_SWITCH: measuring small-area combing of {len(need)} field pair(s)...")
        new_tc, new_tcb = measure_comb_blocks_pair(src, tff, need)
        ok = np.isfinite(new_tc); tc[ok] = new_tc[ok]
        okb = np.isfinite(new_tcb); tcb[okb] = new_tcb[okb]
        tried.update(need)
        added = True
        _check_planned_weaves(src, tff, m, effective_rate=effective_rate)
        _check_decision_tcomb(src, tff, m, effective_rate=effective_rate)
    return added


def cached_measure(src: vs.VideoNode, cache_path: Path, cache_key: str, tff: bool,
                   flags: vs.VideoNode | None = None, coded: vs.VideoNode | None = None,
                   first: int = 0, n_full: int = 0, pre_softpair: np.ndarray | None = None,
                   effective_rate: str = "24") -> dict[str, np.ndarray]:
    n = 2 * src.num_frames
    m: dict[str, np.ndarray] | None = None
    loaded_shape_ver = 1
    if cache_path.exists():
        try:
            with np.load(cache_path, allow_pickle=False) as d:
                stored = str(d.get("key_v2", d.get("key", "")))
                if stored == cache_key:
                    if "shape_ver" in d:
                        sv = np.asarray(d["shape_ver"])
                        loaded_shape_ver = int(sv.flat[0]) if sv.size == 1 else 1
                    m = {k: np.array(d[k]) for k in _ARRAYS if k in d}
            if m is not None:
                if any(k not in m for k in _ARRAYS if k not in _OPTIONAL) or not _cache_arrays_ok(m, n):
                    log("auto_ivtc: measurement cache incomplete or invalid, measuring again")
                    m = None
                else:
                    log(f"auto_ivtc: loaded measurement cache ({cache_path.name})")
        except Exception:
            m = None

    def _run_secondary(m_dict: dict[str, np.ndarray], is_cached: bool) -> bool:
        added = False
        if is_cached and "shape" in m_dict and loaded_shape_ver < _SHAPE_VER and SHAPE_MAX > 0:
            # Upgrade cached shape values with dual-parity motion mask
            sh = m_dict["shape"]
            recheck = [i for i in range(n - 1) if np.isfinite(sh[i])]
            if recheck:
                log(f"auto_ivtc: upgrading {len(recheck)} cached small-area combing score(s) to dual-parity v3...")
                new_sh = measure_small_combing(src, tff, recheck)
                ok_sh = np.isfinite(new_sh); sh[ok_sh] = new_sh[ok_sh]
                added = True
        if pre_softpair is not None and m_dict.get("softpair") is None and len(pre_softpair) == n:
            m_dict["softpair"] = pre_softpair
            added = True
        elif SOFT_PULLDOWN and coded is not None and m_dict.get("softpair") is None and coded.num_frames < n_full:
            log(f"auto_ivtc: reading RepeatField flags of {coded.num_frames} stored frames...")
            sp = soft_pulldown_pairs(coded, src.num_frames, first, n_full, m_dict.get("order"), tff_clip=tff)
            if len(sp) == n:
                m_dict["softpair"] = sp
                added = True
        if effective_rate not in ("pal_25", "keep30"):
            added = _check_dotcrawl(src, tff, m_dict) or added
        added = _check_chroma(src, tff, m_dict) or added
        added = _check_decision_tcomb(src, tff, m_dict, effective_rate=effective_rate) or added
        added = _check_planned_weaves(src, tff, m_dict, effective_rate=effective_rate) or added
        if _check_left_pair_switch(src, tff, m_dict, effective_rate=effective_rate):
            added = True
            _check_planned_weaves(src, tff, m_dict, effective_rate=effective_rate)
        added = _check_look_switch(src, tff, m_dict, effective_rate=effective_rate) or added
        added = _check_decision_tcomb(src, tff, m_dict, effective_rate=effective_rate) or added
        return added

    if m is not None:
        if _run_secondary(m, is_cached=True):
            _save_cache(cache_path, cache_key, m)
        return m

    log(f"auto_ivtc: measuring {n} fields (one-time, cached to {cache_path.name})...")
    m = measure(src, tff, flags)
    _run_secondary(m, is_cached=False)
    _save_cache(cache_path, cache_key, m)
    return m


def final_check(decisions: list[dict], n: int, effective_rate: str = "24") -> dict[str, Any]:
    live = [d for d in decisions if d["kind"] != "drop"]
    probs = []
    def fl(d):
        return (d["field"], d["field"] + 1) if d["kind"] in ("weave", "unblend") else (d["field"],)
    for k, d in enumerate(live):
        if not all(0 <= f < n for f in fl(d)):
            probs.append(f"output {k}: field outside clip {fl(d)}")
        if k:
            p = live[k - 1]
            if set(fl(p)) & set(fl(d)) and not (p.get("held") and fl(p) == fl(d)):
                probs.append(f"output {k - 1}/{k}: same field shown twice {fl(p)} {fl(d)}")
            if min(fl(d)) < min(fl(p)) and not p.get("held"):
                probs.append(f"output {k}: goes back in time ({fl(p)} -> {fl(d)})")
    expect = (n / 2.5) if effective_rate == "24" else (n / 2.0)
    drift = len(live) - expect
    if effective_rate == "24" and abs(drift) > SYNC_MAX + 1.0:
        probs.append(f"frame count {len(live)} vs {expect:.1f} expected ({drift:+.1f} frames = {drift / 23.976:+.2f} s)")
    peak = (0.0, 0.0, 0, 0)
    if effective_rate == "24" and live:
        dev = np.arange(len(live)) - np.array([d["first"] for d in live]) / 2.5
        lo, hi = int(dev.argmin()), int(dev.argmax())
        peak = (float(dev[lo]), float(dev[hi]), lo, hi)
        for v, k in ((dev[hi], hi), (dev[lo], lo)):
            if abs(v) > SYNC_MAX + SYNC_PEAK_EXTRA:
                probs.append(f"output {k}: picture {'late' if v > 0 else 'early'} by {abs(v):.1f} frames "
                             f"({abs(v) / 23.976 * 1000:.0f} ms)")
    res = dict(frames=len(live), expected=round(expect, 1), problems=len(probs),
               sync_min=round(peak[0], 1), sync_max=round(peak[1], 1))
    _RUN["final_check"] = res
    if probs:
        log(f"auto_ivtc: FINAL CHECK: {len(probs)} problem(s):\n  " + "\n  ".join(probs[:20]))
    else:
        sync_txt = f"; sync within {peak[0]:+.1f}..{peak[1]:+.1f} frames" if effective_rate == "24" else ""
        log(f"auto_ivtc: final check passed ({len(live)} frames, {expect:.1f} expected; no duplicate fields{sync_txt})")
    return res
