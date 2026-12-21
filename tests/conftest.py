"""Shared pieces: small generated videos and projects, so the tests need no files of yours."""

import os
import sys
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from framealigner import workspace  # noqa: E402
from framealigner.config import PipelineConfig, VideoPairSpec  # noqa: E402
from framealigner.utils import imwrite_image, write_json  # noqa: E402
from framealigner.workspace import ProjectWorkspace  # noqa: E402


def picture(w=960, h=720, seed=1):
    """A sharp-edged drawing with a little grain."""
    rng = np.random.default_rng(seed)
    im = np.full((h, w, 3), rng.integers(40, 200, 3), np.uint8)
    for _ in range(70):
        c = tuple(int(x) for x in rng.integers(0, 255, 3))
        x, y, r = int(rng.integers(0, w)), int(rng.integers(0, h)), int(rng.integers(8, max(12, w // 10)))
        if rng.random() < 0.5:
            cv2.circle(im, (x, y), r, c, -1, cv2.LINE_AA)
        else:
            cv2.rectangle(im, (x, y), (x + r, y + r), c, -1)
    return cv2.add(im, rng.integers(0, 7, im.shape, np.uint8))


def write_video(path, frames, fps=24, options=None, setup=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), "w") as out:
        first = next(frames := iter(frames))
        st = out.add_stream("libx264", rate=Fraction(fps).limit_denominator(1001))
        st.height, st.width = first.shape[:2]
        st.pix_fmt = "yuv420p"
        st.options = {"crf": "14", "preset": "ultrafast", "g": "24", **(options or {})}
        if setup:
            setup(st)
        for img in [first, *frames]:
            for packet in st.encode(av.VideoFrame.from_ndarray(img, format="bgr24")):
                out.mux(packet)
        for packet in st.encode():
            out.mux(packet)
    return path


def make_clip(folder, name, seed=1, scenes=10, hold=36):
    """An HR clip and its half-size, slightly regraded LR twin."""
    def frames():
        for s in range(scenes):
            im = picture(seed=100 * seed + s)
            for f in range(hold):
                yield np.roll(im, f, axis=1)

    def small(fr):
        return cv2.convertScaleAbs(cv2.resize(fr, (480, 360), interpolation=cv2.INTER_AREA), alpha=0.9, beta=6)

    write_video(folder / "HR" / f"{name}.mkv", frames())
    write_video(folder / "LR" / f"{name}.mkv", (small(f) for f in frames()))


@pytest.fixture(autouse=True)
def private_registry(tmp_path, monkeypatch):
    """Never touch the real list of recent projects."""
    monkeypatch.setattr(workspace, "_REGISTRY_FILE", tmp_path / "registry.json")
    monkeypatch.setattr(workspace, "DEFAULT_PROJECTS_ROOT", tmp_path / "projects")
    monkeypatch.delenv("FRAMEALIGNER_HOST", raising=False)
    # Nor the real queue
    from framealigner import aicheck as _aicheck, presets as _presets
    from server import jobqueue, remote as _remote
    from server.api import queue
    monkeypatch.setattr(_aicheck, "AI_SETTINGS_FILE", tmp_path / "ai.json")
    monkeypatch.setattr(_presets, "PRESETS_FILE", tmp_path / "presets.json")
    monkeypatch.setattr(_remote, "REMOTE_FILE", tmp_path / "remote.json")
    _remote.remote_manager.load()
    monkeypatch.setattr(jobqueue, "QUEUE_FILE", tmp_path / "queue.json")
    queue.load()


@pytest.fixture(scope="session")
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp("clips")
    make_clip(folder, "ep01", seed=1)
    make_clip(folder, "ep02", seed=2)
    (folder / "LR" / "ep02.mkv").write_bytes(b"not a video")  # one broken file in the batch
    return folder


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from server.api import app
    return TestClient(app, base_url="http://127.0.0.1:8765", raise_server_exceptions=False)


@pytest.fixture
def make_project(tmp_path):
    """A project with ready-made aligned frames."""
    def make(videos=("ep1",), frames=12, scale=2, size=256):
        root = tmp_path / "projects" / "Show"
        ws = ProjectWorkspace(root)
        cfg = PipelineConfig(project_name="Show", pairs=[
            VideoPairSpec(id=f"id_{n}", name=n, lr_path=f"/lr/{n}.mkv", hr_path=f"/hr/{n}.mkv") for n in videos
        ])
        ws.save_config(cfg)
        for k, n in enumerate(videos):
            add_frames(ws, n, frames, scale, size, seed=50 * k)
        return ws, cfg
    return make


def add_frames(ws, name, count, scale=2, size=256, seed=0, status="kept"):
    recs = []
    for i in range(1, count + 1):
        hr = picture(size * scale, size * scale, seed=seed + i)
        fn = f"{name}_{i:05d}.png"
        d = ws.aligned_dir(name) if status == "kept" else ws.quarantine_dir(name)
        imwrite_image(d / "HR" / fn, hr)
        imwrite_image(d / "LR" / fn, cv2.resize(hr, (size, size), interpolation=cv2.INTER_AREA))
        recs.append({"filename": fn, "pair_name": name, "status": status})
    write_json(ws.records_file(name), recs)


def names(folder):
    return sorted(p.name for p in Path(folder).iterdir()) if os.path.isdir(folder) else []
