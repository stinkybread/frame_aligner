import React, { useEffect, useRef, useState } from "react";
import { BookmarkPlus, ChevronDown, Download, Pencil, Trash2, Upload, X } from "lucide-react";
import { apiJson } from "../api";
import { patchSection, setVariant } from "../settings";
import { Field, NumberInput, Select } from "./fields";

const sel = (s, k, label, options, extra) => ({ type: "select", s, k, label, options, ...extra });
const num = (s, k, label, min, max, step, extra) => ({ type: "number", s, k, label, min, max, step, ...extra });
const tog = (s, k, label, help) => ({ type: "toggle", s, k, label, help });

const GROUPS = [
  ["Essentials", [
    sel("align", "scale", "HR to LR scale", [[1, "1×, same size"], [2, "2×, 540p to 1080p"], [3, "3×"], [4, "4×, 540p to 4K"]], { numeric: true }),
    sel("sampling", "mode", "Pick frames by", [["scene", "Scene cuts"], ["interval", "Fixed interval"]]),
    sel("align", "flow_method", "Fine warp", [["dis", "DIS optical flow (fast)"], ["raft", "GPU RAFT (for wobbly video)"], ["none", "None, global fit only"]]),
    sel("preprocess", "deinterlace_mode", "Deinterlace", [["auto", "Auto-detect"], ["none", "Off"], ["lr", "LR only"], ["hr", "HR only"], ["both", "Both"]]),
    tog("sampling", "enable_live_blend_gate", "Blend gate", "Rejects field and telecine blends before alignment"),
    tog("qc", "enable_ghost_check", "Ghost quarantine", "Sets aside frames with ghosting; you can restore them"),
    tog("qc", "enable_content_check", "Different picture check", "Sets aside frames where LR and HR don't show the same thing, such as credits in another font"),
    tog("align", "correct_distortion", "Follow a stretched LR", "Looks for a stretch that is the same in every LR frame, as tape and disc captures can have, and bends HR to match it"),
    tog("qc", "enable_lineup_check", "Line-up check", "Sets aside frames where part of the picture doesn't line up"),
    tog("qc", "enable_ai_check", "AI visual check in pipeline", "Runs your local vision model on ~5% of kept frames at the end of a full pipeline (advisory only; set model in Review → AI check)"),
    tog("sync", "enable_mutual_fov", "Match field of view", "Handles 4:3 against 16:9, pan-and-scan and stretched pixels"),
  ]],
  ["Colour", [
    { type: "variant", v: "LR_HRColor", label: "Regrade LR to HR", help: "LR_HRColor, best for colour-neutral SR" },
    { type: "variant", v: "HR_LRColor", label: "Regrade HR to LR", help: "HR_LRColor" },
    sel("color", "method", "Regrade method", [["coupled_regrade", "Tone curve + 3×3 (recommended)"], ["lab_meanstd", "Lab mean-std"], ["lab_pdf", "Lab PDF"], ["histogram", "RGB histogram"], ["reinhard", "Reinhard"]], { full: true }),
  ]],
  ["Cropping, HDR and resize", [
    sel("preprocess", "hdr_tonemap_mode", "HDR tone mapping", [["auto", "Auto"], ["none", "Off"], ["lr", "LR only"], ["hr", "HR only"], ["both", "Both"]]),
    num("preprocess", "black_threshold", "Black border threshold (0 to 80)", 0, 80, 1),
    sel("preprocess", "lr_resize_mode", "Resize LR", [["none", "Keep native size"], ["dimensions", "Exact size"], ["aspect_ratio", "To aspect ratio"], ["width_only", "Width only"]], { full: true }),
    num("preprocess", "lr_resize_width", "LR width (px)", 64, 8192, 2, { when: (c) => ["dimensions", "width_only"].includes(c.preprocess.lr_resize_mode) }),
    num("preprocess", "lr_resize_height", "LR height (px)", 64, 8192, 2, { when: (c) => c.preprocess.lr_resize_mode === "dimensions" }),
    sel("preprocess", "lr_resize_aspect", "LR aspect ratio", [["4:3", "4:3"], ["16:9", "16:9"], ["3:2", "3:2"], ["5:4", "5:4"]], { when: (c) => c.preprocess.lr_resize_mode === "aspect_ratio" }),
  ]],
  ["Sync and frame matching", [
    sel("sync", "mode", "Sync mode", [["auto", "Auto, fast then blind"], ["fast", "Fast only"], ["blind", "Blind only"]]),
    num("sampling", "scene_threshold", "Scene cut sensitivity", 0.05, 0.8, 0.02, { when: (c) => c.sampling.mode === "scene" }),
    num("sampling", "interval_sec", "Interval (seconds)", 0.1, 30, 0.1, { when: (c) => c.sampling.mode === "interval" }),
    num("sampling", "phash_dedupe_threshold", "Duplicate distance (-1 is off)", -1, 20, 1),
    num("sampling", "max_frames_per_pair", "Most frames per video (0 is all)", 0, undefined, 1),
    num("sampling", "match_min_ncc", "Lowest match score", 0.4, 0.95, 0.02),
    num("sampling", "hr_window_sec", "HR search window (± seconds)", 0.5, 10, 0.2),
    num("sync", "bisect_jump_threshold_sec", "Edit jump to detect (seconds)", 0.3, 10, 0.1),
    tog("sync", "skip_repeated_sections", "Skip repeated openings & endings", "Skips detected OP/ED bands in later episodes so they are processed once"),
    tog("curation", "dedupe_across_videos", "Remove cross-episode repeats at export", "Safety net for recaps and stock footage across videos; keeps the sharpest copy"),
    num("sampling", "live_blend_gain_threshold", "Blend gate cutoff", 1.05, 2.5, 0.05),
  ]],
  ["Alignment and ghost checks", [
    sel("align", "mode", "Which frame moves", [["warp_hr", "HR moves, LR untouched"], ["warp_lr", "LR moves, HR untouched"]]),
    sel("align", "geometric_model", "Geometry", [["scale_shift", "Automatic, corrects tilt when needed"], ["affine", "Always allow rotation"], ["homography", "Perspective"]]),
    num("align", "min_post_align_ncc", "Lowest aligned score", 0.4, 0.98, 0.02),
    num("align", "flow_smooth_sigma", "Warp smoothing", 0, 40, 1),
    num("align", "min_lr_width", "Smallest LR width (px)", 16, 8192, 8),
    num("align", "min_lr_height", "Smallest LR height (px)", 16, 8192, 8),
    num("qc", "ghost_strong_alpha", "Ghost strength to quarantine", 0.08, 0.6, 0.02),
    num("qc", "ghost_blur_sigma", "Ghost noise blur", 0.5, 3, 0.1),
    tog("qc", "ghost_check_color_consistency", "Colour blend check", "Also looks for blends of equal brightness, which the ghost check can miss"),
    num("qc", "ghost_color_share_thr", "Colour blend cutoff", 0.02, 0.3, 0.01, { when: (c) => c.qc.ghost_check_color_consistency }),
  ]],
];

export default function SettingsDrawer({ config, setConfig, presets = {}, activePreset = "", onPresetsChanged, onApplyPreset, presetLabel, device, raft, notify, onClose }) {
  const ref = useRef(null);
  const fileRef = useRef(null);
  const [saving, setSaving] = useState(false);
  const [presetName, setPresetName] = useState("");
  const [presetDesc, setPresetDesc] = useState("");
  const [renaming, setRenaming] = useState(null); // { key, name }
  const customKeys = Object.keys(presets).filter((k) => presets[k]?.custom);
  const activeIsCustom = Boolean(activePreset && presets[activePreset]?.custom);

  useEffect(() => {
    const before = document.activeElement;
    ref.current?.focus();
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      before?.focus?.();
    };
  }, []);

  const savePreset = async (e) => {
    e.preventDefault();
    if (!presetName.trim()) return;
    try {
      const d = await apiJson("/api/presets/save", {
        method: "POST",
        body: JSON.stringify({ name: presetName.trim(), description: presetDesc.trim(), config }),
      });
      onPresetsChanged?.(d.presets);
      setPresetName("");
      setPresetDesc("");
      setSaving(false);
      notify?.(`Saved preset "${d.preset.label}".`);
    } catch (err) {
      notify?.(err.message, { error: true });
    }
  };

  const updateCurrentPreset = async () => {
    if (!activeIsCustom) return;
    const p = presets[activePreset];
    try {
      const d = await apiJson("/api/presets/save", {
        method: "POST",
        body: JSON.stringify({ key: activePreset, name: p.label, description: p.description || "", config }),
      });
      onPresetsChanged?.(d.presets);
      notify?.(`Updated "${p.label}".`);
    } catch (err) {
      notify?.(err.message, { error: true });
    }
  };

  const doRename = async (e) => {
    e.preventDefault();
    if (!renaming?.name.trim()) return;
    try {
      const d = await apiJson("/api/presets/rename", {
        method: "POST",
        body: JSON.stringify({ key: renaming.key, name: renaming.name.trim() }),
      });
      onPresetsChanged?.(d.presets);
      setRenaming(null);
      notify?.(`Renamed to "${d.preset.label}".`);
    } catch (err) {
      notify?.(err.message, { error: true });
    }
  };

  const doDelete = async (key) => {
    try {
      const d = await apiJson("/api/presets/delete", { method: "POST", body: JSON.stringify({ key }) });
      onPresetsChanged?.(d.presets);
      notify?.("Preset deleted.");
    } catch (err) {
      notify?.(err.message, { error: true });
    }
  };

  const doExport = async (key) => {
    try {
      const data = await apiJson(`/api/presets/export?${new URLSearchParams({ key })}`);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${(data.label || key).replace(/[^a-z0-9._-]+/gi, "_")}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      notify?.(err.message, { error: true });
    }
  };

  const doImport = async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    try {
      const payload = JSON.parse(await f.text());
      const d = await apiJson("/api/presets/import", { method: "POST", body: JSON.stringify({ payload }) });
      onPresetsChanged?.(d.presets);
      notify?.(`Imported preset "${d.preset.label}".`);
    } catch (err) {
      notify?.(err.message || "Could not read that preset file.", { error: true });
    }
  };

  const render = (f) => {
    if (f.when && !f.when(config)) return null;
    if (f.type === "variant") {
      const on = config.color.enable_variants && config.color.variants.includes(f.v);
      return (
        <label key={f.v} className="toggle full">
          <span>{f.label}<small>{f.help}</small></span>
          <input type="checkbox" role="switch" className="switch" checked={on} onChange={(e) => setConfig((p) => setVariant(p, f.v, e.target.checked))} />
        </label>
      );
    }
    const value = config[f.s][f.k];
    const set = (v) => setConfig(patchSection(f.s, { [f.k]: v }));
    if (f.type === "toggle") {
      return (
        <label key={f.k} className="toggle full">
          <span>{f.label}<small>{f.help}</small></span>
          <input type="checkbox" role="switch" className="switch" checked={value} onChange={(e) => set(e.target.checked)} />
        </label>
      );
    }
    return (
      <Field key={f.k} label={f.label} className={f.full ? "full" : ""}>
        {f.type === "select" ? (
          <Select
            options={(f.options.some(([v]) => v === value) ? f.options : [[value, String(value)], ...f.options]).map(([v, label]) => [v, v === "raft" && !raft ? "GPU RAFT (not installed, uses DIS)" : label])}
            value={value}
            onChange={(v) => set(f.numeric ? Number(v) : v)}
          />
        ) : (
          <NumberInput value={value} min={f.min} max={f.max} step={f.step} onCommit={(v) => set(Number.isInteger(f.step) ? Math.round(v) : v)} />
        )}
      </Field>
    );
  };

  return (
    <div className="drawer-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="drawer" role="dialog" aria-modal="true" aria-label="Settings" tabIndex={-1} ref={ref} style={{ outline: "none" }}>
        <div className="drawer-head">
          <div>
            <h2 className="title">Settings</h2>
            <span className="dim small">{presetLabel ? `Matches ${presetLabel}` : "Customised"}. Saved as you go.{device && ` Uses your ${device}.`}</span>
          </div>
          <button className="btn icon" onClick={onClose} aria-label="Close settings"><X size={18} /></button>
        </div>

        <div className="preset-bar">
          <div className="row wrap" style={{ gap: 8 }}>
            <button className="btn sm primary" onClick={() => setSaving((s) => !s)}><BookmarkPlus size={14} /> Save as preset</button>
            {activeIsCustom && <button className="btn sm" onClick={updateCurrentPreset}>Update "{presets[activePreset].label}"</button>}
            <button className="btn sm" onClick={() => fileRef.current?.click()}><Upload size={14} /> Load .json</button>
            <input ref={fileRef} type="file" accept=".json,application/json" style={{ display: "none" }} onChange={doImport} />
          </div>
          {saving && (
            <form className="stack" style={{ marginTop: 10, gap: 8 }} onSubmit={savePreset}>
              <input className="input sm" autoFocus placeholder="Preset name (e.g. LaserDisc NTSC, stretched)" value={presetName} onChange={(e) => setPresetName(e.target.value)} />
              <input className="input sm" placeholder="Short note (optional)" value={presetDesc} onChange={(e) => setPresetDesc(e.target.value)} />
              <div className="row">
                <button className="btn sm primary" type="submit" disabled={!presetName.trim()}>Save preset</button>
                <button className="btn sm" type="button" onClick={() => setSaving(false)}>Cancel</button>
              </div>
            </form>
          )}
          {customKeys.length > 0 && (
            <details style={{ marginTop: 10, marginBottom: 0 }}>
              <summary style={{ padding: "10px 12px", fontSize: 13.5 }}>Your saved presets ({customKeys.length})<ChevronDown size={15} /></summary>
              <div className="stack" style={{ padding: "0 12px 12px", gap: 8 }}>
                {customKeys.map((k) => {
                  const p = presets[k];
                  const isRenaming = renaming?.key === k;
                  return (
                    <div key={k} className="row between" style={{ gap: 6 }}>
                      {isRenaming ? (
                        <form className="row grow" onSubmit={doRename} style={{ gap: 6 }}>
                          <input className="input sm grow" autoFocus value={renaming.name} onChange={(e) => setRenaming({ ...renaming, name: e.target.value })} />
                          <button className="btn sm primary" type="submit">Save</button>
                          <button className="btn sm" type="button" onClick={() => setRenaming(null)}>Cancel</button>
                        </form>
                      ) : (
                        <>
                          <button className="pick-btn ellipsis small" style={{ fontWeight: 500 }} onClick={() => onApplyPreset?.(k)} title="Apply this preset">{p.label}</button>
                          <div className="row" style={{ gap: 2 }}>
                            <button className="btn bare sm icon" title="Rename" onClick={() => setRenaming({ key: k, name: p.label })}><Pencil size={13} /></button>
                            <button className="btn bare sm icon" title="Save as .json file" onClick={() => doExport(k)}><Download size={13} /></button>
                            <button className="btn bare sm icon" title="Delete preset" onClick={() => doDelete(k)}><Trash2 size={13} /></button>
                          </div>
                        </>
                      )}
                    </div>
                  );
                })}
              </div>
            </details>
          )}
        </div>

        {GROUPS.map(([title, fields], i) => (
          <details key={title} open={i === 0}>
            <summary>{title}<ChevronDown size={18} /></summary>
            <div className="fields">{fields.map(render)}</div>
          </details>
        ))}
      </div>
    </div>
  );
}
