# 19 AI check crash fix, pipeline option, and Review integration

21 December 2026, version 1.6.1.
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

## What was wrong

- Running **AI visual check** on a real aligned project (reported on *Pooh*) failed immediately with `float() argument must be a string or a real number, not 'dict'`.
- Real QC records store `content_score` as a measurement dictionary (`{"moved", "far_off", "only_lr", "only_hr", "density"}`), while `_risk_score` in `framealigner/aicheck.py` tried to convert it directly to a float.

## What changed

- **Fixed borderline risk scoring:** `_risk_score` now reads the real `content_score` dictionary fields (`moved`, `far_off`, `density`) safely and guards every numeric field against missing or non-numeric entries.
- **Part of Review, not a separate top-level tab:** Removed the extra 6th top-level `AI check` tab so the main bar stays on the five core steps (`Videos | Sync | Export | Review | Queue`).
  - Open **Review → AI check** to configure your local model, run a standalone AI check on the current project, view per-video pass rates, and triage flagged pairs.
  - When an AI check has run, an **AI flagged** filter appears right inside Review's filter bar, and the model's verdict and one-line reason show directly in the frame sidebar alongside the wipe viewer.
- **Optional step inside Full pipeline:** Added **Run automatically in full pipeline** (both in `Review → AI check` and in `Settings → Essentials`, off by default). When enabled and a local model is configured, Full pipeline runs the advisory AI check automatically as Step 4/4—and skips gracefully with a log note if the local vision server happens to be offline.

**Main files:** `framealigner/aicheck.py`, `framealigner/config.py`, `server/api.py`, `web/src/App.jsx`, `web/src/components/ReviewView.jsx`, `web/src/components/AiCheckView.jsx`, `web/src/components/SettingsDrawer.jsx`, `tests/test_v16.py`
