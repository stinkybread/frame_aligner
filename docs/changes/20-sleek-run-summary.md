# 20 Sleek HiDPI run summary card

21 December 2026, version 1.6.2.
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

## What was wrong

- The `summary.png` card rendered with OpenCV's built-in Hershey vector font looked jagged and boxy compared with the rest of FrameAligner, and the Queue page showed that rasterized image directly instead of native crisp UI text.

## What changed

- **Retina TrueType `summary.png` (for disk, Discord & Telegram):** Replaced OpenCV's vector text with a 1600×920 Pillow + TrueType Segoe UI render featuring FrameAligner's ambient Dusk glow, rounded stat cards, anti-aliased rounded corners on the LR and HR frames, and floating frosted pill tags.
- **Native theme-aware summary card on the Queue page:** The Queue page now renders the run summary with native Albert Sans typography, theme-matched stat cards across all four themes, interactive side-by-side LR / HR frames (click either frame to open it directly in Review), and a **Save summary.png** button.

**Main files:** `framealigner/summary.py`, `web/src/components/RunView.jsx`, `web/src/styles.css`
