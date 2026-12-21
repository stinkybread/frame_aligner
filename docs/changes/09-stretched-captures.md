# 09 Stretched captures

21 December 2026
**Owner:** Claude (with Vaibhav Bhat)

In Angel Cop, `ac01_00029.png` was kept although the hand on the left didn't line up.

## What was wrong

The LaserDisc capture stretches the left side of the picture: up to 11 pixels at the edge, fading out about a quarter of the way in.
It is the same in every frame, so it comes from the capture, not from the film. The rest of the picture was already within 0.3 pixels.

RAFT saw the shift but wasn't allowed to follow it. The fine warp only moves things up to 3 pixels, because letting it move more bent clean
frames in an earlier version (see [04 Warped frames](04-warped-frames.md)). One frame alone can't prove whether a big shift is a stretch or a different drawing.

## What happens now

1. **Measure once per video.** Before aligning, about 48 pairs from all over the video are compared in small windows. A shift only counts if
   unrelated scenes agree on it in the same place, and it's at least 1 pixel over at least 4% of the picture.
2. **HR follows LR.** Every HR frame is bent the same way, in the same step that resizes it. LR pixels stay exactly as they are.
   The normal fit and the fine warp then do the rest.
3. **Check the result.** A new line-up check measures small windows of every finished pair, and sets it aside if more than 5% are off by more than 1.5 pixels.

The Sync page shows what was found under Details. Both parts can be switched off in Settings: **Follow a stretched LR** and **Line-up check**.

## Fewer good frames set aside

The ghost check tries shifts up to 24 pixels. When nothing matched, it sometimes settled on the rim of that range and called it a ghost. Those no longer count.
This is a deliberate difference from SRDC9. All 16 such Sherlock Hound frames that were looked at were clean.

## How it was checked

On the real videos, reading only. This used the standard fine warp, not RAFT, because the test computer has no graphics card.

| | Before | Now |
|---|---|---|
| Angel Cop ac01, frames kept | 128 of 411 | 403 of 421 |
| Average error on the left side, 47 pairs | 2.9 pixels | 0.3 pixels |
| Sherlock Hound 01, stretch found | | None, so nothing changes |
| Sherlock Hound 01 and 04, 208 kept frames checked again | all pass | all pass |

The two totals differ because the second run was done in twelve parts, and each part starts with a frame of its own.

New tests cover a stretched video, a normal one, and one that wobbles differently in every frame, which must not be mistaken for a stretch.

**Frames from earlier runs are not changed.** Run a video again to line them up. **Find LR/HR differences** on the Review page now also finds old frames that don't line up.

**Main files:** `framealigner/distortion.py`, `framealigner/aligner.py`, `framealigner/pipeline.py`, `framealigner/qc.py`
