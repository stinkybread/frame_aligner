# 14 Ownership log and queue polish

21 December 2026, version 1.2.1.
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

## Ownership log

- Added [00 Original FrameAligner](00-original-framealigner.md) documenting the initial first-principles build from SRDC9 (v1.0.0) by Antigravity.
- Added an **Owner** column to `CHANGELOG.md` and an **Owner** line to every page in `docs/changes/` so it is clear who built each milestone alongside Vaibhav Bhat:
  - **00 (v1.0.0):** Antigravity (Google DeepMind)
  - **01–13 (v1.0.0 → v1.2.0):** Claude
  - **14+ (v1.2.1 → v1.6.0):** Antigravity (Google DeepMind)

## Queue and crash-resume fixes

- **Accurate time left after carrying on.** When a job carried on partway through a video after FrameAligner closed, the time-left estimate previously divided by total progress (including the work from before the crash) instead of progress made since resuming. It now measures speed from the point where the resumed run began.
- **Interval-mode resume spacing.** Carrying on in fixed-interval sampling mode now advances by the configured interval (`interval_sec`) instead of the shorter scene-cut gap, so an extra early frame is no longer grabbed at the resume point.
- **Duplicate filter across a crash boundary.** Each saved frame record now stores its perceptual hash, and carrying on seeds the duplicate detector with earlier frames' hashes so repeated shots after a crash still dedupe against frames saved before it.
- **Expired shutdown countdown cleanup.** If a Windows shutdown countdown was cancelled outside FrameAligner (for example with `shutdown /a` in a terminal) and its window passed, the queue now clears the stale countdown automatically instead of staying blocked.

**Main files:** `CHANGELOG.md`, `docs/changes/00-original-framealigner.md`, `server/jobqueue.py`, `framealigner/pipeline.py`, `framealigner/sampler.py`, `tests/test_queue.py`
