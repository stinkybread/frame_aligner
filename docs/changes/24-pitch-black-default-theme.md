# 24 — Pitch Black as Default Theme

**Date:** 2026-12-21  
**Version:** `1.6.6`  
**Owner:** Antigravity (Google DeepMind)

## Change
Made **Pitch black** (`data-theme="black"`) the default theme for new sessions and fresh browser visits (existing users who already picked a theme in `localStorage` keep their saved preference):
- Updated [web/index.html](../../web/index.html) pre-paint script fallback from `"rose"` to `"black"` and initial `<meta name="theme-color">` to `#000000` so fresh loads never flash light.
- Added `DEFAULT_THEME = "black"` in [web/src/themes.js](../../web/src/themes.js) for both `currentTheme()` and `applyTheme()`.
