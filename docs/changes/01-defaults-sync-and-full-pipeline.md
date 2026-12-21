# 01 Defaults, sync and full pipeline

20 December 2026
**Owner:** Claude (with Vaibhav Bhat)

| You asked for | What happens now |
|---|---|
| Clicking the logo goes to the first page | It does, from anywhere. |
| LR to HR regrade on by default | New projects start with it on. |
| Pareto ranking and tiling on by default | New projects start with both on. |
| Sync selected, or all | Every video is ticked to start with. Untick some to sync only the rest. |
| Run everything with the defaults | **Run full pipeline** syncs, aligns and exports in one go. |

## Good to know

- Videos that already have a good sync are reused by the full pipeline, not synced again.
- Each automatic export gets its own folder: `EXPORT_DATASET`, then `EXPORT_DATASET_2`, and so on.
- Projects made before this change keep the settings they had.

**Main files:** `framealigner/config.py`, `server/api.py`, `web/src/App.jsx`
