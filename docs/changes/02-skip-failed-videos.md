# 02 Skip failed videos

20 December 2026
**Owner:** Claude (with Vaibhav Bhat)

Before, one bad video in an **Align only** run stopped the whole batch. Now the video is marked **Failed** with the
reason next to it, and the run goes on to the next one. Sync and the full pipeline work the same way.

A run only counts as failed when not a single video worked.

**Main files:** `server/api.py`, `web/src/components/RunView.jsx`
