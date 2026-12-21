# Plan: FrameAligner 2.0 — Dataset Manager ("Plex for SR Datasets")

Written 21 December 2026, after completing FrameAligner 1.6.0 and auditing `F:\Datasets` (**1,124.57 GB, 1,555,576 files, 54 top-level entries**).
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

---

## What the Real-World Audit (`F:\Datasets`) Revealed

Scanning `F:\Datasets` made it clear why a naive `HR + LR` browser would fail on real SR libraries, and showed exactly what this manager needs to solve:

1. **Datasets are multi-track, not single `(HR, LR)` pairs.**
   A single show commonly holds 5–12 processed variations with completely custom names:
   - HR variations: `HR`, `HR Originals`, `HR w. Less Grain`, `1xHR w. Less Grain`, `HR_Scunet`, `HR_Degrained`, `HR_DENOISED_BLEND`, `HR_DENOISED_BLEND_DARKENED_CONTRAST`, `HR_THIN`, `GT (Denoise + Line Treatment)`, `bd_cc`, `ProRes_aligned_cc`, `AppleMusic_4K_aligned_cc`, `HR_final_ColorMatchONLY_parsed_raw`.
   - LR variations: `LR`, `LR_HRColor`, `LR_HRColor_Thin`, `LR_THICK`, `LR_Overexposed_high`, `1xLR`, `2XLR`, `4xLR`, `dvd`, `Worldclips_DVD`, `LR_raw (SORTED!)`.
   - Same folder holding multiple scales (`DBZ Scans`: `HR`, `2XLR`, `4xLR`, `HR_2x`; `Angels Egg`: `1xHR w. Less Grain`, `HR w. Less Grain`, `LR`).
2. **Five distinct folder topologies exist side-by-side:**
   - Flat single title (`Sherlock Hound/{HR, LR, LR_HRColor}`)
   - Double-wrapped single title (`Angel_Cop/Output_Merged/...`, `Transformers Screener/Transformers Screener/...`, `Video/Selena Gomez.../Selena Gomez...`)
   - Multi-title collection folder (`Disney/{alice, bambi, cinderella, dumbo, pan, sleeping, snow}`, `Comic/{Batman Year One, Daredevil, DuckTales, ...}`, `Miyazaki/{LUP - ..., SH/...}`)
   - Per-episode folders (`X-Men/{01 - FINAL, 02 - FINAL, ...}`, 61 GB)
   - Pre-merged composite/training mixes (`Truescale_v2` 117 GB, `Truescale_v3` 32 GB, `Truescale_v4` 35 GB, `BigModel` 60 GB, `CelAnimeV1` 50 GB, `Pooh_Combined` 47 GB, `bndl` 18 GB)
3. **Hundreds of GB of immediately visible waste and real structural bugs:**
   - **72+ GB of leftover archives** alongside extracted folders (`train.zip` 50.05 GB, `bndl_animefilm_dataset.zip` 5.50 GB, `AMNdataset_2.zip` 0.22 GB, `Video/Composite-...-001.zip` 1.57 GB), *mixed with unique unextracted archives* (`GT4&4.5dataset.zip` 7.03 GB, `cellhellv1_dataset.zip` 4.80 GB, `Video/*.rar` 15.65 GB) that have **no** extracted counterpart on disk.
   - **Backup & debug clutter:** `Overlay/` renders (29.62 GB across 6 folders), `Angel_Cop/Output_Merged/TILES_BK` (5.85 GB, 23,150 tiles), `CRYST/Output_Merged_Backup` (3.18 GB — unexpectedly containing 335 `Bella` frames!), superseded SRDC9 `3_ALIGNED` checkpoints (`VBL` 7.10 GB, `CRYST` 1.55 GB — whereas `Cleo`'s `3_ALIGNED` is its **only** copy with no `Output_Merged`!), `X-Men/*/removed/` (1.77 GB), `SlamDunk` `flagged_dupes`/`quarantine` (0.54 GB), `Goof Troop/New folder`, empty `DBZ/1xHR`, macOS AppleDouble `._*.mkv`.
   - **Same show repeated across many folders:** Pooh across 6+ folders (~87 GB), Truescale v2/v3/v4 (~184 GB, with v3 a 99.98% subset of v4), Sherlock Hound inside both `Sherlock Hound` and `Miyazaki/SH`, Lupin across 4 folders, `AnimePrime` 100% inside `PORK`, `AnimeSuper` 99.95% redundant with its component shows, `The Phantom` 99.8% duplicated inside `Comic/Phantom/Matched`, and `Comic` internally duplicating its 4 shows three times.
   - **Real broken pairs, format traps & silent leakage:**
     - Broken/partial/foreign tracks: `Lupin Real Pairs` (`HR` 2,859 vs `LR` 4,276 = 1,417 orphan LRs), `Disney/*` count mismatches + true non-integer/anamorphic scales across all 7 movies, `PORK` (`HR` 2,635 vs `LR` 4,181), `DBZ Scans` (`HR_2x`/`LR` missing 919 of 4,197 frames), `Street Fighter` (`HR_DENOISED_BLEND` 451 vs `HR_Tile` 4,766), `Lupin 3 TV/HR_out_denoised_darkened_SCUNet_Median` (12,227 files = exact 100% copy of `Pooh_Combined`'s Median track sitting next to 3,452 `LR_out`!), `Truescale_v3/VAL` (6 HR vs 15 LR).
     - Format & corruption traps: 0-byte corrupt PNG inside `CelAnimeV1/lr/` (intact copy still inside `train.zip`!), 9,690 uncompressed 32-bit BMPs misnamed as `.png` in `Truescale_v2/HR_ScuNet_Crop_Grain` (23.1 GB!), 16-bit PNGs across all 61.3 GB of `X-Men` (which also hides a separate show `ElDorado`), 868 RGBA PNGs mixed into RGB `bndl/HR` (while `bndl/LR` is RGB), 100% RGBA in `LDVD` (where `HR_degrained` is half-res `96×96`!), and mixed RGB+RGBA in `LDVDPOOH`.
     - Silent renamed TRAIN/VAL leakage: 6 SRDC9/FrameAligner exports (`VBL`, `Angel_Cop`, `Project AKO V2`, `Goof Troop`, `SlamDunk`, `CRYST`) renamed validation frames to `val_001.png..val_008.png` and copied them from `HR/` — 0% filename overlap, yet **pHash Hamming distance = `0`**! Plus exact duplicate `Comic/Daredevil/VAL/HR/DD_00003.png`.
4. **Unrecoverable context requires human-in-the-loop ingestion.**
   No script can know that `VBL` or `CRYST` or `PORK` corresponds to a specific title, whether a folder came from an NTSC LaserDisc vs DVD vs 35mm film scan, or why `HR_DENOISED_BLEND_FIXES` exists—so ingestion must combine smart auto-detection with a fast, pleasant visual triage routine.

---

## Deep Audit Learnings & Hard Engineering Rules (v2.0–2.2)

Running a full read-only deep audit of `F:\Datasets` before writing v2.0 code exposed eight concrete failure modes that naive implementations would hit:

1. **Always compute scale ratios *pairwise on matched filenames*, never by dividing track mode dimensions.**
   Because auto-crop produces per-frame variable dimensions in 257/458 folders, dividing `mode(HR)` by `mode(LR)` creates false-positive non-integer/anamorphic errors on ~20 healthy datasets. Pairwise matching cleanly separates exact `1×`/`2×`/`4×` datasets from genuinely non-integer/anamorphic ones (all 7 `Disney/*` movies). Also verify scale from headers rather than folder names: `Video/` (`bd_cc`↔`dvd`, `ProRes_aligned_cc`↔`Worldclips_DVD`) proved to be **`1×` restoration**, not `2×`.
2. **Model Co-Paired Track Pools (connected components), not a single anchor per folder.**
   Real folders routinely hold 2+ disjoint filename pools at the same directory level: full frames alongside `_x_y` tiles (`Goof Troop`, `VBL`, `Violent Joe`, `Street Fighter`, `Truescale_v2`), parallel suffix-forked pairs (`X-Men/*` `_Filtered` vs `_Raw`), multi-source subsets (`Celine Dion` `bd_cc`+`dvd` vs `AppleMusic_4K`+`Worldclips_DVD`), or hybrid collection+mix roots (`Miyazaki/`). Stage A must cluster tracks by filename-stem overlap into Pools and elect one anchor per Pool.
3. **Never flag checkpoints/backups as reclaimable without proving a superseding sibling exists.**
   `Cleo` has `Output/cleo_{1,2,3}/3_ALIGNED` with **no** `Output_Merged`, and `CRYST/Output_Merged_Backup` contains `Bella` frames plus unique degrained variants. Cleanup Advisor must verify coverage against a sibling `Output_Merged` (or canonical counterpart) before marking any `3_ALIGNED` or `*_Backup` folder safe to reclaim.
4. **Always inspect archive central directories (and verify extracted health) before recommending archive deletion.**
   `zipfile` central-directory inspection separates already-extracted duplicates (`train.zip`, `bndl_animefilm_dataset.zip`, `AMNdataset_2.zip`) from unique unextracted datasets (`GT4&4.5dataset.zip`, `cellhellv1_dataset.zip`, `Video/*.rar`) in milliseconds — and caught that `train.zip` holds the intact 74 KB copy of the single 0-byte corrupt PNG in `CelAnimeV1/lr/` (repair *before* recycling!).
5. **Health Auditor must check magic bytes, bit depth, channel parity, 0-byte files, and huge-scan safety.**
   Detect: (a) 0-byte / unreadable images, (b) magic-byte vs extension mismatches (BMP saved as `.png` wasting 3× disk), (c) 16-bit PNGs (`RGB-16b`) vs 8-bit, (d) HR/LR channel mismatches (`RGBA` mixed into `HR` while `LR` is `RGB`), and (e) misnamed half-res HR tracks (`LDVD/HR_degrained` is `96×96`). Also disable Pillow's `MAX_IMAGE_PIXELS` bomb cap (or use pure binary header parsing) so 600 dpi poster/jacket scans (`7800×10483` in `D:\Laserdisc Scans\Posters`) don't throw false `DecompressionBombError` failures.
6. **TRAIN/VAL leakage checks MUST use perceptual hashing (not filenames alone).**
   Renamed `val_001.png` files evade filename checks completely; 64-bit DCT pHash (`<= 4`) caught exact `d=0` leaks across 6 datasets. FrameAligner's v2.0 export pipeline should also enforce move/exclude semantics when creating `VAL/`.
7. **Recognize nested archives & stray non-dataset junk.**
   Handle `.rar`-inside-`.zip` (`Video/Composite-*.zip`), macOS AppleDouble `._*` files, `Thumbs.db`, empty directories, and hidden unrelated shows inside an episode folder (`X-Men/ElDorado`).
8. **Zero-copy NTFS hardlinks + `traiNNer-redux` native multi-root YAML lists have huge upside.**
   `F:\Datasets` currently uses `0` NTFS hardlinks despite massive cross-mix duplication (`Truescale`, `Pooh_Combined`, `BigModel`, `AnimeSuper`, `Comic`). Inspecting real `F:\traiNNer Experiments\*.yml` configs also showed that `traiNNer-redux` natively accepts parallel folder lists (`dataroot_gt: [path1, path2, ...]` / `dataroot_lq: [path1, path2, ...]`) and that active training runs off an NVMe SSD (`D:\Animefilm`, `D:\CelPrime`, `D:\FIZZ`, `D:\Comics`) while `F:\` acts as the 20 TB archive.
9. **Distinguish Paired Video Source Folders from Image Datasets (and support VSR + `3×` + Film/Font types).**
   Scanning all of `F:\` revealed **880 GB across 9 folders** (`Pooh Paired Videos`, `NGE`, `SD`, `Nadia`, `Transformers`, `KOR`, `Laserdisc Datasets`, `Robinhood`, `Jayce`) containing `HR/`+`LR/` subfolders full of `.mkv`/`.mp4` **videos** (0 images). Stage A must classify these as **"Ready-to-Align Video Source Pairs"** (with one-click *Create FrameAligner Project*), not broken image datasets. Real libraries also include **VSR multi-frame sequence datasets** (`F:\VSR Datasets`, `seq*_frame*.png`), **`3×` scale** (`F:\Wallace` `720`/`240`), **1× film-grain packs** bundled alongside `.pth` `trainings/` (`F:\16mm`, `35mm`, `70mm`), and **subtitle/font datasets** (`16mm\fonts`).
10. **Expanded SRDC9/pipeline clutter tokens & Windows HDD `os.scandir` rule.**
    Outside `F:\Datasets`, ~57 GB of intermediate clutter sits in `1_EXTRACTED/`, `2_MATCHED/`, `EXTRACTED/`, `MATCHED/`, `__temp/`, `_GHOSTED/`, and VSR `*/Q/` quarantine folders. Indexing on Windows HDDs must strictly use `os.scandir` (`entry.stat().st_size` — 4s for 1.5M files) and **never** `os.walk` + `os.path.getsize` (which is 50× slower due to per-file Win32 stat syscalls).

---

## Core Design Principles

1. **Studio ↔ Library in one app:** One top-level switch in FrameAligner's header: **Studio** (create datasets) ↔ **Library** (browse, ingest, audit, reclaim space, build `traiNNer-redux` mixes). Shows **both** active FrameAligner projects and finished/legacy datasets on the shelf (filterable).
2. **Non-destructive & offline-drive aware:** Uses fast Windows `os.scandir` indexing (scans 1.5M files in ~17s) into a local SQLite catalog (`~/.framealigner_library.db`). Tracks drives by volume serial/label so unplugged external drives remain browsable with an **Offline** badge.
3. **Track-based data model (not rigid `HR`/`LR`):** Every dataset owns a list of **Tracks** (subfolders), each with a **Role** (`hr`, `lr`, `val_hr`, `val_lr`, `tiles_hr`, `tiles_lr`, `overlay`, `backup`, `removed`, `ignore`), measured resolution & scale ratio, filename overlap %, and composable **Processing Tags** (`original`, `denoised`, `degrained`, `scunet`, `median`, `blend`, `line-darken`, `thin`, `thick`, `color-matched`, `contrast`, `decontrast`, `sharpened`, `soft`, `overexposed`, etc.)—supporting any user nomenclature.
4. **Zero new heavy dependencies:** Python stdlib `sqlite3`, `os.scandir`, `os.link` (NTFS hardlinks), Windows Recycle Bin (`ctypes`), and existing OpenCV/NumPy + React 4-theme UI. No cold-storage recompression bloat.

---

## Feature Architecture

### 1. Rich Self-Describing Metadata for FrameAligner Exports (`dataset.json`)
Starting in **v2.0.0**, every FrameAligner export writes a rich `dataset.json` alongside `manifest.json` (and active projects store the same metadata in `project.json`), capturing everything FrameAligner already knows:
- **Work identity:** Clean movie/TV show title, content category (`Anime Movie`, `Anime TV`, `Cartoon`, `Live Action`, `Comic`, `Music Video`, `CGI`, `Composite Mix`), optional release year / edition / notes.
- **Source MediaInfo (via PyAV, zero ffprobe):** For both LR and HR source videos—codec, resolution, DAR/SAR, fps, bit depth / pixel format, interlaced vs progressive, HDR transfer/colorspace, duration, and measured capture stretch (`distortion` max px).
- **Source & Degradation Profile:** Origin tags (`LaserDisc`, `DVD`, `VHS`, `Broadcast`, `Screener`, `Blu-ray`, `4K UHD`, `Web-DL`, `Film Scan`) + degradation chips (`interlaced`, `telecine`, `dot-crawl`, `rainbowing`, `film-grain`, `analog-stretch`, `haloing`, `overexposed`, `blocking`, `soft`).
- **Track Registry:** Every exported subfolder (`HR`, `LR`, `LR_HRColor`, `HR_LRColor`, `TILES/*`, `VAL/*`) with role, scale, pixel format, frame count, and processing operations.
- **Provenance & Quality:** FrameAligner version, aligner method (`DIS`/`RAFT`), distortion correction, QC kept/quarantined counts, AI check pass rate, and sharpness stats.

When a FrameAligner export is scanned by the Library, it ingests **100% automatically with zero manual entry**.

### 2. Guided Ingestion Inbox (For Legacy & Unorganized Folders)
For existing folders without `dataset.json` (like the 54 entries in `F:\Datasets`), ingestion is a two-stage pipeline:

- **Stage A — Fast Automatic Pre-Analysis (recovers everything knowable from disk):**
  - Walks watched roots with `os.scandir` and detects candidate roots (flat, wrapped `Output_Merged/`, multi-title parents like `Disney/`, episode sets like `X-Men/01 - FINAL`, and loose `.zip`/`.rar` archives).
  - Reads image headers + magic bytes only (PNG `IHDR` / JPEG `SOF` / BMP / WebP — milliseconds per folder) and computes **pairwise exact dimensions & scale ratios on matched filenames** (avoiding false-positive scale errors on variable-crop datasets, while accurately detecting `1×` vs `2×` vs `4×` and true non-integer/anamorphic pairs like `Disney/*` or `Video/`'s `1×` `bd_cc`↔`dvd` and `ProRes_aligned_cc`↔`Worldclips_DVD`).
  - Clusters sibling folders into **Co-Paired Track Pools** via filename-stem overlap %—so full-frame pools, sibling `_x_y` tile pools, and suffix-forked `_Filtered`/`_Raw` pools are each paired cleanly while immediately flagging orphan mismatches, partial runs (`451 / 4,766`), and foreign/misfiled tracks (`12,227` vs `3,452`).
  - Pre-guesses **Role** and **Processing Tags** from folder name tokens (`scunet`, `degrained`, `denoised`, `blend`, `darkened`, `thin`, `thick`, `hrcolor`, `cc`, `less grain`, `tile`, `val`, `overlay`, `bk`, `backup`, `removed`) as editable suggestions.
  - Grabs a **6-frame visual thumbnail strip** so you recognize the show at a glance—even when the folder is named `VBL`, `CRYST`, `PORK`, or `LDVD`.

- **Stage B — Fast Inbox Triage UI (keyboard-friendly, ~10–15 seconds per dataset):**
  - Displays one clean card per unreviewed candidate with the 6-frame preview strip:
    1. **Structure action:**
       - `Single dataset` (default)
       - `Split into child datasets` (e.g. `Disney` → 7 separate movies, `Comic` → Batman / Daredevil / DuckTales)
       - `Group episodes as one dataset` (e.g. `X-Men/01 - FINAL..N - FINAL` → one `X-Men` dataset)
       - `Mark as Composite / Training Mix` (e.g. `Truescale_v4`, `BigModel`, `CelAnimeV1`)
       - `Archive / Ignore` (e.g. `.zip` files or temp scratch folders)
    2. **Identity & Source:** Clean title (editable), category, source pair (`LD → BD`, `DVD → BD`, `Film Scan`, etc.), degradation chips, quality tier (`Gold` / `Silver` / `Needs work`), freeform notes.
    3. **Track Table:** Shows every subfolder with image count, resolution, scale vs anchor HR, filename overlap %, suggested Role dropdown, and clickable Processing Tag chips. One click to flag clutter subfolders (`Overlay`, `TILES_BK`, `Output_Merged_Backup`, `removed`) as **Reclaimable**.
  - **Persistence:** Saves to SQLite immediately and optionally writes a clean `dataset.json` sidecar inside the folder (controlled by a setting, on by default so metadata travels with the dataset if you move drives or reinstall).
  - **Keyboard flow:** `Enter` saves & advances to the next inbox item; `S` skips for later; bulk-apply tags across multiple datasets.

### 3. Plex-Style Visual Shelf & Detail Inspector
- **Unified shelf:** Shows **both** active FrameAligner projects (badge: `Project`) and finished/ingested datasets (badge: `Dataset` or `Composite Mix`), filterable by type, drive, online/offline status, scale (`1×`, `2×`, `4×`), category, source type, degradations, available track processing tags (e.g., *"has `scunet` + `LR_HRColor`"*), and health status.
- **Detail view:** Cover banner, full MediaInfo & degradation badges, interactive **Track Matrix** (pick any HR track + any LR track from the dataset to instantly Wipe/Flicker compare them side by side!), health warnings, and one-click **Open in Studio** (for active projects) or **Add to Training Mix**.

### 4. Storage Map, Cleanup Advisor & Cross-Dataset Dedupe
Built directly around what we found eating 1.12 TB on `F:\Datasets`:
- **Per-drive storage breakdown:** Clean bars showing space by category:
  - Active datasets (full frames vs tiles vs validation)
  - Active FrameAligner projects (`aligned`, `quarantine`, `previous/`, `_cache`)
  - **Reclaimable clutter:**
    - Unpacked/duplicate `.zip`/`.rar` archives next to extracted folders
    - `Overlay/` debug folders, `TILES_BK` / `*_Backup` folders, SRDC9 `3_ALIGNED` checkpoints, `removed/` folders
    - FrameAligner `pairs/*/previous/` old runs & stale `_cache/`
- **Safe Cleanup Advisor:** Always shows exact folders, file counts, and GB freed before doing anything; sends to the **Windows Recycle Bin** by default (permanent delete requires explicit confirmation).
- **Cross-dataset duplicate & overlap detector:** Samples 64-bit DCT pHashes across all indexed datasets to surface overlapping titles (e.g. the 6 Pooh folders, `Sherlock Hound` vs `Miyazaki/SH`, `Truescale v2/v3/v4`, `Project AKO` v1 vs v2), showing side-by-side frame counts, resolutions, sharpness, and disk sizes so you can confidently retire redundant copies.
- **Verified Move-to-Drive:** Relocate any dataset from a full SSD to an archive HDD (`copy → verify file count & sizes/hashes → update SQLite catalog → remove source`), never leaving broken paths or partial copies.

### 5. Dataset Health & Integrity Auditor
Runs on any dataset (or track pair) in your Library:
- **Pairing check:** Flags orphan LR/HR files (e.g. `Lupin Real Pairs` 1,417 orphans, `Disney/*` mismatches, `Truescale_v3/VAL` 6 vs 15), partial variant tracks (`451` vs `4,789`), and foreign misfiled tracks (`12,227` vs `3,452`).
- **Image & geometry check:** Corrupt/0-byte/unreadable files, magic-byte vs extension mismatches (e.g. BMP saved as `.png`), pairwise non-integer or anamorphic scale ratios, mixed scales inside one track, 16-bit PNGs, and HR/LR channel mismatches (e.g. `RGBA` mixed into `HR` while `LR` is `RGB`).
- **TRAIN / VAL leakage check:** Exact hash + 64-bit pHash (`<= 4`) check confirming zero validation frames appear inside training tracks.
- **Internal duplicate inflation check:** Flags datasets with high internal repetition (e.g., un-skipped anime OP/EDs).
- **Safe Repair:** Moves broken/orphan/leaked files into a clearly named `_quarantine_audit/` subfolder (never silently deletes).

### 6. Training Mix Builder for `traiNNer-redux` (Zero-Copy Staging)
- **Playlist-style Mixes:** Build named training mixes (e.g., `2x_CelAnime_v5`) by picking any combination of datasets **and choosing the exact HR + LR track from each dataset** (e.g., `Angel_Cop: HR_Denoised_Blend + LR_HRColor_Thin` + `Vampire Hunter D: HR_Denoised_Blended + LR_HRColor_Thin` + `Goof Troop: HR_DENOISED_BLEND + LR_OUT_HRColor_Thin`).
- **Strict filename intersection & scale guard:** Automatically pairs only matching filenames within each chosen `(HR track, LR track)` and refuses mismatched scales before staging.
- **Per-show balancing:** Set max frame/tile caps or percentage weights per show so a 50,000-frame mega-pack doesn't drown out a 1,000-frame film.
- **Leak-free combined `VAL` split:** Pulls validation pairs from each dataset's `VAL` (or holds out diverse pairs via pHash) and guarantees zero overlap with staged training pairs.
- **Two staging modes matching real `traiNNer-redux` workflows:**
  1. **Direct Multi-Root YAML (0 bytes, instant):** Emits `traiNNer-redux` native list syntax (`dataroot_gt: [path1, path2, ...]`, `dataroot_lq: [path1, path2, ...]`) directly referencing each chosen track — ideal when no per-show capping or orphan-filtering is needed, even across `D:\` and `F:\`.
  2. **Hardlink / SSD Staged Mix:** Materializes `train_gt/`, `train_lq/`, `val_gt/`, `val_lq/` using NTFS hardlinks (`0 bytes` extra space on the same volume) when balancing/capping or filtering orphans, or verified copy-to-SSD staging when promoting a mix from archive HDD (`F:\`) to active NVMe training (`D:\`).
- **`traiNNer-redux` YAML export:** Generates a ready-to-paste `datasets:` block (`train` + `val` with `dataroot_gt: [...]`, `dataroot_lq: [...]`, `name`, `type: pairedimagedataset`, `lq_size`, exact `scale`, and dataset notes) plus saves a **Mix Snapshot** (`mix_manifest.json`) in the Library so you always know which exact datasets, tracks, and frame counts trained every model!

---

## Phased Delivery Roadmap (v2.0 → v2.3)

| Step | Version | Focus | What you get |
|---|---|---|---|
| **1** | **2.0.0** | **Rich Metadata, Fast Catalog, Guided Ingestion & Visual Shelf** | Enriched `dataset.json` emitted by FrameAligner (source MediaInfo, title, degradations, tracks); top-level **Studio ↔ Library** switch; multi-drive `os.scandir` SQLite catalog with offline drive badges; Guided Ingestion Inbox (auto-scale/overlap detection, 6-frame strip, Split/Group/Mix/Track mapping); unified Plex-style shelf (both active projects and datasets) with Track-vs-Track inline Wipe compare. |
| **2** | **2.1.0** | **Storage Map, Safe Cleanup & Cross-Dataset Overlap Finder** | Per-drive storage breakdown (datasets vs projects vs clutter); Cleanup Advisor flagging archives, `Overlay/`, `*_BK`/`*_Backup`, `previous/`, `removed/`, SRDC9 `3_ALIGNED`, sending safely to Windows Recycle Bin; cross-dataset pHash overlap/duplicate comparison; verified Move-to-Drive tool. |
| **3** | **2.2.0** | **Dataset Health Auditor & Safe Repair** | One-click integrity audit on any dataset/track pair: orphan pairs, partial/foreign tracks, corrupt images, non-integer/mixed scales, TRAIN/VAL pHash leakage, internal duplicate inflation, and non-destructive repair. |
| **4** | **2.3.0** | **`traiNNer-redux` Training Mix Builder & Lineage** | Track-level multi-dataset Mix playlists with per-show balancing, zero-copy NTFS hardlink staging, leak-free combined `VAL`, ready-to-paste `traiNNer-redux` YAML export, and model training lineage history. |
