"""
Strongly-typed configuration models and presets for FrameAligner.
Replaces SRDC9's 1,257-line config.py with structured JSON-serializable schemas.
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field, model_validator


class VideoPairSpec(BaseModel):
    """One LR/HR video pair (or time-bounded chunk) to process."""
    id: str
    name: str
    lr_path: str
    hr_path: str
    lr_start: Optional[float] = None   # seconds; None = start
    lr_end: Optional[float] = None     # seconds; None = end
    hr_start: Optional[float] = None   # seconds; None = start
    hr_end: Optional[float] = None     # seconds; None = end
    offset_hint: Optional[float] = None  # optional HR - LR seconds hint
    enabled: bool = True


class PreprocessConfig(BaseModel):
    """In-process video decoding & preprocessing settings."""
    deinterlace_mode: Literal["none", "auto", "lr", "hr", "both"] = "auto"
    deinterlace_filter: Literal["bwdif", "yadif"] = "bwdif"
    chroma_upsample_lanczos: bool = True
    hdr_tonemap_mode: Literal["none", "auto", "lr", "hr", "both"] = "auto"

    # Border cropping (applied BEFORE LR aspect resize)
    crop_black_borders: bool = True
    black_threshold: int = 16
    crop_white_borders: bool = False
    white_threshold: int = 240
    border_probe_samples: int = 16
    min_content_dim: int = 200

    # Optional LR aspect/dimension normalization (never touches HR)
    lr_resize_mode: Literal["none", "dimensions", "aspect_ratio", "width_only"] = "none"
    lr_resize_width: int = 720
    lr_resize_height: int = 540
    lr_resize_aspect: str = "4:3"
    lr_resize_aspect_base: Literal["height", "width"] = "height"
    lr_resize_scaler: Literal["bilinear", "bicubic", "lanczos", "area"] = "bilinear"


class SyncConfig(BaseModel):
    """Piecewise temporal timeline sync + mutual-FOV spatial registration."""
    mode: Literal["auto", "fast", "blind"] = "auto"
    probe_count: int = 18                 # anchor probes across LR
    fast_search_window_sec: float = 30.0  # initial local window
    expanded_search_window_sec: float = 150.0
    bisect_jump_threshold_sec: float = 0.50
    bisect_max_depth: int = 4
    min_anchor_ncc: float = 0.65

    # Blind global acquisition settings (used when clocks don't align)
    blind_burst_count: int = 10
    blind_burst_frames: int = 6
    blind_burst_step_sec: float = 1.0
    blind_hr_index_step_sec: float = 2.0
    blind_rate_min: float = 0.94          # handles PAL <-> NTSC inverse
    blind_rate_max: float = 1.06          # handles PAL 4.27% speedup

    # Mutual-FOV spatial alignment
    enable_mutual_fov: bool = True
    spatial_samples: int = 12

    # Cross-episode repeated OP/ED skipping
    skip_repeated_sections: bool = True


class SamplingConfig(BaseModel):
    """Single-side LR frame sampling + exact HR local-window frame matching."""
    mode: Literal["scene", "interval"] = "scene"
    scene_threshold: float = 0.22         # normalized mean abs luma diff / histogram diff
    min_scene_gap_sec: float = 0.35       # avoid bursts on slow fades
    interval_sec: float = 1.0             # used when mode == 'interval'
    max_frames_per_pair: int = 0          # 0 = unlimited

    # In-memory low-info filter
    enable_low_info_filter: bool = True
    low_info_variance_min: float = 90.0
    low_info_detail_min: float = 3.5      # mean |Laplacian| at 256p
    low_info_require_both: bool = True

    # In-memory 64-bit DCT pHash deduplication
    phash_dedupe_threshold: int = 4       # -1 = disabled

    # Exact HR matching
    hr_window_sec: float = 1.8            # +- seconds decoded around predicted t_hr
    match_min_ncc: float = 0.68
    fine_radius_frames: int = 4           # +- frames for local p95-block disambiguation
    enable_live_blend_gate: bool = True   # 3-frame temporal mix check in RAM
    live_blend_gain_threshold: float = 1.20
    live_blend_min_alpha: float = 0.15


class AlignConfig(BaseModel):
    """Ground-up sub-pixel alignment engine (replaces ImgAlign)."""
    scale: int = 2                        # Integer HR/LR scale factor (1, 2, 3, 4)
    mode: Literal["warp_hr", "warp_lr"] = "warp_hr"  # warp_hr = Mode 0 (LR untouched!)
    geometric_model: Literal["scale_shift", "affine", "homography"] = "scale_shift"  # scale_shift corrects tilt when the pair needs it
    enable_ecc_refine: bool = True
    ecc_iterations: int = 60

    correct_distortion: bool = True       # undo a stretch that the LR transfer has in every frame

    # Local non-rigid refinement (analog capture weave / lens warp)
    flow_method: Literal["none", "dis", "raft"] = "dis"
    flow_smooth_sigma: float = 12.0       # smooths flow so cel lines don't bend locally
    flow_max_displacement_px: float = 8.0 # reject wild flow vectors
    raft_auto_stepdown: bool = True       # auto-fallback to lower res / DIS on flow tear

    # Warp quality gates
    max_flow_grad_range: float = 3.25
    max_flow_grad_std: float = 0.15
    min_post_align_ncc: float = 0.72
    min_lr_width: int = 256
    min_lr_height: int = 256


class QCConfig(BaseModel):
    """Unified post-alignment quality control & ghost/blend quarantine."""
    enable_ghost_check: bool = True
    ghost_quarantine: bool = True
    ghost_strong_alpha: float = 0.25      # >= quarantined
    ghost_light_alpha: float = 0.12       # >= flagged light
    ghost_quarantine_light: bool = False
    ghost_min_blocks: int = 3
    ghost_blur_sigma: float = 1.0
    ghost_block_px: int = 64
    ghost_max_shift: int = 24
    ghost_check_foreign: bool = True
    ghost_foreign_min_pct: float = 1.0
    ghost_check_color_consistency: bool = False
    ghost_color_share_thr: float = 0.16

    enable_content_check: bool = True     # LR and HR must show the same thing everywhere

    enable_lineup_check: bool = True      # every part of the picture must line up, not just most of it
    enable_ai_check: bool = False         # optional advisory local VLM check during full pipeline runs

    # Alignment artifact QC
    enable_artifact_qc: bool = True
    black_border_threshold: int = 10
    edge_std_threshold: float = 4.0


class ColorConfig(BaseModel):
    """Color / grade alignment variants."""
    enable_variants: bool = True
    variants: List[Literal["HR", "HR_LRColor", "LR_HRColor"]] = Field(
        default_factory=lambda: ["HR", "LR_HRColor"]
    )
    method: Literal["coupled_regrade", "lab_meanstd", "lab_pdf", "histogram", "reinhard"] = "coupled_regrade"
    preserve_luminance: bool = False      # for Lab/Reinhard methods
    edge_drop: float = 0.25               # for coupled_regrade
    use_tone_curves: bool = True          # for coupled_regrade


class CurationConfig(BaseModel):
    """Merging, multi-metric Pareto selection, tiling, and validation split."""
    naming_scheme: Literal["prefixed", "sequential", "hash"] = "prefixed"
    generate_manifest: bool = True

    # Multi-metric Pareto sharpness/cleanliness selection (sharp_select)
    enable_quality_ranking: bool = True
    keep_fraction: float = 0.80
    ranking_method: Literal["soft_pareto", "pareto", "mean"] = "soft_pareto"
    weight_edge_sharpness: float = 2.0
    weight_detail: float = 2.0
    weight_blockiness: float = 1.0
    weight_ringing: float = 1.0
    weight_noise: float = 1.0

    # Paired tiling
    enable_tiling: bool = True
    tile_mode: Literal["sharpness_nms", "grid"] = "sharpness_nms"
    hr_tile_size: int = 512               # LR tile = hr_tile_size // scale
    tile_stride: int = 64
    tile_overlap: int = 32                # for grid mode
    tile_min_distance: int = 0            # 0 = hr_tile_size // 2
    tile_max_per_image: int = 4
    tile_local_factor: float = 0.30
    tile_global_percentile: float = 25.0  # 0 = keep all NMS tiles

    # Cross-episode duplicate safety net at export
    dedupe_across_videos: bool = True
    cross_video_phash_threshold: int = 4
    cross_video_min_ncc: float = 0.90

    # Validation split
    create_validation_set: bool = True
    val_size: int = 12
    val_method: Literal["diversity", "uniform", "random"] = "diversity"
    val_min_phash_distance: int = 8


class PipelineConfig(BaseModel):
    """Complete project configuration."""
    settings_version: int = 2
    project_name: str = "Untitled Dataset"
    output_dir: str = ""
    export_dir: str = ""                  # empty = EXPORT_DATASET inside the project
    pairs: List[VideoPairSpec] = Field(default_factory=list)
    preprocess: PreprocessConfig = Field(default_factory=PreprocessConfig)
    sync: SyncConfig = Field(default_factory=SyncConfig)
    sampling: SamplingConfig = Field(default_factory=SamplingConfig)
    align: AlignConfig = Field(default_factory=AlignConfig)
    qc: QCConfig = Field(default_factory=QCConfig)
    color: ColorConfig = Field(default_factory=ColorConfig)
    curation: CurationConfig = Field(default_factory=CurationConfig)

    @model_validator(mode="before")
    @classmethod
    def _upgrade(cls, data):
        """Projects saved before version 2 move from the old default for edit jumps to the new one."""
        if isinstance(data, dict) and data.get("sync") and data.get("settings_version", 1) < 2:
            data = {**data, "settings_version": 2}
            if isinstance(data["sync"], dict) and data["sync"].get("bisect_jump_threshold_sec") == 1.2:
                data["sync"] = {**data["sync"], "bisect_jump_threshold_sec": 0.5}
        return data


def get_presets() -> Dict[str, dict]:
    """Curated 1-click presets covering common real-world workflows."""
    return {
        "anime_ld_bd": {
            "label": "Anime LD / DVD → Blu-ray",
            "description": "Cross-source analog/SD to HD anime: piecewise sync, mutual FOV, live blend gate, DIS/RAFT sub-pixel warp, ghost quarantine.",
            "config": PipelineConfig(
                preprocess=PreprocessConfig(deinterlace_mode="auto", crop_black_borders=True),
                sync=SyncConfig(mode="auto", enable_mutual_fov=True),
                sampling=SamplingConfig(mode="scene", scene_threshold=0.22, enable_live_blend_gate=True),
                align=AlignConfig(scale=2, mode="warp_hr", geometric_model="scale_shift", enable_ecc_refine=True, flow_method="dis"),
                qc=QCConfig(enable_ghost_check=True, ghost_quarantine=True),
                color=ColorConfig(enable_variants=True, variants=["HR", "LR_HRColor"], method="coupled_regrade"),
            ).model_dump(),
        },
        "anime_raft_precision": {
            "label": "Anime Analog (GPU RAFT Precision)",
            "description": "Maximum sub-pixel warp accuracy for film weave / tape wobble using GPU RAFT optical flow + coupled grade-neutral LR regrade.",
            "config": PipelineConfig(
                preprocess=PreprocessConfig(deinterlace_mode="auto", crop_black_borders=True),
                sync=SyncConfig(mode="auto", enable_mutual_fov=True),
                sampling=SamplingConfig(mode="scene", scene_threshold=0.20, enable_live_blend_gate=True),
                align=AlignConfig(scale=2, mode="warp_hr", geometric_model="scale_shift", enable_ecc_refine=True, flow_method="raft"),
                qc=QCConfig(enable_ghost_check=True, ghost_quarantine=True),
                color=ColorConfig(enable_variants=True, variants=["HR", "LR_HRColor"], method="coupled_regrade"),
            ).model_dump(),
        },
        "clean_digital": {
            "label": "Clean Digital / Web-DL → Blu-ray",
            "description": "Fast pipeline for progressive digital sources with minimal geometric distortion (Affine + ECC, no heavy flow).",
            "config": PipelineConfig(
                preprocess=PreprocessConfig(deinterlace_mode="none", crop_black_borders=True),
                sync=SyncConfig(mode="fast", enable_mutual_fov=True),
                sampling=SamplingConfig(mode="scene", scene_threshold=0.25, enable_live_blend_gate=False),
                align=AlignConfig(scale=2, mode="warp_hr", geometric_model="scale_shift", enable_ecc_refine=True, flow_method="none"),
                qc=QCConfig(enable_ghost_check=False, enable_artifact_qc=True),
            ).model_dump(),
        },
        "interlaced_broadcast": {
            "label": "Interlaced Broadcast / VHS / TV Capture",
            "description": "Forced bwdif deinterlacing on LR, strict blend & ghost quarantine, blind-capable sync for commercial breaks.",
            "config": PipelineConfig(
                preprocess=PreprocessConfig(deinterlace_mode="lr", deinterlace_filter="bwdif", crop_black_borders=True),
                sync=SyncConfig(mode="auto", enable_mutual_fov=True),
                sampling=SamplingConfig(mode="scene", scene_threshold=0.20, enable_live_blend_gate=True, live_blend_gain_threshold=1.15),
                align=AlignConfig(scale=2, mode="warp_hr", geometric_model="scale_shift", enable_ecc_refine=True, flow_method="dis"),
                qc=QCConfig(enable_ghost_check=True, ghost_quarantine=True, ghost_blur_sigma=1.4),
            ).model_dump(),
        },
        "hdr_4k": {
            "label": "4K UHD HDR → SDR Dataset",
            "description": "Automatic HDR-to-SDR Hable tone-mapping with 4x scale alignment and sharpness-NMS 512px tiling.",
            "config": PipelineConfig(
                preprocess=PreprocessConfig(deinterlace_mode="none", hdr_tonemap_mode="auto", crop_black_borders=True),
                sync=SyncConfig(mode="auto", enable_mutual_fov=True),
                sampling=SamplingConfig(mode="scene", scene_threshold=0.24),
                align=AlignConfig(scale=4, mode="warp_hr", geometric_model="scale_shift", enable_ecc_refine=True, flow_method="none"),
                curation=CurationConfig(enable_tiling=True, tile_mode="sharpness_nms", hr_tile_size=512),
            ).model_dump(),
        },
    }
