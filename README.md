# FrameAligner

**Turn real-world video pairs (LaserDisc, VHS, DVD, or TV capture + Blu-ray/4K) into clean, sub-pixel-aligned paired datasets for super-resolution training — locally in your browser, with zero external CLI tools.**

Real captures almost never line up by frame number: clocks drift, PAL runs 4% fast, LaserDiscs split across sides, analog decks stretch one edge of the frame, and Blu-ray remasters crop or re-edit scenes. FrameAligner solves the whole pipeline end to end — sync, sub-pixel alignment, quality control, colour regrading, visual review, and tiled dataset export — so you spend your time training models instead of hand-cleaning frames.

### Why FrameAligner (Key Benefits & Features)
- **Syncs messy real-world timelines automatically:** Handles arbitrary offsets, speed differences, LaserDisc side breaks, commercial cuts, and 4:3 vs. 16:9 / anamorphic framing without manual alignment.
- **Sub-pixel alignment that keeps LR authentic:** Warps only the HR master (including persistent analog capture stretch) onto `scale × LR` so low-res degradations stay 100% untouched.
- **Reversible quality control, never destructive:** Automatically detects telecine/blend ghosting, swapped credits, missing objects, and local misalignment, quarantining suspect frames instead of deleting them.
- **Built for full shows & unattended overnight runs:** Multi-project queue with pause/resume, crash recovery from the last saved frame, live 48-tile mosaic, ETA, optional PC auto-shutdown, custom presets, and 8 built-in ambient lounge tracks.
- **Smarter multi-episode curation:** Detects and skips repeated anime/TV openings & endings across episodes (visually verifying so redrawn OPs stay kept), removes cross-episode duplicates at export, and outputs Pareto-ranked tiles, held-out `VAL/` splits, and a `manifest.json`.
- **Optional local AI visual audit:** Run an advisory local vision model (Ollama or any OpenAI-compatible server, with automatic GPU VRAM handoff from RAFT) with live per-frame comments, summary notes, and dedicated **AI flagged** / **AI checked** filters in Review.
- **Monitor from anywhere:** Pair a phone on your Wi-Fi via QR code + 6-digit PIN to watch or pause runs, and send crisp HiDPI `summary.png` run cards to Discord or Telegram.
- **Zero external CLI dependencies:** No `ffmpeg.exe`, `ffprobe.exe`, or `ImgAlign.exe` — everything runs in-process with PyAV, plus a one-click self-bootstrapping Windows zip if you don't want to install Python.

![Videos page: two videos ready, one click to a dataset](docs/images/videos.jpg)

## How it works

**1. Sync.** The two timelines are matched, including speed differences, cuts and LaserDisc side breaks. You can check any frame with a wipe or flicker view.

![Sync page with the offset between LR and HR plotted](docs/images/sync.jpg)

**2. Align and check.** Every frame is lined up, even a capture that stretches one side of the picture. Frames with ghosting, a different picture or parts that don't line up are quarantined, never deleted.

![The queue while a video is being aligned](docs/images/queue.jpg)

**3. Review.** Step through kept and quarantined frames and keep or quarantine any of them with one key.

![Review page comparing LR and HR with a wipe](docs/images/review.jpg)

**4. Export.** The best frames are ranked, cut into tiles, and written with a validation set and a manifest.

**One queue for everything.** Line up jobs from several projects and walk away. Pause and resume, see when it'll all be done, watch newly kept frames fade into a live 48-tile mosaic, get a chime, Windows notification, Discord/Telegram run summary card (`summary.png`), or check progress from your phone on the same Wi-Fi, and have the PC shut down when the queue is finished. If FrameAligner closes partway through, it carries on from the last saved frame.

**Presets, repeated OP/ED skipping & optional AI check.** Save and share custom processing presets, pick project covers for the Home shelf, automatically detect and skip repeated openings and endings across episodes (with visual verification so redrawn OPs stay kept) plus cross-episode export dedupe, and optionally run an advisory local vision-model audit via Ollama or any OpenAI-compatible local server.

![Export page](docs/images/export.jpg)

Four themes are built in: **Pitch black** (default), **Dusk**, **Rose**, and **Sky**.

![The Pitch black, Dusk, Sky and Rose themes](docs/images/themes.jpg)

## Quick Start
```bash
pip install -r requirements.txt
python app.py
```
This launches the Local Web Studio at `http://127.0.0.1:8765` and opens your browser automatically.

To reach it from another device on your network, start it with `python app.py --host 0.0.0.0`. Anyone on that network can then use it.

## Install on Windows without Python

`python tools/make_package.py` builds `packages/FrameAligner-<version>-windows.zip`. Unzip it and double-click **Start FrameAligner.bat**. The first start downloads its own Python and libraries, about 150 MB, and nothing is installed system-wide. **Add GPU alignment.bat** adds RAFT for NVIDIA graphics cards.

## What changed
See [CHANGELOG.md](CHANGELOG.md) for every change in plain words.

## Tests
```bash
pip install -r requirements-dev.txt
python -m pytest tests
```
The tests make their own small videos. To also check one of your real pairs, set `FRAMEALIGNER_TEST_LR` and `FRAMEALIGNER_TEST_HR` to the two files and run `python -m pytest tests/test_real_pair.py -s`.

## Under the hood
- **Zero External CLI Tools**: No `ffmpeg.exe`, `ffprobe.exe`, or `ImgAlign.exe`. All decoding, border detection, deinterlacing (`bwdif`/`yadif`), and HDR Hable tone-mapping run in-process via `PyAV`.
- **3-Layer Piecewise Temporal Sync**:
  - Fast anchor sweep across the full movie (~15–30s on 2-hour remuxes).
  - Automatic **Blind Multi-Burst Global Acquisition** when clocks do not align (arbitrary offset, PAL 4% speedup, or multi-episode tapes).
  - Automatic **$O(\log N)$ Discontinuity Bisection** to pinpoint LaserDisc side breaks, commercial cuts, and scene edits.
  - Pooled **ORB/SIFT + 2D RANSAC Mutual-FOV** solver handling 4:3 vs 16:9, pan-and-scan, and anamorphic PAR stretch.
- **No Scene Calibration / No `1_EXTRACTED` Disk Bloat**:
  - Single-pass LR sampling (scene-change or interval) with in-memory low-info filtering and vectorized 64-bit DCT pHash deduplication.
  - Sliding-window HR RAM buffer with coarse NCC + fine 95th-percentile local-block disambiguation (fixes anime mouth-flap & cel-hold ambiguity) + **Live 3-Frame Temporal Blend Gate**.
- **Ground-Up Sub-Pixel Aligner**:
  - Multi-feature SIFT/ORB + 2D RANSAC → gradient-domain sub-pixel ECC → optional **DIS Optical Flow** (zero weights) or **GPU RAFT** (aspect-ratio-preserving, auto step-down).
  - Measures a stretch that an analog capture has in every LR frame, and bends HR to follow it in the same resampling step.
  - Mode 0 default warps only HR onto `scale × LR` so LR degradations stay 100% untouched.
  - Exact $O(H \cdot W)$ maximal inscribed valid-rectangle crop + built-in warp QC.
- **Unified QC, Color Alignment & Curation**:
  - Combined shifted-copy opacity + foreign-edge opacity + flat-region color-consistency ghost detector with reversible quarantine.
  - Degradation-preserving **Coupled Monotonic Tone-Curve + Ridge 3×3 Matrix** grade solver (`LR_HRColor`, `HR_LRColor`) plus Lab Mean-Std, Lab PDF, Histogram, and Reinhard.
  - Multi-metric Pareto sharpness/cleanliness ranking, Sharpness-NMS & Uniform Grid paired tiling, held-out `VAL/` set picked for variety, and `manifest.json`.

## Author & Attribution

Made by Vaibhav Bhat, [github.com/stinkybread](https://github.com/stinkybread).

- **Original build (v1.0.0, from SRDC9):** Antigravity (Google DeepMind)
- **Hardening, distortion modeling, UI redesign, packaging & queue (v1.0.1–v1.2.0):** Claude
- **Queue polish, presets, summaries, phone watch/alerts, OP/ED repeat detection, ambient lounge tracks & AI visual check (v1.2.1–v1.6.6):** Antigravity (Google DeepMind)

Full change history with per-release ownership is in [CHANGELOG.md](CHANGELOG.md).

## License

GPL-3.0. See [LICENSE](LICENSE).
