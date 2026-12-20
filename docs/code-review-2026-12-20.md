# Code review, 20 December 2026

A full read of FrameAligner, with each problem reproduced before it was reported. All of them are fixed.
[05 Review fixes](changes/05-review-fixes.md) describes the result. `auto_ivtc.py` was not part of the review and is unchanged.

| # | Finding | How it showed | State | Test |
|---|---|---|---|---|
| 1 | Sync can lock on to a repeated drawing | Episode 09: 1.8 s instead of 3.3 s | Fixed | `test_small_edits_split_the_timeline_and_strays_do_not`, `test_sync_finds_an_edit` |
| 2 | Validation images also in training | 6 of 6 | Fixed | `test_validation_frames_are_not_in_training` |
| 3 | Frames from an earlier run mix in | Old files stayed in `aligned` and were exported | Fixed | `test_new_run_moves_the_old_frames_aside`, `test_only_frames_recorded_as_kept_are_exported` |
| 4 | Scale setting changed after aligning | LR and HR tiles showed different areas | Fixed | `test_scale_comes_from_the_images_not_the_setting`, `test_mixed_scales_are_refused_with_the_names` |
| 5 | Old sync reused after changing crop or resize | Crop of 440×620 instead of 417×604 | Fixed | `test_sync_is_dropped_when_cropping_or_resizing_changes` |
| 6 | Other websites could use the app | Any image on disk could be read | Fixed | `test_other_websites_are_refused`, `test_only_frames_of_the_project_can_be_read` |
| 7 | Frame list damaged by quick clicks | 12 quick quarantines, project could not be opened | Fixed | `test_quick_quarantines_all_count`, `test_damaged_records_are_rebuilt_from_the_images` |
| 8 | Failed saves ignored | A full disk went unnoticed | Fixed | `test_an_image_that_cannot_be_saved_is_an_error` |
| 9 | 4K runs out of memory | Stopped by the system; about 11 GB needed by calculation | Fixed | `test_memory_budget_shortens_the_buffer` |
| 10 | Dark scenes cropped as borders | 140 of 640 columns lost | Fixed | `test_dark_scenes_are_not_mistaken_for_borders` |
| 11 | Deinterlaced frames at the wrong time | Asked for 4 to 6 s, got nothing | Fixed | `test_deinterlaced_frames_keep_their_time` |
| 12 | Regraded set smaller than the LR set | 12 of 24 images | Fixed | `test_every_frame_gets_every_image_set_that_is_on` |

## Smaller ones, also fixed

| Finding | Test |
|---|---|
| Stop reported "Cancelled" after the export had finished, and did nothing during sync | `test_stop_is_honest` |
| HD video without a colour tag read with the SD formula | `test_untagged_colour_follows_the_picture_size` |
| One HDR curve used for both kinds of HDR, wide colours not converted | `test_hdr_curves_and_colours` |
| Opening any folder turned it into a project | `test_looking_creates_nothing` |
| A damaged `project.json` gave an unexplained error | `test_damaged_project_file_uses_the_backup`, `test_unreadable_project_is_listed_with_the_reason` |
| A setting that did nothing (`max_black_border_ratio`) | `test_every_setting_is_used` |
| Files without a partner were silently left out | `test_scan_names_the_files_left_over` |
| Sync preview ignored changed settings | `test_preview_follows_settings` |
| Last edits lost when closing the page or switching project | Browser walkthrough |
| Quarantining a frame twice in quick succession | Browser walkthrough |
| No git, tests only for part of the app | 53 tests, run with `python -m pytest tests` |

## Found while fixing

| Finding | Test |
|---|---|
| A crafted address could read files outside the web folder | `test_only_frames_of_the_project_can_be_read` |
| Regrade limits were looser than in SRDC9 | `test_regrade_falls_back_when_a_frame_has_too_few_colours` |
| Frames that can't be measured were ranked as average | `test_ranking_puts_unmeasurable_frames_last` |
| The colour blend cutoff was shown while its check could not be switched on | The check has a switch now |
| One missing file stopped a batch before it began | `test_full_pipeline_skips_the_broken_video_and_exports` covers a broken file |
