# 17 Repeated openings and endings, plus cross-episode export dedupe

21 December 2026, version 1.5.0. This is step 4 of the [plan for 1.2 to 1.6](../plan-1.2.md).
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

## Layer 1 — Skip repeated openings and endings before alignment

- Adapted the soundtrack repeat engine from `chaptercut.py` (1.0.0) into `framealigner/repeats.py`, running completely in-process with `PyAV` (no `ffmpeg`, `ffprobe`, or `mkvmerge` needed):
  - Decodes each episode's primary audio stream to 24-band log-mel fingerprints at 10 frames/s and caches them in the project's `_cache` folder so re-scanning is fast.
  - Joins all enabled LR episodes end-to-end with a silence spacer, discovers repeating stretches via FFT sliding Pearson correlation (`AudioIndex`), refines sub-second edges, and labels openings (`OP`) and endings (`ED`).
  - **Checks the picture before skipping.** Every audio match is verified visually across multiple frames with perceptual dHash. If a later episode reuses the same song over different animation (such as a redrawn opening or unique ending footage), it is split into its own visual version and kept instead of silently skipped.
  - Episodes with no audio track are quietly left untouched.
- On the **Sync** page, a new **Repeated openings & endings** panel lets you run **Find repeated OP/ED**, displays shaded bands directly on the sync timeline (*"Opening: kept in ep 01, skipped in 25 others"*), and provides a switch per episode so you can turn any skipped band back on.
- During alignment, enabled skip bands are skipped right inside the sampler, saving processing time and keeping the dataset balanced.

## Layer 2 — Cross-episode duplicate safety net at export

- At export time, frames from different videos that show the same scene (such as recaps, flashbacks, or stock footage the audio layer didn't cover) are matched by 64-bit DCT pHash and confirmed with a fast normalized luma correlation check (preventing dark-frame false collisions).
- Because frames are scored for sharpness first, only the sharpest copy survives into the final dataset.
- The Export report, `manifest.json`, and Run Summary show how many cross-episode duplicates were removed.

**Main files:** `framealigner/repeats.py`, `framealigner/sampler.py`, `framealigner/pipeline.py`, `framealigner/curation.py`, `framealigner/config.py`, `server/api.py`, `web/src/components/SyncTimeline.jsx`, `web/src/components/SyncView.jsx`, `web/src/components/ExportView.jsx`, `tests/test_v15.py`
