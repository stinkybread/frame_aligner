# FrameAligner

Turns pairs of low and high resolution videos, such as a LaserDisc or DVD and a Blu-ray of the same show, into paired image datasets for training super-resolution models.

It finds where the two videos match in time, lines up every frame to a fraction of a pixel, sets aside frames that don't truly match, and exports ranked tiles ready for training. It runs on your own computer, in your browser.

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

Four themes are built in: Rose, Sky, Dusk and Pitch black.

![The Sky, Dusk and Pitch black themes](docs/images/themes.jpg)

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
- **Queue polish, presets, summaries, phone watch/alerts, OP/ED repeat detection & AI visual check (v1.2.1–v1.6.0):** Antigravity (Google DeepMind)

Full change history with per-release ownership is in [CHANGELOG.md](CHANGELOG.md).

## License

GPL-3.0. See [LICENSE](LICENSE).
