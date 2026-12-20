# FrameAligner Studio

First-principles, zero-external-tool video-to-dataset alignment, quality control, color-grade alignment, and curation studio for Super-Resolution training datasets.

## Highlights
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
  - Mode 0 default warps only HR onto `scale × LR` so LR degradations stay 100% untouched.
  - Exact $O(H \cdot W)$ maximal inscribed valid-rectangle crop + built-in warp QC.
- **Unified QC, Color Alignment & Curation**:
  - Combined shifted-copy opacity + foreign-edge opacity + flat-region color-consistency ghost detector with reversible quarantine.
  - Degradation-preserving **Coupled Monotonic Tone-Curve + Ridge 3×3 Matrix** grade solver (`LR_HRColor`, `HR_LRColor`) plus Lab Mean-Std, Lab PDF, Histogram, and Reinhard.
  - Multi-metric Pareto sharpness/cleanliness ranking, Sharpness-NMS & Uniform Grid paired tiling, farthest-point pHash diversity `VAL/` split, and `manifest.json`.

## Quick Start
```bash
pip install -r requirements.txt
python app.py
```
This launches the Local Web Studio at `http://127.0.0.1:8765` and opens your browser automatically.

## Tests
```bash
# Synthetic unit & integration tests (all core modules)
python tests/test_synthetic.py

# Real-world Akira LaserDisc vs Blu-ray validation
python tests/test_akira.py
```
