# 04 Warped frames

20 December 2026. Reported on `09_00007.png` and `09_00011.png` in the Sherlock Hound project.
**Owner:** Claude (with Vaibhav Bhat)

## What was wrong

1. **HR was bent to follow things that exist only in LR.** The fine warp trusted every difference between the two
   pictures, including noise-reduction smears and speed lines.
2. **A slight tilt was thrown away.** These transfers are tilted by a fraction of a degree. The tilt was removed from the
   main fit, so the fine warp bent the drawing to make up for it.
3. **HR sat half a pixel off** in every frame, because of how pixel centres were counted when resizing.
4. **The wrong repeat of a drawing was sometimes picked.** Looping animation shows the same drawing several times, and the
   match could be a second or more away from the right one.

## What happens now

1. The fine warp moves an area only where there is a real edge and both directions agree, and by at most 3 LR pixels.
2. A tilt is kept when the matched points support it.
3. Pixel centres line up.
4. When repeats match about equally well, the one at the right time wins.

## Jumps in the source are real

Some offsets change suddenly because the LaserDisc and the Blu-ray are edited differently. Those are followed, not "fixed".

**Frames aligned before this change still have the problem.** Run those videos again to replace them.

**Main files:** `framealigner/aligner.py`, `framealigner/sampler.py`
