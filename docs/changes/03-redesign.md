# 03 Redesign

20 December 2026
**Owner:** Claude (with Vaibhav Bhat)

The look follows the reference image: light background, soft glowing colour areas, large quiet numbers.

## What was rethought

| Before | Now |
|---|---|
| Two screens did most of the work, with every option visible at once | Five steps in order: **Videos, Sync, Run, Review, Export** |
| Project list in a pop-up window | A first page with your projects |
| All settings always on screen | What goes into the dataset is up front. Everything else is in **Settings**. |
| Review and export shared a screen | One page each |
| A refresh lost your place | The page comes back to the same project and step |

Also new: undo after removing a video or switching the source type, keyboard keys in Review (arrows, Q, F), and a
simpler icon: an F made of two offset frames.

No alignment, sync or export code changed in this step.

**Main files:** everything in `web/src`
