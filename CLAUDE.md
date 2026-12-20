# Working on FrameAligner

- **Log every change.** Add a page in `docs/changes`, a row at the top of `CHANGELOG.md`, and commit them with the code.
  Write them for someone who doesn't read code.
- **Reproduce first, then fix, then add a test.** Run `python -m pytest tests` before committing.
- The page in `web/src` is served from `web/dist`. After changing it: `cd web`, `npm install`, `npm run build`, and commit `dist` too.
- Colour, ranking and ghost checks come from SRDC9. Keep their numbers the same unless the change log says why not.
- Never delete a user's frames. Old runs move to `pairs/<video>/previous`.
- A failed video is shown and skipped; it never stops the batch.
