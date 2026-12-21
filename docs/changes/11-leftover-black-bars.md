# 11 Leftover black bars

21 December 2026
**Owner:** Claude (with Vaibhav Bhat)

In GROBO, `1_00571.png` lined up perfectly but was set aside. Its LR had a black bar 4 pixels high at the top and 2 wide on the right, where HR showed picture.

## Why

Black borders are found once per video, from 16 sample frames. On this DVD the picture moves a few pixels from scene to scene, so some
frames keep a thin bar. After aligning, a frame is cropped to where both pictures have pixels, and a black bar counts as pixels. The checks then
saw the bar, a "ghost" in one picture only, and set the frame aside.

## What happens now

After aligning, each frame's four edges are compared line by line from the edge inwards, until both pictures show the same thing:

- **A bar:** flat, darker than that picture's own blacks, with picture or detail in the other. It's cut from both pictures, HR to match.
- **Black in both:** a black background is part of the scene. It's kept.
- **Dark in both but at different levels:** kept. DVD blacks are often lifted while Blu-ray blacks are crushed, so brightness alone can't find a bar.
- **Detail in both that doesn't line up at all:** cut, for noise at the edge of a tape. Grain and DVD noise line up a little, so they don't count.
- **Deeper than 6% of the side:** not an edge problem. Nothing is cut, and the checks decide.

A frame is never cut below the smallest size in Settings (256 LR pixels, the 512 HR tile).

Starting in the middle and working outwards was considered. It would cut half a frame wherever a mouth or hand moved, so it works from the edges in.

## Black backgrounds

The black-border check also set aside clean frames with a black background, such as GROBO's black-and-white flashbacks. It now only counts a
border that is black in one picture and not the other.

## How it was checked

On saved frames, reading only.

| | Changed |
|---|---|
| GROBO, set aside | 1_00571 is cut by its bar and passes. The black-background frames pass. The rest are still set aside for other reasons. |
| GROBO, 953 kept frames | 1 cut, by a real 4-row bar |
| Sherlock Hound 01, 106 kept frames | none |
| Angel Cop ac01, 193 kept frames | 1 cut, by 2 pixels |

A first version judged bars by brightness. It cut 12 good dark frames, because HR blacks are darker. It was never released.

Frames from earlier runs don't change. Run a video again to get them.

**Main files:** `framealigner/aligner.py` (`unmatched_edges`), `framealigner/qc.py`, `tests/test_edges.py`
