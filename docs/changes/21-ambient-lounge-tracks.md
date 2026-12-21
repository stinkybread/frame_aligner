# 21 Eight soothing ambient lounge tracks

21 December 2026, version 1.6.3.
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

## What changed

- Added **7 new original ambient lounge pieces** alongside the original *Lobby Bossa* (**8 tracks total**), all synthesized in the browser with the same warm Rhodes, vibraphone, breathy flute, upright bass, soft nylon pluck, warm ambient pad, and brushed percussion—keeping the exact same low-CPU `OfflineAudioContext` buffered playback:
  1. **Lobby Bossa** (F major, 124 BPM — the original bossa nova, unchanged)
  2. **Midnight Rhodes** (Eb major, 86 BPM — slow late-night Rhodes ballad with warm pad)
  3. **Skyline Jazz Waltz** (C major, 108 BPM — gentle 3/4 jazz waltz)
  4. **Sunset Ipanema** (D major, 114 BPM — relaxed nylon-string bossa nova)
  5. **Rainy Window** (A minor, 82 BPM — soothing lo-fi chill Rhodes & gentle arpeggios)
  6. **Cloud Drift** (Bb major, 78 BPM — calm minimalist ambient pad & soft Rhodes)
  7. **Velvet Cocktail** (G major, 102 BPM — smooth cocktail-lounge swing)
  8. **Tokyo Hotel Lobby** (Db major, 92 BPM — dreamy 80s hotel-lounge Rhodes & flute)
- Every new run picks a track at random without repeating the previous track back-to-back. Hovering over the **Music** switch shows which track is currently playing (and toggling Music off and back on skips to a new random track).

**Main files:** `web/src/music.js`, `web/src/useMusic.js`, `web/src/App.jsx`
