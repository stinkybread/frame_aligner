# 22 Live AI check status, live verdicts, and sample notes on summary

21 December 2026, version 1.6.4.
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

## What was wrong

- While an **AI visual check** was running, the Queue page header still said *"Ready to run — A sync is running now"* instead of showing the active AI check progress and counts.
- Once finished, the Run Summary showed only the pass percentage without sample verdicts or model comments.

## What changed

- **First-class AI check display on the Queue page:** Running an AI visual check now drives the live Queue stage (**AI visual check**), showing live progress, time left, Pause/Resume/Stop controls, and live counts (**Checked**, **Passed**, **Flagged**, **Errors**).
- **Live AI check feed:** As each sampled frame is evaluated by the local vision model, its verdict, confidence, and one-line reason stream live onto the Queue page (and into the Activity Log). Click any note to jump straight to that frame in Review.
- **Sample AI check notes on the Run Summary:** Both the Queue summary card and `summary.md` now include up to 6 representative model responses (flagged items first, plus sampled passed comments) so you can see how the vision model is reasoning at a glance.

**Main files:** `framealigner/aicheck.py`, `framealigner/summary.py`, `server/api.py`, `web/src/App.jsx`, `web/src/components/RunView.jsx`, `web/src/styles.css`
