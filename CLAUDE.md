# Working on FrameAligner

- **Log every change with ownership.** Add a page in `docs/changes` with an `**Owner:**` line, a row at the top of `CHANGELOG.md` (with Version and Owner), and commit them with the code.
  Write them for someone who doesn't read code.
- **Reproduce first, then fix, then add a test.** Run `python -m pytest tests` before committing.
- The page in `web/src` is served from `web/dist`. After changing it: `cd web`, `npm install`, `npm run build`, and commit `dist` too.
- Colour, ranking and ghost checks come from SRDC9. Keep their numbers the same unless the change log says why not.
- Never delete a user's frames. Old runs move to `pairs/<video>/previous`. The one exception is Delete project with its box ticked.
- Every colour is a variable in `web/src/themes.css`, set for all four themes. The comparison stage stays neutral grey in each.
- A failed video is shown and skipped; it never stops the batch.
- Full pipeline, align and export jobs go through the queue (`server/jobqueue.py`); jobs call `is_cancelled()` often, which is also where Pause waits.
- What's planned next is in `docs/plan-1.2.md`.
