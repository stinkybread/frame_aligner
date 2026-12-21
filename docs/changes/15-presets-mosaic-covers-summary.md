# 15 User presets, live 48-tile mosaic, project covers and run summaries

21 December 2026, version 1.3.0. This is step 2 of the [plan for 1.2 to 1.6](../plan-1.2.md).
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

## Save your own presets

- **Save as preset** now sits at the top of the Settings drawer. Name any setup (for example *LaserDisc NTSC, stretched capture*) and it appears right beside the built-in presets in every project.
- You can update, rename, or delete any of your saved presets, export one as a small `.json` file to share, or load someone else's `.json` preset.
- Presets store processing settings only—never project names, folders, or video lists—and live in `.framealigner_presets.json` in your user folder.

## Live 48-tile mosaic during runs

- On the Queue page, newly aligned frames now fade in as a compact 48-tile mosaic; once 48 tiles are shown, the oldest rolls off.
- Clicking any tile jumps straight to that frame on the Review page.
- A fast cached thumbnail endpoint (`/api/preview/thumb`) writes ~240 px JPEG thumbnails in `_cache/thumbs/` as frames finish, so the mosaic never re-decodes full 1080p or 4K PNGs from disk.

## Project covers on Home

- Each project card on the Home screen now shows a picture from that show (`cover.jpg` in the project folder), turning Home into a visual shelf.
- Covers pick themselves automatically—using the top-ranked exported frame after export, or the sharpest kept frame after alignment.
- A **Use as cover** button on the Review page lets you pick any frame yourself, and a manually chosen cover stays put on future runs.

## Summary at the end of a run

- When a queued job finishes, FrameAligner saves a visual card (`summary.png`) and plain-text summary (`summary.md`) inside the project folder, plus a dated copy under `summaries/` so every run is kept in history.
- The Queue page shows the latest summary card with videos done/failed, kept and quarantined counts, tiles exported, time taken, and a side-by-side LR/HR showcase of the best frame.
- Deleting a project with its files ticked cleanly includes `cover.jpg`, `summary.png`, `summary.md`, and `summaries/`.

**Main files:** `framealigner/presets.py`, `framealigner/summary.py`, `framealigner/workspace.py`, `framealigner/curation.py`, `framealigner/pipeline.py`, `server/api.py`, `server/jobqueue.py`, `web/src/components/SettingsDrawer.jsx`, `web/src/components/HomeView.jsx`, `web/src/components/ReviewView.jsx`, `web/src/components/RunView.jsx`, `tests/test_v13.py`
