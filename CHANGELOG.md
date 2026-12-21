# What changed in FrameAligner

Every change from the original first-principles build onward, newest first. Each entry links to a page that explains it in plain words and records who built it alongside Vaibhav Bhat.
The code as it was at each point is in git: run `git log` in this folder.

| When | Version | Owner | What changed | Details |
|---|---|---|---|---|
| 21 Dec 2026 | 1.6.1 | Antigravity | **AI check crash fix, pipeline toggle, and Review integration.** Fixes the `float() ... not 'dict'` crash on real aligned projects (`content_score` dict), moves AI check into the Review page (with an **AI flagged** filter and sidebar verdict), and adds an optional **Run automatically in full pipeline** toggle. | [19 AI check fix & Review integration](docs/changes/19-ai-check-fix-and-review-integration.md) |
| 21 Dec 2026 | 1.6.0 | Antigravity | **Optional local VLM AI visual check.** Queue an advisory visual audit on ~5% of kept pairs per video (half borderline, half random) using Ollama (with `think: false`, structured JSON schema, and automatic VRAM handoff) or any OpenAI-compatible local server; review per-video pass rates and triage flagged pairs with Quarantine / It's fine. | [18 AI visual check](docs/changes/18-ai-visual-check.md) |
| 21 Dec 2026 | 1.5.0 | Antigravity | **Repeated openings and endings skipped once, plus cross-episode export dedupe.** Ports `chaptercut.py`'s audio-repeat engine in-process with PyAV plus multi-point visual checks (so redrawn OPs and unique-animation EDs are kept), shows toggleable OP/ED bands on Sync, and deduplicates cross-episode repeats at export keeping the sharpest copy. | [17 Repeated openings and export dedupe](docs/changes/17-repeated-openings-and-export-dedupe.md) |
| 21 Dec 2026 | 1.4.0 | Antigravity | **Watch from your phone, plus Discord and Telegram alerts.** Scan a QR code and pair with a 6-digit code to watch progress, pause/resume/stop, or cancel a pending shutdown from your phone (with server-enforced PC-only protection on files and settings); send `summary.png` run alerts to Discord webhooks and Telegram bots. | [16 Phone watch, Discord and Telegram](docs/changes/16-phone-watch-discord-telegram.md) |
| 21 Dec 2026 | 1.3.0 | Antigravity | **User presets, live 48-tile mosaic, project covers and run summaries.** Save, update, rename, delete, export and import custom presets; watch up to 48 cached frame tiles fade in during runs; see `cover.jpg` project covers on Home (or pick one in Review); and get `summary.png` + `summary.md` cards after every run. | [15 Presets, mosaic, covers and summaries](docs/changes/15-presets-mosaic-covers-summary.md) |
| 21 Dec 2026 | 1.2.1 | Antigravity | **Change ownership log and queue/resume polish.** Records original first-principles build and ownership across every release, fixes resumed-job time-left estimates, interval-mode resume spacing, post-crash pHash dedupe, and expired shutdown countdown cleanup. | [14 Ownership log and queue polish](docs/changes/14-ownership-and-queue-fixes.md) |
| 21 Dec 2026 | 1.2.0 | Claude | **A queue for every project, pause, time left, alerts and shutdown.** Line up jobs from several projects, pause and resume, carry on after FrameAligner closed, see when it'll be done, get a chime and a Windows notification, and shut the PC down at the end. | [13 Queue, pause, alerts and shutdown](docs/changes/13-queue-pause-alerts-shutdown.md) |
| 21 Dec 2026 | 1.1.5 | Claude | **About, and on GitHub.** An About button names the author, and the project is published with screenshots. | [12 About and GitHub](docs/changes/12-about-and-github.md) |
| 21 Dec 2026 | 1.1.4 | Claude | **Thin black bars are cut, not set aside.** Each frame is trimmed where only one picture has picture, and black backgrounds no longer count as borders. | [11 Leftover black bars](docs/changes/11-leftover-black-bars.md) |
| 21 Dec 2026 | 1.1.0–1.1.3 | Claude | **Themes, delete project, and better music.** Four themes, music that plays by default, clearer Stop buttons, and a fix for a blank page on some Windows PCs. | [10 Themes, music and deleting](docs/changes/10-themes-music-delete.md) |
| 21 Dec 2026 | 1.1.0 | Claude | **Stretched captures line up.** A stretch that is the same in every LR frame is measured and followed, frames that still don't line up are set aside, and far fewer good frames are. | [09 Stretched captures](docs/changes/09-stretched-captures.md) |
| 20 Dec 2026 | 1.0.0 | Claude | **A package for other PCs.** One zip that sets itself up on the first start, with GPU alignment as a choice. | [08 Package](docs/changes/08-package.md) |
| 20 Dec 2026 | 1.0.0 | Claude | **Pairs that show different things are set aside.** Credits in another font, changed title cards, missing objects. | [07 Different picture check](docs/changes/07-different-picture-check.md) |
| 20 Dec 2026 | 1.0.0 | Claude | **The Queue page.** New page order, an animated frame, elevator music, and nothing tied to one computer. | [06 Queue, music and animation](docs/changes/06-queue-music-animation.md) |
| 20 Dec 2026 | 1.0.0 | Claude | **Everything from the code review is fixed.** Validation frames no longer leak into training, runs never mix, sync handles difficult episodes better, 4K fits in memory, and only this app's own page can control it. | [05 Review fixes](docs/changes/05-review-fixes.md) |
| 20 Dec 2026 | 1.0.0 | Claude | **Warped frames fixed.** HR frames are no longer bent, and no longer sit half a pixel off. | [04 Warped frames](docs/changes/04-warped-frames.md) |
| 20 Dec 2026 | 1.0.0 | Claude | **New look.** Light design, new icon, five simple steps, and fewer screens to think about. | [03 Redesign](docs/changes/03-redesign.md) |
| 20 Dec 2026 | 1.0.0 | Claude | **A video that fails is shown and skipped.** The rest of the batch carries on. | [02 Skip failed videos](docs/changes/02-skip-failed-videos.md) |
| 20 Dec 2026 | 1.0.0 | Claude | **Better defaults, batch sync, one-click pipeline.** The five changes asked for first. | [01 Defaults, sync and full pipeline](docs/changes/01-defaults-sync-and-full-pipeline.md) |
| 19 Dec 2026 | 1.0.0 | Antigravity | **Original FrameAligner built from first principles from SRDC9.** Zero external CLI tools (in-process PyAV), 3-layer piecewise + blind sync and mutual-FOV solver, single-pass streaming sampler with live blend gate, ground-up sub-pixel aligner (SIFT/ORB → ECC → DIS/RAFT), unified ghost/border QC, SRDC9-faithful colour regrade and Pareto curation/tiling, and Local Web Studio. | [00 Original FrameAligner](docs/changes/00-original-framealigner.md) |

The review itself, with the state of each finding: [Code review, 20 December 2026](docs/code-review-2026-12-20.md).

## Adding to this log

1. Copy the newest page in `docs/changes`, give it the next number, record the **Owner**, and write what changed, why, and how it was checked.
2. Add a row at the top of the table above.
3. Commit the code and the page together.
