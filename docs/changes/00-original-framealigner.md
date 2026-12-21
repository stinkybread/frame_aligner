# 00 Original FrameAligner (from SRDC9)

19 December 2026, version 1.0.0.
**Owner:** Antigravity (Google DeepMind), built with Vaibhav Bhat from first principles starting from SRDC9.

FrameAligner started by stepping back from SRDC9 and rebuilding the entire video-to-dataset workflow from scratch: keeping what SRDC9 proved mathematically (colour alignment, sharpness ranking, ghost detection) while removing every external command-line tool and putting everything behind a local web studio.

## What was built from first principles

- **No external CLI tools (`framealigner/video.py`).** Replaced `ffmpeg.exe`, `ffprobe.exe`, and `ImgAlign.exe` with an in-process `PyAV` engine for probing, border detection, `bwdif`/`yadif` deinterlacing, HDR Hable tone-mapping, accurate nearest-frame seeking, and a sliding-window RAM video reader.
- **3-layer piecewise temporal sync and mutual-FOV solver (`framealigner/sync.py`).**
  - Fast anchor sweep across the full video with sub-minute runtime on feature-length remuxes.
  - Automatic blind multi-burst global acquisition for videos whose clocks do not match at all (arbitrary offsets, PAL 4% speedups, multi-episode tapes).
  - Automatic discontinuity bisection to pinpoint LaserDisc side breaks, commercial cuts, and scene edits.
  - Pooled ORB/SIFT + 2D RANSAC mutual-FOV registration to handle 4:3 vs 16:9, pan-and-scan, and anamorphic pixel aspect ratios.
- **Single-pass streaming sampler and live blend gate (`framealigner/sampler.py`).** Eliminated SRDC9's Stage 2 scene calibration and `1_EXTRACTED` disk bloat by scanning LR once in RAM, filtering low-info and duplicate frames with 64-bit DCT pHash, matching exact HR frames inside a sliding RAM window with coarse NCC + fine local p95-block disambiguation (for anime mouth-flaps and cel holds), and rejecting 3-frame temporal blends before anything hits disk.
- **Ground-up sub-pixel aligner (`framealigner/aligner.py`).** Multi-feature SIFT/ORB + 2D RANSAC, gradient-domain sub-pixel ECC, and optional DIS optical flow or aspect-ratio-preserving GPU RAFT with automatic step-down. Default Mode 0 (`warp_hr`) warps only HR onto the `scale × LR` grid so LR degradations stay untouched, followed by an exact maximal inscribed valid-rectangle crop and warp quality gates.
- **Unified QC, colour alignment, and curation (`framealigner/qc.py`, `framealigner/color.py`, `framealigner/curation.py`).**
  - Shifted-copy opacity, foreign-edge opacity, and optional flat-region colour-consistency ghost detection with reversible quarantine.
  - Degradation-preserving coupled monotonic tone-curve + 3×3 ridge grade alignment (`LR_HRColor`, `HR_LRColor`) alongside Lab Mean-Std, Lab PDF, Histogram, and Reinhard.
  - Multi-metric Pareto sharpness and cleanliness ranking, Sharpness-NMS and uniform grid paired tiling, diversity-maximising validation split, and `manifest.json`.
- **Local Web Studio (`server/api.py`, `server/runner.py`, `web/`).** FastAPI REST + WebSocket backend with background job streaming and a React/Vite interface for project management, video folder pairing (with sibling LR/HR auto-detection and LR≠HR guards), live exact-matched sync previews (with wipe, flicker, overlay, and optional live alignment), quarantine review, and dataset export.

## First real-pair fixes (Akira & Roujin Z)

- Upgraded the live sync preview to run Layer-2 exact frame matching (`match_lr_in_hr_window`) plus optional live alignment preview, and fixed `grab_frame_at` to return the frame closest to the requested timestamp.
- Added the Project Manager flow, sibling LR/HR folder auto-detection, path-validated sync cache invalidation, and strict LR≠HR guards after testing on Roujin Z.

**Main files:** `app.py`, `framealigner/video.py`, `framealigner/sync.py`, `framealigner/sampler.py`, `framealigner/aligner.py`, `framealigner/qc.py`, `framealigner/color.py`, `framealigner/curation.py`, `framealigner/pipeline.py`, `framealigner/config.py`, `framealigner/utils.py`, `server/api.py`, `server/runner.py`, `web/`
