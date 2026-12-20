"""
Fixed distortion of a tape or disc transfer.

Analog players and capture cards can stretch part of every line the same way, usually just after
the line starts, so one side of the picture doesn't fit however well the rest does. A single frame
can't prove that (the same shift could be a different drawing), but the same shift at the same
place in dozens of unrelated frames can.

`measure` finds it once per video. `align_pair` then uses it for every frame: HR is bent to
follow the tape in the same step that resizes it, and LR stays as it is.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional, Tuple

import cv2
import numpy as np

GRID_X = 12  # LR pixels between columns of the measured grid
GRID_Y = 48
WIN_W, WIN_H = 32, 48
REACH_X, REACH_Y = 18, 8
MIN_FRAMES = 10        # fewer frames with usable detail: no correction
WORTH_PX = 1.0         # the picture is only touched if the shift is at least this much...
WORTH_AREA = 0.04      # ...over at least this part of it


@dataclass
class Distortion:
    """`dx`, `dy`: how far each LR pixel sits from where it would be on an undistorted picture (LR pixels)."""
    width: int
    height: int
    dx: np.ndarray  # rows x cols
    dy: np.ndarray
    frames: int = 0

    def to_dict(self) -> dict:
        return {
            "width": self.width, "height": self.height, "frames": self.frames, "largest_px": round(self.largest, 2),
            "dx": np.round(self.dx, 3).tolist(), "dy": np.round(self.dy, 3).tolist(),
        }

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> Optional["Distortion"]:
        if not d or not d.get("dx"):
            return None
        return cls(int(d["width"]), int(d["height"]), np.float32(d["dx"]), np.float32(d["dy"]), int(d.get("frames", 0)))

    @property
    def largest(self) -> float:
        return float(np.hypot(self.dx, self.dy).max())

    def field(self, w: int, h: int) -> Tuple[np.ndarray, np.ndarray]:
        """Full-size (dx, dy) for an LR picture of this size."""
        rows, cols = self.dx.shape
        mx = np.tile(np.linspace(0, cols - 1, w, dtype=np.float32), (h, 1))
        my = np.tile(np.linspace(0, rows - 1, h, dtype=np.float32)[:, None], (1, w))
        kx, ky = w / self.width, h / self.height
        return (
            cv2.remap(self.dx, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) * kx,
            cv2.remap(self.dy, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) * ky,
        )

    def straighten(self, lr: np.ndarray) -> np.ndarray:
        """LR without the distortion. Only for measuring: the dataset keeps the original LR."""
        h, w = lr.shape[:2]
        ix, iy = self.inverse(w, h)
        return cv2.remap(lr, ix, iy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    def inverse(self, w: int, h: int) -> Tuple[np.ndarray, np.ndarray]:
        """For each undistorted position, where to find it in LR."""
        fx, fy = self.field(w, h)
        gx, gy = _grid(w, h)
        x, y = gx.copy(), gy.copy()
        for _ in range(12):
            x = gx - cv2.remap(fx, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            y = gy - cv2.remap(fy, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return x, y


def _grid(w: int, h: int) -> Tuple[np.ndarray, np.ndarray]:
    x, y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    return x, y


def _peak(m: np.ndarray, i: int, n: int) -> float:
    """Sub-pixel position of a maximum along one line of scores."""
    if not 0 < i < n - 1:
        return float(i)
    a, b, c = float(m[i - 1]), float(m[i]), float(m[i + 1])
    d = a - 2 * b + c
    return i + (0.5 * (a - c) / d if d < -1e-9 else 0.0)


def local_shifts(lr: np.ndarray, hr: np.ndarray) -> np.ndarray:
    """
    Where small windows of LR sit in HR (both grayscale, LR size, already fitted as a whole).
    Rows of (x, y, dx, dy, how much better it fits there than in place), only for windows with clear detail in both directions and a sharp match.
    """
    h, w = lr.shape
    a, b = cv2.GaussianBlur(lr, (0, 0), 0.8), cv2.GaussianBlur(hr, (0, 0), 0.8)
    gx, gy = cv2.Sobel(a, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(a, cv2.CV_32F, 0, 1) / 8
    ixx, iyy, ixy = cv2.integral(gx * gx), cv2.integral(gy * gy), cv2.integral(gx * gy)
    pad = cv2.copyMakeBorder(b, REACH_Y, REACH_Y, REACH_X, REACH_X, cv2.BORDER_CONSTANT, value=float(b.mean()))
    out = []
    for y in range(4, h - WIN_H - 3, GRID_Y // 2):
        for x in range(2, w - WIN_W - 1, GRID_X):
            s = [float(i[y + WIN_H, x + WIN_W] - i[y, x + WIN_W] - i[y + WIN_H, x] + i[y, x]) / (WIN_W * WIN_H) for i in (ixx, iyy, ixy)]
            weakest = (s[0] + s[1]) / 2 - np.sqrt(((s[0] - s[1]) / 2) ** 2 + s[2] ** 2)
            if weakest < 2.0:
                continue  # flat, or a single straight line: the shift along it can't be seen
            m = cv2.matchTemplate(pad[y:y + WIN_H + 2 * REACH_Y, x:x + WIN_W + 2 * REACH_X], a[y:y + WIN_H, x:x + WIN_W], cv2.TM_CCOEFF_NORMED)
            _, v, _, (px, py) = cv2.minMaxLoc(m)
            if v < 0.88 or not 0 < px < m.shape[1] - 1 or not 0 < py < m.shape[0] - 1:
                continue
            out.append((x + WIN_W / 2, y + WIN_H / 2, _peak(m[py], px, m.shape[1]) - REACH_X, _peak(m[:, px], py, m.shape[0]) - REACH_Y, v - m[REACH_Y, REACH_X]))
    return np.array(out, np.float64).reshape(-1, 5)


def _remove_frame_fit(s: np.ndarray, w: int, h: int) -> Optional[np.ndarray]:
    """Take out what a shift, resize or tilt of the whole frame explains, trusting the majority of windows."""
    if len(s) < 25:
        return None
    A = np.column_stack([np.ones(len(s)), s[:, 0] / w - 0.5, s[:, 1] / h - 0.5])
    weight = np.ones(len(s))
    for _ in range(25):
        sol, *_ = np.linalg.lstsq(A * weight[:, None], s[:, 2:4] * weight[:, None], rcond=None)
        r = s[:, 2:4] - A @ sol
        weight = 1.0 / (1.0 + (np.hypot(r[:, 0], r[:, 1]) / 0.4) ** 2)  # windows that don't fit hardly count
    if np.mean(np.hypot(r[:, 0], r[:, 1]) < 0.8) < 0.5:
        return None  # no majority: not the same drawing, or too much going on
    return np.column_stack([s[:, :2], r])


def combine(samples: List[np.ndarray], w: int, h: int) -> Tuple[Optional[Distortion], dict]:
    """The shift that the frames agree on at each place. None if there is none worth correcting."""
    cols, rows = int(np.ceil(w / GRID_X)) + 1, max(2, int(round(h / GRID_Y)) + 1)
    xs, ys = np.linspace(0, w - 1, cols), np.linspace(0, h - 1, rows)
    val, conf = np.zeros((2, rows, cols)), np.zeros((rows, cols))
    all_s = np.concatenate([np.column_stack([s, np.full(len(s), i)]) for i, s in enumerate(samples)]) if samples else np.zeros((0, 5))
    for c, x in enumerate(xs):
        near = all_s[np.abs(all_s[:, 0] - x) <= GRID_X * 0.75]
        for r, y in enumerate(ys):
            cell = near[np.abs(near[:, 1] - y) <= GRID_Y * 0.8]
            if not len(cell):
                continue
            # One vote per frame, so a long still scene doesn't decide alone
            votes = np.array([np.median(cell[cell[:, 4] == f, 2:4], axis=0) for f in np.unique(cell[:, 4])])
            if len(votes) < 4:
                continue
            mid = np.median(votes, axis=0)
            agree = np.mean(np.hypot(*(votes - mid).T) < 0.75 + 0.25 * np.hypot(*mid))
            val[:, r, c] = mid
            conf[r, c] = min(len(votes), 20) / 20 * max(0.0, agree - 0.4) / 0.6

    info = {"frames": len(samples), "covered": round(float((conf > 0).mean()), 2)}
    if len(samples) < MIN_FRAMES or (conf > 0).mean() < 0.4:
        return None, info

    # Fill gaps and even out noise: neighbours down a column share more than neighbours along a line
    f = np.stack([_fill(val[k], conf) for k in (0, 1)])
    d = Distortion(w, h, np.float32(f[0]), np.float32(f[1]), len(samples))
    info["largest_px"] = round(d.largest, 2)
    return (d if np.mean(np.hypot(d.dx, d.dy) >= WORTH_PX) >= WORTH_AREA else None), info


def _fill(v: np.ndarray, conf: np.ndarray) -> np.ndarray:
    """Smoothest grid through the measured values (second differences kept small), extended in a straight line."""
    rows, cols = v.shape
    n = rows * cols
    idx = np.arange(n).reshape(rows, cols)
    eq, rhs = [np.sqrt(conf.ravel())[:, None] * np.eye(n)], [np.sqrt(conf.ravel()) * v.ravel()]

    def smooth(i, j, k, strength):
        m = np.zeros((len(i), n))
        m[np.arange(len(i)), i], m[np.arange(len(i)), j], m[np.arange(len(i)), k] = strength, -2 * strength, strength
        eq.append(m)
        rhs.append(np.zeros(len(i)))
    smooth(idx[:, :-2].ravel(), idx[:, 1:-1].ravel(), idx[:, 2:].ravel(), 0.35)
    if rows > 2:
        smooth(idx[:-2].ravel(), idx[1:-1].ravel(), idx[2:].ravel(), 0.6)
    eq.append(1e-3 * np.eye(n))
    rhs.append(np.zeros(n))
    return np.linalg.lstsq(np.concatenate(eq), np.concatenate(rhs), rcond=None)[0].reshape(rows, cols)


def measure(
    pairs: Iterable[Tuple[np.ndarray, np.ndarray]],
    fit: Callable[[np.ndarray, np.ndarray], Optional[np.ndarray]],
) -> Tuple[Optional[Distortion], dict]:
    """
    Find the distortion shared by many LR/HR frames of one video.

    `fit(hr, lr)` returns the 2x3 matrix that places HR on LR as a whole. Measured twice: the
    first result straightens LR, so the second one starts from better whole-frame fits.
    """
    frames = list(pairs)
    found: Optional[Distortion] = None
    info: dict = {"frames": 0}
    for _ in range(2):
        samples, size = [], None
        for lr, hr in frames:
            h, w = lr.shape[:2]
            size = size or (w, h)
            if (w, h) != size:
                continue
            ref = found.straighten(lr) if found else lr
            m = fit(hr, ref)
            if m is None:
                continue
            placed = cv2.warpAffine(cv2.GaussianBlur(hr, (0, 0), 0.7), m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            s = local_shifts(_gray(lr), _gray(placed))
            s = _remove_frame_fit(s, w, h)
            if s is not None:
                samples.append(s)
        if size is None:
            return None, info
        found, info = combine(samples, *size)
        if found is None:
            break
    return found, info


def _gray(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
