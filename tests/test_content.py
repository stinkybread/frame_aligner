"""Pairs that line up as a whole but don't show the same thing everywhere."""

import cv2
import numpy as np
import pytest
from conftest import add_frames, picture
from test_synthetic import _make_rich_cel_frame
from test_video import job

from framealigner.qc import _cluster_ghost_blocks, check_same_content
from framealigner.utils import imwrite_image, write_json


def small(hr):
    return cv2.resize(hr, (hr.shape[1] // 2, hr.shape[0] // 2), interpolation=cv2.INTER_AREA)


def scene(seed=3):
    return cv2.GaussianBlur(_make_rich_cel_frame(1400, 1060, seed=seed), (0, 0), 0.8)


def credits(img, font, x, y):
    out = img.copy()
    for k, line in enumerate(("PRODUCER", "YOSHI TAKAHASHI")):
        cv2.putText(out, line, (x, y + 70 * k), font, 2.2, (255, 255, 255), 7, cv2.LINE_AA)
    return out


@pytest.mark.parametrize("seed", range(6))
def test_the_same_picture_passes_however_rough_lr_is(seed):
    hr = scene(seed)
    rng = np.random.default_rng(seed)
    lr = cv2.GaussianBlur(small(hr), (0, 0), 1.2).astype(np.float32) * (0.8, 0.95, 1.1) + 10
    lr = np.clip(lr + rng.normal(0, 5, lr.shape), 0, 255).astype(np.uint8)
    lr = np.roll(lr, 1, axis=1)  # and a pixel off
    differs, score = check_same_content(lr, hr)
    assert not differs, score


def test_light_ghosting_is_left_to_the_ghost_check():
    hr = scene()
    lr = cv2.addWeighted(small(hr), 0.82, np.roll(small(hr), 9, axis=0), 0.18, 0)
    assert not check_same_content(lr, hr)[0]


def test_credits_in_another_font():
    hr = scene()
    lr = small(credits(hr, cv2.FONT_HERSHEY_SIMPLEX, 330, 500))
    differs, score = check_same_content(lr, credits(hr, cv2.FONT_HERSHEY_TRIPLEX, 300, 515))
    assert differs, score


def test_something_lies_in_another_place():
    """Like the title card where the sleeping figure's arm is higher in one release."""
    hr = scene()
    part = picture(300, 220, seed=9)
    a, b = hr.copy(), hr.copy()
    a[500:720, 500:800] = part
    b[516:736, 500:800] = part
    differs, score = check_same_content(small(a), b)
    assert differs and score["moved"] >= 3, score


def test_something_is_missing_from_one():
    hr = scene()
    plain = cv2.GaussianBlur(hr, (0, 0), 25)
    car = plain.copy()
    car[200:330, 600:760] = picture(160, 130, seed=4)
    assert check_same_content(small(plain), car)[0]
    assert not check_same_content(small(car), car)[0]


def test_checking_frames_that_are_already_aligned(make_project, client):
    ws, cfg = make_project(videos=("ep1", "ep2"), frames=4)
    add_frames(ws, "ep2", 3, seed=40)
    hr = scene()
    for n, font in ((5, cv2.FONT_HERSHEY_SIMPLEX), (6, cv2.FONT_HERSHEY_TRIPLEX)):
        imwrite_image(ws.aligned_dir("ep1") / "LR" / f"ep1_{n:05d}.png", small(credits(hr, font, 330, 500)))
        imwrite_image(ws.aligned_dir("ep1") / "HR" / f"ep1_{n:05d}.png", credits(hr, cv2.FONT_HERSHEY_TRIPLEX, 330, 500))
    write_json(ws.records_file("ep1"), [*ws.load_records("ep1"), *({"filename": f"ep1_{n:05d}.png", "status": "kept", "qc": None} for n in (5, 6))])

    res = job(client, "/api/jobs/recheck", cfg)["result"]
    assert [(p["checked"], p["flagged"]) for p in res["pairs"]] == [(6, 1), (3, 0)]
    moved = [r for r in ws.load_records("ep1") if r["status"] == "quarantined"]
    assert [r["filename"] for r in moved] == ["ep1_00005.png"] and moved[0]["qc"]["reasons"][0] == "different_content"
    assert (ws.quarantine_dir("ep1") / "HR" / "ep1_00005.png").is_file()

    # Restored by hand: your decision stands
    ws.set_quarantined("ep1", ["ep1_00005.png"], False)
    again = job(client, "/api/jobs/recheck", cfg)["result"]
    assert [p["checked"] for p in again["pairs"]] == [0, 0] and len(ws.kept_records("ep1")) == 6


def test_a_shift_on_the_rim_of_the_search_is_no_ghost():
    """It means nothing matched. Soft shading gives this, and it used to set aside clean frames."""
    def blocks(dy, dx):
        return [dict(F=0.6, Fopp=0.0, alpha=0.3, dy=dy, dx=dx) for _ in range(4)]
    for dy, dx in ((24, 24), (-23, 24), (3, -24)):
        assert _cluster_ghost_blocks(blocks(dy, dx), 24) == []
    assert _cluster_ghost_blocks(blocks(0, 9), 24)[0]["n"] == 4
