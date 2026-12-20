import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  FolderOpen,
  FolderSearch,
  FolderSync,
  Plus,
  RefreshCw,
  Sliders,
  Sparkles,
  Trash2,
  Zap,
} from "lucide-react";
import { apiJson, browseNative, fmtTime, parseTimeInput } from "../api";

function parentDirOf(filePath) {
  if (!filePath) return "";
  const idx = Math.max(filePath.lastIndexOf("\\"), filePath.lastIndexOf("/"));
  return idx > 0 ? filePath.slice(0, idx) : "";
}

function normPath(p) {
  return (p || "").trim().replace(/[\\/]+$/, "").toLowerCase();
}

function Accordion({ title, children, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="accordion">
      <button type="button" className="accordion-head" onClick={() => setOpen((o) => !o)}>
        <span>{title}</span>
        {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
      </button>
      {open && <div className="accordion-body">{children}</div>}
    </div>
  );
}

export default function SetupView({
  config,
  setConfig,
  presets,
  activePreset,
  applyPreset,
  syncMap,
  onPairsReplaced,
  recordsSummary,
  jobRunning,
  onRunSync,
  onRunPipeline,
  onGoInspect,
  onOpenProjectModal,
  notify,
}) {
  const [lrFolder, setLrFolder] = useState("");
  const [hrFolder, setHrFolder] = useState("");
  const [scanning, setScanning] = useState(false);

  const [singleName, setSingleName] = useState("");
  const [singleLr, setSingleLr] = useState("");
  const [singleHr, setSingleHr] = useState("");

  // Sync folder inputs whenever the user switches to a different project
  useEffect(() => {
    const first = config.pairs?.[0];
    setLrFolder(first ? parentDirOf(first.lr_path) : "");
    setHrFolder(first ? parentDirOf(first.hr_path) : "");
  }, [config.output_dir]);

  const updateSection = (section, patch) => {
    setConfig((prev) => ({
      ...prev,
      [section]: { ...prev[section], ...patch },
    }));
  };

  const pickFolderWithSibling = async (side) => {
    const cur = side === "lr" ? lrFolder : hrFolder;
    const title = side === "lr" ? "Select LR Video Folder" : "Select HR Video Folder";
    const picked = await browseNative("folder", title, cur);
    if (!picked) return;

    if (side === "lr") setLrFolder(picked);
    else setHrFolder(picked);

    // Smartly auto-fill the opposite folder (e.g. picking ...\LR auto-fills ...\HR)
    // whenever the other side is empty, identical, or from a different parent movie!
    try {
      const sib = await apiJson("/api/detect-sibling", {
        method: "POST",
        body: JSON.stringify({ folder: picked, side }),
      });
      if (sib.sibling) {
        const otherCur = side === "lr" ? hrFolder : lrFolder;
        const pickedParent = normPath(parentDirOf(picked));
        const otherParent = normPath(parentDirOf(otherCur));
        if (!otherCur || normPath(otherCur) === normPath(picked) || otherParent !== pickedParent) {
          if (side === "lr") setHrFolder(sib.sibling);
          else setLrFolder(sib.sibling);
          notify(`Auto-detected ${side === "lr" ? "HR" : "LR"} sibling folder: ${sib.sibling}`);
        }
      }
    } catch {}
  };

  const handleScanFolders = async () => {
    if (!lrFolder.trim() || !hrFolder.trim()) {
      notify("Select both LR and HR video folders first.", true);
      return;
    }
    if (normPath(lrFolder) === normPath(hrFolder)) {
      notify("LR and HR folders cannot be the same directory! Pick your separate HR folder.", true);
      return;
    }
    setScanning(true);
    try {
      const data = await apiJson("/api/scan-folders", {
        method: "POST",
        body: JSON.stringify({ lr_folder: lrFolder.trim(), hr_folder: hrFolder.trim() }),
      });
      if (!data.pairs.length) {
        notify("No matching video filenames found across those two folders.", true);
      } else {
        onPairsReplaced(data.pairs);
        notify(`Found ${data.pairs.length} matching video pair(s).`);
      }
    } catch (e) {
      notify(e.message, true);
    } finally {
      setScanning(false);
    }
  };

  const handleAddSinglePair = () => {
    if (!singleLr.trim() || !singleHr.trim()) {
      notify("Select both an LR video file and an HR video file.", true);
      return;
    }
    if (normPath(singleLr) === normPath(singleHr)) {
      notify("LR and HR cannot be the exact same video file!", true);
      return;
    }
    const fallbackName = singleLr.split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
    const name = singleName.trim() || fallbackName || `pair_${config.pairs.length + 1}`;
    const newPair = {
      id: `pair_${Date.now()}_${name.replace(/\W+/g, "_")}`,
      name,
      lr_path: singleLr.trim(),
      hr_path: singleHr.trim(),
      lr_start: null,
      lr_end: null,
      hr_start: null,
      hr_end: null,
      offset_hint: null,
      enabled: true,
    };
    setConfig((prev) => ({ ...prev, pairs: [...prev.pairs, newPair] }));
    setSingleName("");
    setSingleLr("");
    setSingleHr("");
    notify(`Added pair "${name}".`);
  };

  const updatePair = (id, patch) => {
    setConfig((prev) => ({
      ...prev,
      pairs: prev.pairs.map((p) => (p.id === id ? { ...p, ...patch } : p)),
    }));
  };

  const removePair = (id) => {
    setConfig((prev) => ({
      ...prev,
      pairs: prev.pairs.filter((p) => p.id !== id),
    }));
  };

  const toggleVariant = (vname) => {
    const cur = new Set(config.color.variants || ["HR"]);
    if (cur.has(vname) && vname !== "HR") cur.delete(vname);
    else cur.add(vname);
    const list = Array.from(cur);
    updateSection("color", {
      variants: list,
      enable_variants: list.some((v) => v !== "HR"),
    });
  };

  const enabledCount = config.pairs.filter((p) => p.enabled).length;
  const allEnabled = config.pairs.length > 0 && enabledCount === config.pairs.length;

  const setAllEnabled = (enabled) => {
    setConfig((prev) => ({ ...prev, pairs: prev.pairs.map((p) => ({ ...p, enabled })) }));
  };

  // What a full automated run will produce with the current settings
  const extraVariants = (config.color.variants || []).filter((v) => v !== "HR");
  const pipelineSummary = [
    `${config.align.scale}× scale`,
    config.color.enable_variants && extraVariants.length ? extraVariants.join(" + ") : "no color variants",
    config.curation.enable_quality_ranking ? `Pareto top ${Math.round(config.curation.keep_fraction * 100)}%` : "Pareto off",
    config.curation.enable_tiling ? `${config.curation.hr_tile_size}px tiles` : "tiling off",
    config.curation.create_validation_set ? `${config.curation.val_size} validation pairs` : "no validation set",
  ].join(" • ");

  const sameFolderWarning = lrFolder.trim() && hrFolder.trim() && normPath(lrFolder) === normPath(hrFolder);

  return (
    <div>
      {/* Active Project Banner (always visible so you never overwrite the wrong project!) */}
      <div className="project-banner">
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <FolderSync size={20} color="var(--accent)" />
          <div>
            <div style={{ fontSize: 14, fontWeight: 700 }}>
              Project: <span style={{ color: "var(--accent)" }}>{config.project_name || "Untitled"}</span>
            </div>
            <div className="mono" style={{ fontSize: 11.5, color: "var(--text-dim)" }}>
              {config.output_dir || "No project folder selected"}
            </div>
          </div>
        </div>
        <button className="btn btn-primary btn-sm" onClick={onOpenProjectModal}>
          <FolderOpen size={13} /> New / Switch Project
        </button>
      </div>

      {/* 1. Presets */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title"><Sparkles size={15} color="var(--accent)" /> Quick Workflow Presets</div>
            <div className="card-sub">Start with a tuned baseline for your source media, then customize any setting below.</div>
          </div>
        </div>
        <div className="grid-5">
          {Object.entries(presets || {}).map(([key, p]) => (
            <button
              key={key}
              type="button"
              className={`preset-card ${activePreset === key ? "active" : ""}`}
              onClick={() => applyPreset(key)}
            >
              <h4>{p.label}</h4>
              <p>{p.description}</p>
            </button>
          ))}
        </div>
      </div>

      {/* 2. Video Sources */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title"><FolderSearch size={15} color="var(--accent)" /> Video Pairs</div>
            <div className="card-sub">Auto-pair matching filenames from LR & HR folders, or add individual video chunks with optional trim ranges.</div>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button
              className="btn"
              disabled={jobRunning || !enabledCount}
              onClick={() => onRunSync(null)}
            >
              <RefreshCw size={14} /> {allEnabled || !enabledCount ? "Sync All" : "Sync Selected"} ({enabledCount})
            </button>
            <button
              className="btn btn-primary"
              disabled={jobRunning || !enabledCount}
              onClick={onRunPipeline}
              title="Sync, align and export every ticked video without stopping"
            >
              <Zap size={14} /> Run Full Pipeline ({enabledCount})
            </button>
          </div>
        </div>

        {enabledCount > 0 && (
          <div style={{ fontSize: 12, color: "var(--text-dim)", marginBottom: 12 }}>
            <strong style={{ color: "var(--text)" }}>Full pipeline:</strong> sync → align → export, using {pipelineSummary}
          </div>
        )}

        {/* Folder scanner */}
        <div className="grid-2" style={{ marginBottom: 12 }}>
          <div className="field">
            <label>LR Video Folder (Low-Res Source)</label>
            <div className="field-row">
              <input type="text" style={{ flex: 1 }} placeholder="e.g. F:\Roujin Z\LR" value={lrFolder} onChange={(e) => setLrFolder(e.target.value)} />
              <button className="btn btn-sm" onClick={() => pickFolderWithSibling("lr")}>
                <FolderOpen size={13} /> Browse
              </button>
            </div>
          </div>
          <div className="field">
            <label>HR Video Folder (High-Res Target)</label>
            <div className="field-row">
              <input type="text" style={{ flex: 1 }} placeholder="e.g. F:\Roujin Z\HR" value={hrFolder} onChange={(e) => setHrFolder(e.target.value)} />
              <button className="btn btn-sm" onClick={() => pickFolderWithSibling("hr")}>
                <FolderOpen size={13} /> Browse
              </button>
              <button className="btn btn-primary btn-sm" disabled={scanning || sameFolderWarning} onClick={handleScanFolders}>
                Scan & Auto-Pair
              </button>
            </div>
          </div>
        </div>

        {sameFolderWarning && (
          <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "8px 12px", borderRadius: 7, background: "var(--red-bg)", border: "1px solid rgba(248,113,113,0.45)", color: "var(--red)", fontSize: 12, marginBottom: 12 }}>
            <AlertTriangle size={14} /> LR and HR folders are pointing to the exact same directory! Select your separate HR folder before scanning.
          </div>
        )}

        {/* Add single file pair */}
        <Accordion title="Add Single Video Pair / Custom Chunk">
          <div className="grid-3">
            <div className="field">
              <label>Pair Name</label>
              <input type="text" placeholder="e.g. ep01_part1" value={singleName} onChange={(e) => setSingleName(e.target.value)} />
            </div>
            <div className="field">
              <label>LR Video File</label>
              <div className="field-row">
                <input type="text" style={{ flex: 1 }} value={singleLr} onChange={(e) => setSingleLr(e.target.value)} />
                <button className="btn btn-sm" onClick={async () => { const p = await browseNative("file", "Select LR Video"); if (p) setSingleLr(p); }}>Browse</button>
              </div>
            </div>
            <div className="field">
              <label>HR Video File</label>
              <div className="field-row">
                <input type="text" style={{ flex: 1 }} value={singleHr} onChange={(e) => setSingleHr(e.target.value)} />
                <button className="btn btn-sm" onClick={async () => { const p = await browseNative("file", "Select HR Video"); if (p) setSingleHr(p); }}>Browse</button>
                <button className="btn btn-primary btn-sm" onClick={handleAddSinglePair}><Plus size={13} /> Add</button>
              </div>
            </div>
          </div>
        </Accordion>

        {/* Pair Table */}
        <div style={{ marginTop: 14, overflowX: "auto" }}>
          {config.pairs.length === 0 ? (
            <div style={{ padding: 24, textAlign: "center", color: "var(--text-dim)", background: "var(--bg)", borderRadius: 8, border: "1px dashed var(--border)" }}>
              No video pairs yet. Point to your LR & HR folders above and click <strong>Scan & Auto-Pair</strong>.
            </div>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th style={{ width: 32 }}>
                    <input
                      type="checkbox"
                      title={allEnabled ? "Untick all videos" : "Tick all videos"}
                      aria-label="Select all videos"
                      checked={allEnabled}
                      ref={(el) => { if (el) el.indeterminate = enabledCount > 0 && !allEnabled; }}
                      onChange={(e) => setAllEnabled(e.target.checked)}
                    />
                  </th>
                  <th>Pair</th>
                  <th>LR Window (optional)</th>
                  <th>HR Window (optional)</th>
                  <th>Sync Status</th>
                  <th>Aligned</th>
                  <th style={{ textAlign: "right" }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {config.pairs.map((p) => {
                  const s = syncMap[p.id];
                  const sol = s?.solution;
                  const sum = recordsSummary[p.name];
                  const isSameFile = normPath(p.lr_path) === normPath(p.hr_path);
                  return (
                    <tr key={p.id}>
                      <td>
                        <input type="checkbox" checked={p.enabled} onChange={(e) => updatePair(p.id, { enabled: e.target.checked })} />
                      </td>
                      <td>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <span style={{ fontWeight: 600 }}>{p.name}</span>
                          {isSameFile && <span className="badge badge-err">SAME FILE!</span>}
                        </div>
                        <div className="mono" style={{ fontSize: 10.5, color: "var(--text-muted)", lineHeight: 1.45, marginTop: 2 }}>
                          <div><strong style={{ color: "var(--amber)" }}>LR:</strong> {p.lr_path}</div>
                          <div><strong style={{ color: "var(--accent)" }}>HR:</strong> {p.hr_path}</div>
                          {s?.lr_info && s?.hr_info && (
                            <div style={{ color: "var(--text-dim)" }}>
                              {s.lr_info.width}×{s.lr_info.height} → {s.hr_info.width}×{s.hr_info.height} ({fmtTime(s.lr_info.duration)})
                            </div>
                          )}
                        </div>
                      </td>
                      <td>
                        <div className="field-row">
                          <input
                            type="text"
                            style={{ width: 78 }}
                            className="mono"
                            placeholder="00:00:00"
                            defaultValue={p.lr_start != null ? fmtTime(p.lr_start) : ""}
                            onBlur={(e) => updatePair(p.id, { lr_start: parseTimeInput(e.target.value) })}
                          />
                          <span style={{ color: "var(--text-muted)" }}>–</span>
                          <input
                            type="text"
                            style={{ width: 78 }}
                            className="mono"
                            placeholder="END"
                            defaultValue={p.lr_end != null ? fmtTime(p.lr_end) : ""}
                            onBlur={(e) => updatePair(p.id, { lr_end: parseTimeInput(e.target.value) })}
                          />
                        </div>
                      </td>
                      <td>
                        <div className="field-row">
                          <input
                            type="text"
                            style={{ width: 78 }}
                            className="mono"
                            placeholder="00:00:00"
                            defaultValue={p.hr_start != null ? fmtTime(p.hr_start) : ""}
                            onBlur={(e) => updatePair(p.id, { hr_start: parseTimeInput(e.target.value) })}
                          />
                          <span style={{ color: "var(--text-muted)" }}>–</span>
                          <input
                            type="text"
                            style={{ width: 78 }}
                            className="mono"
                            placeholder="END"
                            defaultValue={p.hr_end != null ? fmtTime(p.hr_end) : ""}
                            onBlur={(e) => updatePair(p.id, { hr_end: parseTimeInput(e.target.value) })}
                          />
                        </div>
                      </td>
                      <td>
                        {sol?.ok ? (
                          <span className="badge badge-ok" title={`Mode: ${sol.time_map?.mode_used}`}>
                            OK • {sol.time_map?.segments?.length || 1} seg • {(sol.time_map?.confidence * 100).toFixed(0)}%
                          </span>
                        ) : sol ? (
                          <span className="badge badge-err">FAILED</span>
                        ) : (
                          <span className="badge badge-dim">Not synced</span>
                        )}
                      </td>
                      <td className="mono">
                        {sum ? (
                          <span>
                            <span style={{ color: "var(--green)" }}>{sum.kept}</span>
                            {sum.quarantined > 0 && <span style={{ color: "var(--amber)" }}> / {sum.quarantined}q</span>}
                          </span>
                        ) : (
                          <span style={{ color: "var(--text-muted)" }}>—</span>
                        )}
                      </td>
                      <td style={{ textAlign: "right" }}>
                        <div style={{ display: "inline-flex", gap: 6 }}>
                          <button className="btn btn-sm" disabled={jobRunning} onClick={() => onRunSync([p.id])}>Sync</button>
                          {sol?.ok && (
                            <button className="btn btn-sm" onClick={() => onGoInspect(p.id)}>Inspect</button>
                          )}
                          <button className="btn btn-sm btn-danger" onClick={() => removePair(p.id)} title="Remove">
                            <Trash2 size={12} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* 3. Essential Settings + Collapsible Advanced */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title"><Sliders size={15} color="var(--accent)" /> Core Pipeline Settings</div>
            <div className="card-sub">Essential controls upfront; expand Advanced drawers for full expert tuning.</div>
          </div>
        </div>

        <div className="grid-4">
          <div className="field">
            <label>Target Scale (HR / LR)</label>
            <select value={config.align.scale} onChange={(e) => updateSection("align", { scale: Number(e.target.value) })}>
              <option value={1}>1× (Same Res)</option>
              <option value={2}>2× (e.g. 540p → 1080p)</option>
              <option value={3}>3×</option>
              <option value={4}>4× (e.g. 540p → 4K)</option>
            </select>
          </div>
          <div className="field">
            <label>Sampling Strategy</label>
            <select value={config.sampling.mode} onChange={(e) => updateSection("sampling", { mode: e.target.value })}>
              <option value="scene">Scene Cuts (Smart)</option>
              <option value="interval">Fixed Interval</option>
            </select>
          </div>
          <div className="field">
            <label>Sub-Pixel Local Warp</label>
            <select value={config.align.flow_method} onChange={(e) => updateSection("align", { flow_method: e.target.value })}>
              <option value="dis">DIS Optical Flow (Fast, Zero Weights)</option>
              <option value="raft">GPU RAFT (Max Analog Precision)</option>
              <option value="none">Global Affine + ECC Only</option>
            </select>
          </div>
          <div className="field">
            <label>Deinterlace Mode</label>
            <select value={config.preprocess.deinterlace_mode} onChange={(e) => updateSection("preprocess", { deinterlace_mode: e.target.value })}>
              <option value="auto">Auto-Detect (bwdif)</option>
              <option value="none">None (Progressive)</option>
              <option value="lr">Force LR Only</option>
              <option value="hr">Force HR Only</option>
              <option value="both">Force Both</option>
            </select>
          </div>
        </div>

        <div className="grid-3" style={{ marginTop: 12 }}>
          <label className="toggle-row">
            <div>
              <span>Live 3-Frame Blend Gate</span>
              <small>Rejects field/telecine blends in RAM before alignment</small>
            </div>
            <input type="checkbox" checked={config.sampling.enable_live_blend_gate} onChange={(e) => updateSection("sampling", { enable_live_blend_gate: e.target.checked })} />
          </label>
          <label className="toggle-row">
            <div>
              <span>Post-Align Ghost Quarantine</span>
              <small>Shifted + foreign + color blend detector (reversible)</small>
            </div>
            <input type="checkbox" checked={config.qc.enable_ghost_check} onChange={(e) => updateSection("qc", { enable_ghost_check: e.target.checked })} />
          </label>
          <label className="toggle-row">
            <div>
              <span>Mutual-FOV Auto Crop</span>
              <small>Handles 4:3 vs 16:9, pan-and-scan & PAR stretch</small>
            </div>
            <input type="checkbox" checked={config.sync.enable_mutual_fov} onChange={(e) => updateSection("sync", { enable_mutual_fov: e.target.checked })} />
          </label>
        </div>

        {/* Color Variants */}
        <div style={{ marginTop: 12, display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap", padding: "10px 12px", background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8 }}>
          <span style={{ fontSize: 12, fontWeight: 600, color: "var(--text-dim)" }}>Output Color Variants:</span>
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5 }}>
            <input type="checkbox" checked readOnly /> HR (Original)
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5, cursor: "pointer" }}>
            <input type="checkbox" checked={(config.color.variants || []).includes("LR_HRColor")} onChange={() => toggleVariant("LR_HRColor")} />
            LR_HRColor (Regrade LR → HR, best for color-neutral SR)
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5, cursor: "pointer" }}>
            <input type="checkbox" checked={(config.color.variants || []).includes("HR_LRColor")} onChange={() => toggleVariant("HR_LRColor")} />
            HR_LRColor (Regrade HR → LR)
          </label>
          <select
            style={{ marginLeft: "auto" }}
            value={config.color.method}
            onChange={(e) => updateSection("color", { method: e.target.value })}
          >
            <option value="coupled_regrade">Coupled Tone-Curve + 3×3 (Recommended)</option>
            <option value="lab_meanstd">Lab Mean-Std (Chainner)</option>
            <option value="lab_pdf">Lab PDF (CDF)</option>
            <option value="histogram">RGB Histogram</option>
            <option value="reinhard">Reinhard lαβ</option>
          </select>
        </div>

        {/* Advanced Drawers */}
        <Accordion title="Advanced: Preprocessing, Border Crop & LR Resize">
          <div className="grid-4">
            <div className="field">
              <label>HDR Tone Mapping</label>
              <select value={config.preprocess.hdr_tonemap_mode} onChange={(e) => updateSection("preprocess", { hdr_tonemap_mode: e.target.value })}>
                <option value="auto">Auto (Hable SDR)</option>
                <option value="none">Disabled</option>
                <option value="hr">HR Only</option>
                <option value="both">Both</option>
              </select>
            </div>
            <div className="field">
              <label>Black Border Threshold (0-255)</label>
              <input type="number" min={0} max={80} value={config.preprocess.black_threshold} onChange={(e) => updateSection("preprocess", { black_threshold: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>LR Resize Mode (post border crop)</label>
              <select value={config.preprocess.lr_resize_mode} onChange={(e) => updateSection("preprocess", { lr_resize_mode: e.target.value })}>
                <option value="none">None (Keep Native LR)</option>
                <option value="dimensions">Exact Dimensions</option>
                <option value="aspect_ratio">Target Aspect Ratio</option>
                <option value="width_only">Width Only</option>
              </select>
            </div>
            <div className="field">
              <label>LR Target W × H / AR</label>
              <div className="field-row">
                <input type="number" style={{ width: 72 }} value={config.preprocess.lr_resize_width} onChange={(e) => updateSection("preprocess", { lr_resize_width: Number(e.target.value) })} />
                <span>×</span>
                <input type="number" style={{ width: 72 }} value={config.preprocess.lr_resize_height} onChange={(e) => updateSection("preprocess", { lr_resize_height: Number(e.target.value) })} />
              </div>
            </div>
          </div>
        </Accordion>

        <Accordion title="Advanced: Temporal Sync, Sampling, Deduplication & Matching">
          <div className="grid-4">
            <div className="field">
              <label>Sync Mode</label>
              <select value={config.sync.mode} onChange={(e) => updateSection("sync", { mode: e.target.value })}>
                <option value="auto">Auto (Fast → Blind Fallback)</option>
                <option value="fast">Fast Anchor Sweep</option>
                <option value="blind">Force Blind Multi-Burst</option>
              </select>
            </div>
            <div className="field">
              <label>Scene Threshold / Interval (s)</label>
              {config.sampling.mode === "scene" ? (
                <input type="number" step="0.02" min={0.05} max={0.8} value={config.sampling.scene_threshold} onChange={(e) => updateSection("sampling", { scene_threshold: Number(e.target.value) })} />
              ) : (
                <input type="number" step="0.1" min={0.1} max={30} value={config.sampling.interval_sec} onChange={(e) => updateSection("sampling", { interval_sec: Number(e.target.value) })} />
              )}
            </div>
            <div className="field">
              <label>pHash Dedupe Distance (-1=off)</label>
              <input type="number" min={-1} max={20} value={config.sampling.phash_dedupe_threshold} onChange={(e) => updateSection("sampling", { phash_dedupe_threshold: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>Max Pairs per Video (0=all)</label>
              <input type="number" min={0} value={config.sampling.max_frames_per_pair} onChange={(e) => updateSection("sampling", { max_frames_per_pair: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>Match Min NCC</label>
              <input type="number" step="0.02" min={0.4} max={0.95} value={config.sampling.match_min_ncc} onChange={(e) => updateSection("sampling", { match_min_ncc: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>HR Window (±sec)</label>
              <input type="number" step="0.2" min={0.5} max={10} value={config.sampling.hr_window_sec} onChange={(e) => updateSection("sampling", { hr_window_sec: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>Discontinuity Bisect Jump (s)</label>
              <input type="number" step="0.1" min={0.3} max={10} value={config.sync.bisect_jump_threshold_sec} onChange={(e) => updateSection("sync", { bisect_jump_threshold_sec: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>Live Blend Gain Cutoff</label>
              <input type="number" step="0.05" min={1.05} max={2.5} value={config.sampling.live_blend_gain_threshold} onChange={(e) => updateSection("sampling", { live_blend_gain_threshold: Number(e.target.value) })} />
            </div>
          </div>
        </Accordion>

        <Accordion title="Advanced: Sub-Pixel Aligner & Ghost QC Thresholds">
          <div className="grid-4">
            <div className="field">
              <label>Alignment Mode</label>
              <select value={config.align.mode} onChange={(e) => updateSection("align", { mode: e.target.value })}>
                <option value="warp_hr">Mode 0: Warp HR (LR Untouched)</option>
                <option value="warp_lr">Mode 1: Warp LR (HR Untouched)</option>
              </select>
            </div>
            <div className="field">
              <label>Geometric Model</label>
              <select value={config.align.geometric_model} onChange={(e) => updateSection("align", { geometric_model: e.target.value })}>
                <option value="scale_shift">Scale + Shift (PAR-aware)</option>
                <option value="affine">Full Affine (+Rotation)</option>
                <option value="homography">Homography (Perspective)</option>
              </select>
            </div>
            <div className="field">
              <label>Min Post-Align NCC</label>
              <input type="number" step="0.02" min={0.4} max={0.98} value={config.align.min_post_align_ncc} onChange={(e) => updateSection("align", { min_post_align_ncc: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>Min LR Output Size (px)</label>
              <div className="field-row">
                <input type="number" style={{ width: 72 }} value={config.align.min_lr_width} onChange={(e) => updateSection("align", { min_lr_width: Number(e.target.value) })} />
                <span>×</span>
                <input type="number" style={{ width: 72 }} value={config.align.min_lr_height} onChange={(e) => updateSection("align", { min_lr_height: Number(e.target.value) })} />
              </div>
            </div>
            <div className="field">
              <label>Ghost Strong Opacity (α)</label>
              <input type="number" step="0.02" min={0.08} max={0.6} value={config.qc.ghost_strong_alpha} onChange={(e) => updateSection("qc", { ghost_strong_alpha: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>Ghost Blur Sigma (noise)</label>
              <input type="number" step="0.1" min={0.5} max={3.0} value={config.qc.ghost_blur_sigma} onChange={(e) => updateSection("qc", { ghost_blur_sigma: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>Flow Smooth Sigma</label>
              <input type="number" step="1" min={0} max={40} value={config.align.flow_smooth_sigma} onChange={(e) => updateSection("align", { flow_smooth_sigma: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label>Color Blend Share Cutoff</label>
              <input type="number" step="0.01" min={0.02} max={0.3} value={config.qc.ghost_color_share_thr} onChange={(e) => updateSection("qc", { ghost_color_share_thr: Number(e.target.value) })} />
            </div>
          </div>
        </Accordion>
      </div>
    </div>
  );
}
