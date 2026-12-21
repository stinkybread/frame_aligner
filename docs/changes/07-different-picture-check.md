# 07 Different picture check

20 December 2026. Reported on `02_00001.png`, the title card: the sleeping figure's arm was in another place on HR.
**Owner:** Claude (with Vaibhav Bhat)

## What was wrong

Nothing was misaligned. The two releases really have different title cards: the picture stands still for five seconds in both,
and the arm differs all the way through. No HR frame would have fitted.

FrameAligner should have rejected the pair, but it only scored the picture as a whole, and the room around the figure matches perfectly.

Looking for more of these turned up a bigger one: **the opening and ending credits use different lettering on LR and HR**.
Such pairs teach a model to redraw text.

## What happens now

Every aligned pair is compared piece by piece. A pair is quarantined when a part of it

- sits in another place on the other side,
- has strong lines on both sides that don't match, such as another font, or
- is missing from one of them.

Review shows the reason as "LR and HR show different things", and has a **Different picture** filter when there are any.
The check can be switched off in Settings.

## Frames you already have

**Find LR/HR differences** on the Review page checks frames aligned before this change, in every ticked video, without aligning again.
Each frame is checked once, so one you restore by hand stays. Export again afterwards.

## How it was checked

On the 559 frames kept from Sherlock Hound 01 and 02 it set aside 33. Of those, 29 were looked at, and all of them really differ: 22 have credits,
the others are the title card, a car missing from LR, and moving parts a step apart. Nineteen frames that scored high on one measure
but were not set aside were looked at too, and they were fine.

Faint double outlines, as in `01_00006.png`, are not this: those are ghosting in the LR source, which the ghost check scores.

**Also fixed:** a single frame in a filter no longer fills the page with its thumbnail.

**Main files:** `framealigner/qc.py`, `framealigner/pipeline.py`, `web/src/components/ReviewView.jsx`
