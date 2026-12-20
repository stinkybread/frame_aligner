"""
In-process video decoding, probing, border detection, deinterlacing, HDR tone-mapping,
and sliding-window frame buffering built directly on PyAV (zero external CLI tools).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Deque, Iterator, List, Optional, Tuple

import av
import cv2
import numpy as np

from .config import PreprocessConfig
from .utils import Rect, even_clamp


# ============================================================================
# VIDEO METADATA & PROBING
# ============================================================================

@dataclass
class VideoInfo:
    path: str
    width: int
    height: int
    duration: float
    fps: float
    frame_count: int
    codec: str
    pix_fmt: str
    sar: float = 1.0
    is_hdr: bool = False
    is_interlaced: bool = False
    color_primaries: Optional[str] = None
    color_trc: Optional[str] = None
    audio_streams: int = 0

    @property
    def aspect(self) -> float:
        return (self.width / self.height) if self.height > 0 else 0.0

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "width": self.width,
            "height": self.height,
            "duration": round(self.duration, 3),
            "fps": round(self.fps, 4),
            "frame_count": self.frame_count,
            "codec": self.codec,
            "pix_fmt": self.pix_fmt,
            "sar": round(self.sar, 4),
            "is_hdr": self.is_hdr,
            "is_interlaced": self.is_interlaced,
            "color_primaries": self.color_primaries,
            "color_trc": self.color_trc,
            "audio_streams": self.audio_streams,
        }


def _detect_combing_luma(y: np.ndarray) -> float:
    """
    Pure NumPy interlacing comb metric on a single luma plane.
    Compares vertical odd-even row oscillation against 2-row smooth difference.
    High ratio (> 1.45 on textured areas) indicates interlaced combing.
    """
    if y.shape[0] < 64 or y.shape[1] < 64:
        return 0.0
    yf = y.astype(np.float32)
    # 1-row diff vs 2-row diff (combing makes adjacent lines diverge while same-field lines agree)
    d1 = np.abs(yf[1:-1] - 0.5 * (yf[:-2] + yf[2:]))
    d2 = np.abs(yf[2:] - yf[:-2])
    # Focus on moving/textured areas where signal exists
    mask = (d1 > 8.0) | (d2 > 8.0)
    if mask.mean() < 0.01:
        return 0.0
    return float(d1[mask].mean() / (d2[mask].mean() + 1e-6))


def probe_video(path: str | Path, check_interlacing: bool = True) -> VideoInfo:
    """Probe video stream metadata and optionally check interlacing in-process."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Video not found: {p}")

    with av.open(str(p)) as container:
        if not container.streams.video:
            raise ValueError(f"No video stream in {p}")
        stream = container.streams.video[0]
        cctx = stream.codec_context
        cctx.thread_type = "AUTO"

        # FPS
        rate = stream.average_rate or stream.guessed_rate or stream.base_rate
        fps = float(rate) if rate and float(rate) > 0 else 23.976

        # Duration
        if container.duration is not None and container.duration > 0:
            duration = float(container.duration) / float(av.time_base)
        elif stream.duration is not None and stream.time_base is not None:
            duration = float(stream.duration * stream.time_base)
        else:
            duration = 0.0

        frame_count = int(stream.frames) if stream.frames and stream.frames > 0 else int(round(duration * fps))
        sar = float(stream.sample_aspect_ratio) if stream.sample_aspect_ratio else 1.0

        # HDR check via color_trc (16 = smpte2084/PQ, 18 = arib-std-b67/HLG)
        trc_val = getattr(cctx, "color_trc", None)
        trc_name = str(trc_val) if trc_val is not None else ""
        prim_val = getattr(cctx, "color_primaries", None)
        prim_name = str(prim_val) if prim_val is not None else ""
        is_hdr = (
            trc_val in (16, 18)
            or "2084" in trc_name.lower()
            or "b67" in trc_name.lower()
            or "pq" in trc_name.lower()
            or "hlg" in trc_name.lower()
        )

        # Interlacing check: check frame.interlaced_frame + comb metric on ~6 probe frames
        is_interlaced = False
        if check_interlacing and duration > 0:
            tb = float(stream.time_base)
            interlaced_flags = 0
            comb_scores = []
            checked = 0
            for frac in (0.12, 0.28, 0.44, 0.60, 0.76):
                target = duration * frac
                try:
                    container.seek(int(target / tb), stream=stream, backward=True, any_frame=False)
                    for frame in container.decode(stream):
                        checked += 1
                        if getattr(frame, "interlaced_frame", False):
                            interlaced_flags += 1
                        y = extract_luma_plane(frame)
                        sc = _detect_combing_luma(y)
                        if sc > 0:
                            comb_scores.append(sc)
                        break
                except Exception:
                    continue
            if checked > 0 and interlaced_flags / checked >= 0.4:
                is_interlaced = True
            elif comb_scores and float(np.median(comb_scores)) > 1.35:
                is_interlaced = True

        return VideoInfo(
            path=str(p),
            width=int(cctx.width),
            height=int(cctx.height),
            duration=duration,
            fps=fps,
            frame_count=frame_count,
            codec=str(cctx.name or ""),
            pix_fmt=str(cctx.pix_fmt or ""),
            sar=sar,
            is_hdr=is_hdr,
            is_interlaced=is_interlaced,
            color_primaries=prim_name,
            color_trc=trc_name,
            audio_streams=len(container.streams.audio),
        )


# ============================================================================
# FAST FRAME PLANE & COLOR EXTRACTION
# ============================================================================

def extract_luma_plane(frame: av.VideoFrame) -> np.ndarray:
    """
    Zero-copy (or 10-bit normalized) extraction of the Y luma plane as uint8 (H, W).
    ~10x faster than full YUV->BGR conversion when scanning/syncing.
    """
    fmt = frame.format.name
    if fmt.startswith(("yuv", "nv12", "nv21", "gray")):
        plane = frame.planes[0]
        h, w = frame.height, frame.width
        buf = np.frombuffer(plane, dtype=np.uint8)
        if "10" in fmt or "12" in fmt or "16" in fmt:
            # 16-bit little-endian luma plane -> scale down to 8-bit
            arr16 = np.frombuffer(plane, dtype=np.uint16).reshape(h, plane.line_size // 2)[:, :w]
            shift = 2 if "10" in fmt else (4 if "12" in fmt else 8)
            return np.clip(arr16 >> shift, 0, 255).astype(np.uint8)
        return buf.reshape(h, plane.line_size)[:, :w].copy()
    bgr = frame.to_ndarray(format="bgr24")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def _hable_tonemap_rgb_float(rgb: np.ndarray) -> np.ndarray:
    """Vectorized Uncharted-2 / Hable filmic tone mapping for HDR linear RGB -> SDR [0,1]."""
    def _hable(x):
        A, B, C, D, E, F = 0.15, 0.50, 0.10, 0.20, 0.02, 0.30
        return ((x * (A * x + C * B) + D * E) / (x * (A * x + B) + D * F)) - E / F

    # PQ (ST 2084) EOTF approximation to linear light (normalized to 100 nits)
    m1 = 2610.0 / 16384.0
    m2 = 2523.0 / 32.0
    c1 = 3424.0 / 4096.0
    c2 = 2413.0 / 128.0
    c3 = 2392.0 / 128.0
    p = np.power(np.clip(rgb, 0.0, 1.0), 1.0 / m2)
    linear = np.power(np.maximum(p - c1, 0.0) / np.maximum(c2 - c3 * p, 1e-6), 1.0 / m1) * 100.0
    mapped = _hable(linear * 2.0) / _hable(11.2)
    # Rec.709 OETF gamma
    sdr = np.where(mapped < 0.018, 4.5 * mapped, 1.099 * np.power(np.maximum(mapped, 0.0), 0.45) - 0.099)
    return np.clip(sdr, 0.0, 1.0)


def frame_to_bgr(frame: av.VideoFrame, chroma_lanczos: bool = True, tonemap_hdr: bool = False) -> np.ndarray:
    """Convert an av.VideoFrame to uint8 BGR with high-quality chroma upsampling."""
    if tonemap_hdr:
        try:
            rgb16 = frame.to_ndarray(format="rgb48le")
            rgb_f = rgb16.astype(np.float32) / 65535.0
            sdr = _hable_tonemap_rgb_float(rgb_f)
            bgr = (sdr[:, :, ::-1] * 255.0 + 0.5).astype(np.uint8)
            return np.ascontiguousarray(bgr)
        except Exception:
            pass

    if chroma_lanczos:
        try:
            # High-quality Lanczos chroma upsampling via libswscale in-process
            reformatted = frame.reformat(format="bgr24", interpolation="LANCZOS")
            return reformatted.to_ndarray(format="bgr24")
        except Exception:
            pass
    return frame.to_ndarray(format="bgr24")


# ============================================================================
# UNIFIED FRAME TRANSFORM (PRE-CROP -> LR RESIZE -> MUTUAL-FOV POST-CROP)
# ============================================================================

_INTERP_MAP = {
    "bilinear": cv2.INTER_LINEAR,
    "bicubic": cv2.INTER_CUBIC,
    "lanczos": cv2.INTER_LANCZOS4,
    "area": cv2.INTER_AREA,
}


@dataclass
class FrameTransform:
    """
    Deterministic transform chain applied identically across sync, sampling, and alignment:
      1. pre_crop (native border crop — ALWAYS before LR resize!)
      2. resize_wh (optional LR aspect/dimension normalization)
      3. post_crop (mutual-FOV spatial alignment crop)
    """
    pre_crop: Optional[Rect] = None
    resize_wh: Optional[Tuple[int, int]] = None
    resize_interp: int = cv2.INTER_LINEAR
    post_crop: Optional[Rect] = None
    chroma_lanczos: bool = True
    tonemap_hdr: bool = False
    deinterlace: bool = False
    deinterlace_filter: str = "bwdif"

    def output_size(self, native_w: int, native_h: int) -> Tuple[int, int]:
        if self.post_crop is not None:
            return self.post_crop.width, self.post_crop.height
        if self.resize_wh is not None:
            return self.resize_wh
        if self.pre_crop is not None:
            return self.pre_crop.width, self.pre_crop.height
        return native_w, native_h

    def apply(self, img: np.ndarray) -> np.ndarray:
        out = img
        if self.pre_crop is not None:
            out = self.pre_crop.crop(out)
        if self.resize_wh is not None and (out.shape[1], out.shape[0]) != self.resize_wh:
            out = cv2.resize(out, self.resize_wh, interpolation=self.resize_interp)
        if self.post_crop is not None:
            out = self.post_crop.crop(out)
        return out

    def without_post_crop(self) -> "FrameTransform":
        return FrameTransform(
            pre_crop=self.pre_crop,
            resize_wh=self.resize_wh,
            resize_interp=self.resize_interp,
            post_crop=None,
            chroma_lanczos=self.chroma_lanczos,
            tonemap_hdr=self.tonemap_hdr,
            deinterlace=self.deinterlace,
            deinterlace_filter=self.deinterlace_filter,
        )


def compute_lr_resize_wh(info: VideoInfo, pre_crop: Optional[Rect], cfg: PreprocessConfig) -> Optional[Tuple[int, int]]:
    """Compute target (width, height) for LR resize after border pre-crop."""
    if cfg.lr_resize_mode == "none":
        return None
    w = pre_crop.width if pre_crop else info.width
    h = pre_crop.height if pre_crop else info.height
    if cfg.lr_resize_mode == "dimensions":
        return (int(cfg.lr_resize_width), int(cfg.lr_resize_height))
    if cfg.lr_resize_mode == "aspect_ratio":
        try:
            aw, ah = (int(x) for x in cfg.lr_resize_aspect.split(":"))
            if cfg.lr_resize_aspect_base == "height":
                tw = int(h * aw / ah / 2) * 2
                return (max(2, tw), h)
            th = int(w * ah / aw / 2) * 2
            return (w, max(2, th))
        except Exception:
            return None
    if cfg.lr_resize_mode == "width_only":
        tw = int(cfg.lr_resize_width)
        th = int(round(h * tw / max(1, w)))
        th -= th % 2
        return (tw, max(2, th))
    return None


def build_transform(
    info: VideoInfo,
    side: str,
    cfg: PreprocessConfig,
    pre_crop: Optional[Rect] = None,
    post_crop: Optional[Rect] = None,
) -> FrameTransform:
    """Build unified FrameTransform for 'lr' or 'hr'."""
    deint = False
    if cfg.deinterlace_mode == "both" or cfg.deinterlace_mode == side:
        deint = True
    elif cfg.deinterlace_mode == "auto" and info.is_interlaced:
        deint = True

    tonemap = False
    if info.is_hdr and cfg.hdr_tonemap_mode != "none":
        if cfg.hdr_tonemap_mode in ("auto", "both", side):
            tonemap = True

    resize_wh = compute_lr_resize_wh(info, pre_crop, cfg) if side == "lr" else None
    interp = _INTERP_MAP.get(cfg.lr_resize_scaler, cv2.INTER_LINEAR)

    return FrameTransform(
        pre_crop=pre_crop,
        resize_wh=resize_wh,
        resize_interp=interp,
        post_crop=post_crop,
        chroma_lanczos=cfg.chroma_upsample_lanczos,
        tonemap_hdr=tonemap,
        deinterlace=deint,
        deinterlace_filter=cfg.deinterlace_filter,
    )


# ============================================================================
# IN-PROCESS DEINTERLACE FILTER GRAPH (PyAV libavfilter)
# ============================================================================

class DeinterlaceGraph:
    """Stateful in-process libavfilter bwdif/yadif graph (zero external CLI)."""

    def __init__(self, stream: av.video.stream.VideoStream, filter_name: str = "bwdif"):
        self.graph = av.filter.Graph()
        buf = self.graph.add_buffer(template=stream)
        fspec = "mode=send_frame:parity=auto"
        flt = self.graph.add(filter_name, fspec)
        sink = self.graph.add("buffersink")
        buf.link_to(flt)
        flt.link_to(sink)
        self.graph.configure()
        self._buf = buf
        self._sink = sink

    def push_pull(self, frame: av.VideoFrame) -> List[av.VideoFrame]:
        self._buf.push(frame)
        out = []
        while True:
            try:
                out.append(self._sink.pull())
            except (av.BlockingIOError, av.EOFError):
                break
        return out


# ============================================================================
# FAST IN-PROCESS BORDER DETECTION (~0.5s PER VIDEO)
# ============================================================================

def probe_borders(
    info: VideoInfo,
    cfg: PreprocessConfig,
    start_sec: Optional[float] = None,
    end_sec: Optional[float] = None,
) -> Optional[Rect]:
    """
    Detect black (and optionally white) letterbox/pillarbox borders by sparsely
    sampling keyframes in-process. Returns native-pixel Rect or None if full-frame.
    """
    if not (cfg.crop_black_borders or cfg.crop_white_borders):
        return None
    if info.duration <= 0:
        return None

    t0 = start_sec if start_sec is not None else info.duration * 0.05
    t1 = end_sec if end_sec is not None else info.duration * 0.95
    if t1 <= t0:
        t0, t1 = 0.0, info.duration

    n = max(4, cfg.border_probe_samples)
    timestamps = np.linspace(t0, t1, n)
    bounds: List[Rect] = []

    with av.open(info.path) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_type = "AUTO"
        tb = float(stream.time_base)

        for target in timestamps:
            try:
                container.seek(int(target / tb), stream=stream, backward=True, any_frame=False)
                for frame in container.decode(stream):
                    y = extract_luma_plane(frame)
                    mask = np.ones(y.shape, dtype=bool)
                    if cfg.crop_black_borders:
                        mask &= y > cfg.black_threshold
                    if cfg.crop_white_borders:
                        mask &= y < cfg.white_threshold
                    rows = np.any(mask, axis=1)
                    cols = np.any(mask, axis=0)
                    if rows.any() and cols.any():
                        top, bot = np.where(rows)[0][[0, -1]]
                        left, right = np.where(cols)[0][[0, -1]]
                        bounds.append(Rect(int(left), int(top), int(right + 1), int(bot + 1)))
                    break
            except Exception:
                continue

    if len(bounds) < 2:
        return None

    rect = even_clamp(
        float(np.percentile([b.left for b in bounds], 75)),
        float(np.percentile([b.top for b in bounds], 75)),
        float(np.percentile([b.right for b in bounds], 25)),
        float(np.percentile([b.bottom for b in bounds], 25)),
        info.width,
        info.height,
    )
    if rect.width < cfg.min_content_dim or rect.height < cfg.min_content_dim:
        return None
    if rect.left == 0 and rect.top == 0 and rect.right >= info.width and rect.bottom >= info.height:
        return None
    return rect


# ============================================================================
# FAST FRAME GRABBER & SLIDING-WINDOW RAM READER
# ============================================================================

def grab_frame_at(
    path: str,
    t_sec: float,
    transform: Optional[FrameTransform] = None,
    luma_only: bool = False,
) -> Tuple[Optional[float], Optional[np.ndarray]]:
    """Seek and grab the frame whose PTS is closest to `t_sec`."""
    with av.open(path) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_type = "AUTO"
        tb = float(stream.time_base)
        container.seek(int(max(0.0, t_sec - 0.1) / tb), stream=stream, backward=True, any_frame=False)
        best_frame = None
        best_ft = None
        best_diff = float("inf")
        for frame in container.decode(stream):
            if frame.pts is None:
                continue
            ft = float(frame.pts * tb)
            diff = abs(ft - t_sec)
            if diff < best_diff:
                best_diff = diff
                best_ft = ft
                best_frame = frame
            elif ft > t_sec + 0.05 and best_frame is not None:
                break
        if best_frame is not None:
            arr = (
                extract_luma_plane(best_frame)
                if luma_only
                else frame_to_bgr(
                    best_frame,
                    chroma_lanczos=transform.chroma_lanczos if transform else True,
                    tonemap_hdr=transform.tonemap_hdr if transform else False,
                )
            )
            if transform is not None:
                arr = transform.apply(arr)
            return best_ft, arr
    return None, None


class BufferedFrame:
    """Lightweight decoded frame stored in RAM ring buffer (lazy BGR conversion)."""
    __slots__ = ("pts", "luma", "_av_frame", "_transform", "_bgr_cache")

    def __init__(self, pts: float, luma: np.ndarray, av_frame: av.VideoFrame, transform: FrameTransform):
        self.pts = pts
        self.luma = luma
        self._av_frame = av_frame
        self._transform = transform
        self._bgr_cache: Optional[np.ndarray] = None

    def get_bgr(self) -> np.ndarray:
        if self._bgr_cache is None:
            bgr = frame_to_bgr(
                self._av_frame,
                chroma_lanczos=self._transform.chroma_lanczos,
                tonemap_hdr=self._transform.tonemap_hdr,
            )
            self._bgr_cache = self._transform.apply(bgr)
        return self._bgr_cache


class SlidingVideoReader:
    """
    Keeps a PyAV decoder open with a sliding RAM buffer of decoded frames.
    Consecutive queries within nearby timestamps reuse already-decoded frames
    without re-seeking or re-decoding the same GOPs.
    """

    def __init__(self, path: str, transform: FrameTransform, max_buffer_sec: float = 12.0):
        self.path = path
        self.transform = transform
        self.max_buffer_sec = max_buffer_sec
        self._container = av.open(path)
        self._stream = self._container.streams.video[0]
        self._stream.codec_context.thread_type = "AUTO"
        self._tb = float(self._stream.time_base)
        self._deint: Optional[DeinterlaceGraph] = None
        if transform.deinterlace:
            try:
                self._deint = DeinterlaceGraph(self._stream, transform.deinterlace_filter)
            except Exception:
                self._deint = None
        self._iter: Optional[Iterator[av.VideoFrame]] = None
        self._buf: Deque[BufferedFrame] = deque()
        self._eof = False

    def close(self) -> None:
        self._buf.clear()
        try:
            self._container.close()
        except Exception:
            pass

    def __enter__(self) -> "SlidingVideoReader":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def _seek_to(self, t_sec: float) -> None:
        self._buf.clear()
        self._eof = False
        if self.transform.deinterlace:
            try:
                self._deint = DeinterlaceGraph(self._stream, self.transform.deinterlace_filter)
            except Exception:
                self._deint = None
        self._container.seek(int(max(0.0, t_sec) / self._tb), stream=self._stream, backward=True, any_frame=False)
        self._iter = iter(self._container.decode(self._stream))

    def _decode_until(self, t_end: float) -> None:
        if self._iter is None:
            self._seek_to(0.0)
        while not self._eof:
            if self._buf and self._buf[-1].pts >= t_end:
                break
            try:
                raw_frame = next(self._iter)
            except (StopIteration, av.EOFError):
                self._eof = True
                break
            except Exception:
                self._eof = True
                break

            frames = self._deint.push_pull(raw_frame) if self._deint is not None else [raw_frame]
            for f in frames:
                if f.pts is None:
                    continue
                pts = float(f.pts * self._tb)
                y = self.transform.apply(extract_luma_plane(f))
                self._buf.append(BufferedFrame(pts, y, f, self.transform))

            # Evict frames older than max_buffer_sec behind tail
            if self._buf:
                cutoff = self._buf[-1].pts - self.max_buffer_sec
                while len(self._buf) > 1 and self._buf[0].pts < cutoff:
                    self._buf.popleft()

    def get_window(self, t_center: float, half_window: float) -> List[BufferedFrame]:
        """Return all decoded frames in [t_center - half_window, t_center + half_window]."""
        t_lo = max(0.0, t_center - half_window)
        t_hi = t_center + half_window

        need_seek = False
        if not self._buf:
            need_seek = True
        elif t_lo < self._buf[0].pts - 0.08:
            # Requested window starts before our buffer -> seek backward
            need_seek = True
        elif t_lo > self._buf[-1].pts + 6.0:
            # Large jump forward -> cheaper to seek than decode > 6s of 1080p
            need_seek = True

        if need_seek:
            self._seek_to(max(0.0, t_lo - 0.15))

        self._decode_until(t_hi + 0.08)
        return [bf for bf in self._buf if t_lo - 0.04 <= bf.pts <= t_hi + 0.04]
