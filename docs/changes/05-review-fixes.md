# 05 Review fixes

20 December 2026. Fixes everything in the [code review](../code-review-2026-12-20.md), plus what a comparison with SRDC9 turned up.
**Owner:** Claude (with Vaibhav Bhat)

## What you'll notice

- **Running again keeps the old frames.** They move to `pairs/<video>/previous/<date and time>`. Nothing is deleted, so
  remove old ones yourself when you need the space. If the new run makes nothing, the old frames come back.
- **Validation frames are held out.** They are in `VAL` only, never in training or tiles. At most a fifth of the frames
  go there, so a small dataset keeps enough to train on.
- **Every export gets a clean folder.** If the one you chose has files in it, a numbered one is made next to it. A stopped
  or failed export is removed, so a folder that exists is complete.
- **Changing crop or resize settings** marks videos as not synced, because the old sync no longer fits. Change them
  back and the sync returns.
- **Stop works** during sync and export too, and "Cancelled" only appears if something was really left undone.
- **Review** has an **Odd timing** filter for frames whose timing differs from their neighbours.
- **Finding pairs** tells you which files had no partner.
- **Export** has the regrade switch. Frames that miss a regraded version get one during export.
- The page says **Reconnecting** when the app isn't running.

## Better datasets

| Problem | Now |
|---|---|
| Validation images were also in training | Held out |
| Leftovers of an earlier run could be exported | Only frames listed as kept are exported |
| Changing the scale setting after aligning gave tiles that didn't match | The scale is read from the images. Videos at different scales are refused, by name. |
| Some image sets had fewer files than others | Every set has the same files |
| Two identical frames could overwrite each other with "content hash" names | Each keeps its own file |
| A frame that could not be saved was ignored | It is an error, and you see it |

## Better sync and video reading

| Problem | Now |
|---|---|
| Sync could follow a repeated drawing and place an edit at the wrong time | Points are checked against their neighbours, and edits are narrowed down properly |
| Edits under 1.2 seconds were missed | Anything over 0.5 seconds is found |
| A missing scene could lose the matcher for good | After 10 misses it looks two minutes around, after 25 through the whole video (from SRDC9) |
| Deinterlaced frames got twice their real time | Correct time |
| 4K video ran out of memory | Memory has a fixed limit: 3 GB at 4K, 0.4 GB at 1080p in the test clips |
| Dark scenes were taken for black borders and cropped | Only edges that are dark in every scene count |
| HD files without a colour tag came out slightly wrong | Read as HD. HDR uses the right curve and colour range. |

**Checked on Sherlock Hound 09:** the edit that sync used to put at 62 s is now at 96 s. From 345 to 470 s, 44 of 45
frames matched, all with an offset between 3.30 and 3.46 s.

## Same as SRDC9 again

FrameAligner took several parts from SRDC9. Compared on 60 of your Sherlock Hound frames:

| Part | Result |
|---|---|
| Ghost check | Identical |
| Sharpness measurements | Practically identical, same ranking |
| Ranking of frames that can't be measured | SRDC9 puts them last, FrameAligner gave them an average. **Fixed.** |
| Regrade safety limits | FrameAligner had looser limits, so 5 of the 60 frames got a full colour fit SRDC9 would not trust. **Fixed.** |

Two differences are on purpose: SRDC9 copies validation frames into `VAL` and leaves them in training as well, and it
rounds regraded colours down instead of to the nearest value.

## Safer files

- Project files are written completely or not at all, and `project.json.bak` is the copy from before the last change.
- Quarantining many frames quickly, or during a run, no longer damages the list. A damaged list is rebuilt from the images.
- A damaged project stays in the list, with the reason.
- Opening a folder that isn't a project says so, and creates nothing in it.

## Only this app's page can use it

Before, any website open in the same browser could have read your images or moved files through FrameAligner.
Now requests from anywhere but the app's own page are refused, and it only reads frames that belong to a project.
To use it from another device on purpose, start it with `python app.py --host 0.0.0.0`. Anyone on that network can then use it.

## What to do with existing projects

- Frames aligned earlier stay as they are. Run a video again to get the benefit.
- The edit threshold changes from 1.2 to 0.5 seconds in existing projects, unless you had set another value.
  Saved syncs are reused, so use **Sync again** where you want the better timeline.

**Main files:** `framealigner/` (new: `workspace.py`), `server/` (new: `access.py`), `web/src`, `tests/`
