"""Edges where only one picture has picture: a black bar left by the once-per-video border crop."""

import cv2
import numpy as np
from conftest import picture

from framealigner.aligner import align_pair, unmatched_edges
from framealigner.config import AlignConfig, QCConfig
from framealigner.qc import check_alignment_artifacts

W, H = 480, 360


def pair(seed=3, lift=12):
    """HR, and an LR made from it whose blacks are lifted, like a DVD next to a Blu-ray."""
    hr = cv2.GaussianBlur(picture(2 * W, 2 * H, seed=seed), (0, 0), 0.8)
    lr = cv2.resize(hr, (W, H), interpolation=cv2.INTER_AREA)
    return cv2.add(lr, np.full_like(lr, lift)), hr


def test_a_bar_in_one_picture_is_found():
    lr, hr = pair()
    lr[:5] = 0
    lr[:, -2:] = 0
    assert unmatched_edges(lr, hr) == (6, 0, 0, 3)
    hr2 = hr.copy()
    hr2[-12:] = 0  # the other way round
    assert unmatched_edges(pair()[0], hr2)[1] in (6, 7)


def test_matching_edges_are_left_alone():
    lr, hr = pair()
    assert unmatched_edges(lr, hr) == (0, 0, 0, 0)
    # A black background in both, darker in HR as Blu-rays often are
    lr[:30], hr[:60] = 14, 3
    assert unmatched_edges(lr, hr) == (0, 0, 0, 0)
    # A bar so deep it's no longer an edge problem: the checks decide
    lr2, _ = pair()
    lr2[:60] = 0
    assert unmatched_edges(lr2, hr)[0] == 0


def test_never_cuts_below_the_smallest_frame():
    lr, hr = pair()
    lr[:5] = 0
    assert unmatched_edges(lr, hr, min_h=H - 2)[0] == 0


def test_align_cuts_both_pictures_the_same():
    lr, hr = pair(seed=8)
    lr[:5] = 0
    res = align_pair(lr, hr, AlignConfig(flow_method="none"))
    assert res.ok and "trim" in res.method_used
    assert res.hr_aligned.shape[:2] == (2 * res.lr_aligned.shape[0], 2 * res.lr_aligned.shape[1])
    assert res.lr_aligned[:2].mean() > 20  # the bar is gone


def test_a_black_background_is_not_a_border():
    lr, hr = pair()
    lr[:40], hr[:80] = 0, 0
    assert check_alignment_artifacts(lr, hr, 2, QCConfig()) == []
    lr2 = lr.copy()
    lr2[:40] = pair()[0][:40]  # black only in HR
    assert check_alignment_artifacts(lr2, hr, 2, QCConfig()) == ["black_border_top"]
