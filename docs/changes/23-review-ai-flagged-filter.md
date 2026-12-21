# 23 — Always-visible AI Flagged & AI Checked Filters in Review

**Date:** 2026-12-21  
**Version:** `1.6.5`  
**Owner:** Antigravity (Google DeepMind)

## Problem
In the **Review** filter bar (`All | Kept | Quarantined | Ghosting | Doesn't match`), the `AI flagged` pill was conditionally hidden whenever the current video had zero flagged frames, making it hard to tell whether AI check results could be filtered there or to browse AI-checked frames later.

## Changes
- **Always-visible `AI flagged` filter pill + `AI checked` filter pill** ([ReviewView.jsx](../../web/src/components/ReviewView.jsx)):
  - `AI flagged` now always appears in the Review segmented filter bar (showing `AI flagged N` when flagged frames exist, `AI flagged 0` after a clean AI check, or `AI flagged` before one has been run).
  - Once an AI check has run on a video, an `AI checked N` pill also appears so users can inspect every frame the VLM reviewed (flagged and passed alike) along with its comments.
  - Added contextual empty states when `AI flagged` is empty (linking directly to **Open AI check** or **Browse N AI-checked frames**).
- **In-Review AI markers & triage** ([ReviewView.jsx](../../web/src/components/ReviewView.jsx)):
  - Added a top accent bar on AI-flagged thumbnails in the Review filmstrip so flagged frames stand out across `All`, `Kept`, and `AI checked` views.
  - Added a **Dismiss AI flag** button in the Review sidebar for flagged frames, displayed any resolution status (`[quarantined]` / `[dismissed]`) alongside the model's comment, and synced quarantining an AI-flagged frame in Review back to `ai_check.json`.
  - Synced `target.filename` changes into `ReviewView` when jumping directly to a frame from the Run Summary or AI Check panel.
