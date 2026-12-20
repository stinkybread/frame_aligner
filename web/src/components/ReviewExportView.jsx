import React, { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  Download,
  FolderOpen,
  Palette,
  RotateCcw,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { alignedPreviewUrl, apiJson, browseNative, fmtTimeMs } from "../api";
import WipeCompare from "./WipeCompare";

export default function ReviewExportView({
  config,
  setConfig,
  initialPairName,
  initialFilename,
  jobRunning,
  lastExportResult,
  onStartExport,
  notify,
}) {
  const pairNames = useMemo(() => (config.pairs || []).map((p) => p.name), [config.pairs]);
  const [selectedPairName, setSelectedPairName] = useState(initialPairName || pairNames[0] || "");
  const [records, setRecords] = useState([]);
  const [filter, setFilter] = useState("all");
  const [sortBy, setSortBy] = useState("index");
  const [selectedFile, setSelectedFile] = useState(initialFilename || "");

  // Live color preview state
  const [colorPreview, setColorPreview] = useState(null);
  const [colorLoading, setColorLoading] = useState(false);
  const [previewVariant, setPreviewVariant] = useState("LR_HRColor");

  // Export target folder
  const [exportDir, setExportDir] = useState(config.output_dir ? `${config.output_dir}\\EXPORT_DATASET` : "");

  useEffect(() => {
    if (initialPairName) setSelectedPairName(initialPairName);
  }, [initialPairName]);

  useEffect(() => {
    if (initialFilename) setSelectedFile(initialFilename);
  }, [initialFilename]);

  useEffect(() => {
    if (config.output_dir) {
      setExportDir(`${config.output_dir}\\EXPORT_DATASET`);
    }
  }, [config.output_dir]);

  const loadRecords = async (pname) => {
    if (!config.output_dir || !pname) return;
    try {
      const q = new URLSearchParams({ output_dir: config.output_dir });
      const data = await apiJson(`/api/pairs/${encodeURIComponent(pname)}/records?${q.toString()}`);
      const recs = data.records || [];
      setRecords(recs);
      if (recs.length && (!selectedFile || !recs.some((r) => r.filename === selectedFile))) {
        const first = recs.find((r) => r.status !== "align_failed") || recs[0];
        setSelectedFile(first.filename);
      }
    } catch {
      setRecords([]);
    }
  };

  useEffect(() => {
    if (selectedPairName) loadRecords(selectedPairName);
  }, [selectedPairName, config.output_dir]);

  const filtered = useMemo(() => {
    let list = records.filter((r) => r.status !== "align_failed");
    if (filter === "kept") list = list.filter((r) => r.status === "kept");
    else if (filter === "quarantined") list = list.filter((r) => r.status === "quarantined");
    else if (filter === "ghost") list = list.filter((r) => (r.qc?.ghost_score || 0) >= 0.12);

    if (sortBy === "ncc_asc") list = [...list].sort((a, b) => (a.align?.ncc_after || 0) - (b.align?.ncc_after || 0));
    else if (sortBy === "ghost_desc") list = [...list].sort((a, b) => (b.qc?.ghost_score || 0) - (a.qc?.ghost_score || 0));
    return list;
  }, [records, filter, sortBy]);

  const activeRec = filtered.find((r) => r.filename === selectedFile) || filtered[0] || null;

  // Keyboard navigation: Left / Right arrows to step pairs, Q to toggle quarantine
  useEffect(() => {
    const onKey = (e) => {
      if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT" || !filtered.length) return;
      const idx = filtered.findIndex((r) => r.filename === activeRec?.filename);
      if (e.key === "ArrowRight" && idx >= 0 && idx < filtered.length - 1) {
        setSelectedFile(filtered[idx + 1].filename);
        setColorPreview(null);
      } else if (e.key === "ArrowLeft" && idx > 0) {
        setSelectedFile(filtered[idx - 1].filename);
        setColorPreview(null);
      } else if (e.key.toLowerCase() === "q" && activeRec) {
        handleToggleQuarantine(activeRec);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [filtered, activeRec]);

  const handleToggleQuarantine = async (rec) => {
    const toQ = rec.status === "kept";
    try {
      await apiJson(`/api/pairs/${encodeURIComponent(selectedPairName)}/quarantine`, {
        method: "POST",
        body: JSON.stringify({ output_dir: config.output_dir, filename: rec.filename, quarantine: toQ }),
      });
      setRecords((prev) => prev.map((r) => (r.filename === rec.filename ? { ...r, status: toQ ? "quarantined" : "kept" } : r)));
      notify(`${rec.filename} moved to ${toQ ? "Quarantine" : "Kept"}.`);
    } catch (e) {
      notify(e.message, true);
    }
  };

  const handleRestoreAll = async () => {
    try {
      const data = await apiJson(`/api/pairs/${encodeURIComponent(selectedPairName)}/restore-all`, {
        method: "POST",
        body: JSON.stringify({ path: config.output_dir }),
      });
      notify(`Restored ${data.restored} quarantined pair(s).`);
      loadRecords(selectedPairName);
    } catch (e) {
      notify(e.message, true);
    }
  };

  const handleLiveColorPreview = async () => {
    if (!activeRec) return;
    setColorLoading(true);
    try {
      const data = await apiJson("/api/preview/color-live", {
        method: "POST",
        body: JSON.stringify({
          output_dir: config.output_dir,
          pair_name: selectedPairName,
          filename: activeRec.filename,
          variant: previewVariant,
          color: config.color,
        }),
      });
      setColorPreview(data);
    } catch (e) {
      notify(e.message, true);
    } finally {
      setColorLoading(false);
    }
  };

  const updateCuration = (patch) => {
    setConfig((prev) => ({ ...prev, curation: { ...prev.curation, ...patch } }));
  };

  const keptCount = records.filter((r) => r.status === "kept").length;
  const qCount = records.filter((r) => r.status === "quarantined").length;

  return (
    <div>
      {/* Interactive Alignment & Quarantine Inspector */}
      <div className="card">
        <div className="card-header">
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <div className="card-title">Inspection & Quarantine Studio</div>
            <select value={selectedPairName} onChange={(e) => { setSelectedPairName(e.target.value); setColorPreview(null); }}>
              {pairNames.map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </select>
            <span className="badge badge-ok">{keptCount} kept</span>
            <span className="badge badge-warn">{qCount} quarantined</span>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <select value={filter} onChange={(e) => setFilter(e.target.value)}>
              <option value="all">Show All ({keptCount + qCount})</option>
              <option value="kept">Kept Only ({keptCount})</option>
              <option value="quarantined">Quarantined Only ({qCount})</option>
              <option value="ghost">Any Ghost Signal (α ≥ 0.12)</option>
            </select>
            <select value={sortBy} onChange={(e) => setSortBy(e.target.value)}>
              <option value="index">Sort: Timeline Order</option>
              <option value="ncc_asc">Sort: Lowest NCC First</option>
              <option value="ghost_desc">Sort: Strongest Ghost First</option>
            </select>
            {qCount > 0 && (
              <button className="btn btn-sm" onClick={handleRestoreAll}>
                <RotateCcw size={12} /> Restore All Quarantined
              </button>
            )}
          </div>
        </div>

        {!activeRec ? (
          <div style={{ padding: 28, textAlign: "center", color: "var(--text-dim)", background: "var(--bg)", borderRadius: 8, border: "1px dashed var(--border)" }}>
            No aligned pairs yet for this video. Run the alignment pipeline in Step 3 first.
          </div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 290px", gap: 16 }}>
            <div>
              <WipeCompare
                lrUrl={alignedPreviewUrl(config.output_dir, selectedPairName, activeRec.filename, "lr")}
                hrUrl={alignedPreviewUrl(config.output_dir, selectedPairName, activeRec.filename, "hr")}
                overlayUrl={alignedPreviewUrl(config.output_dir, selectedPairName, activeRec.filename, "overlay")}
                diffUrl={alignedPreviewUrl(config.output_dir, selectedPairName, activeRec.filename, "diff")}
                ghostUrl={alignedPreviewUrl(config.output_dir, selectedPairName, activeRec.filename, "ghost")}
                leftLabel={`LR (${activeRec.align?.lr_width}×${activeRec.align?.lr_height})`}
                rightLabel={`HR (${(activeRec.align?.lr_width || 0) * config.align.scale}×${(activeRec.align?.lr_height || 0) * config.align.scale})`}
              />

              {/* Live Color Preview Result (if triggered) */}
              {colorPreview && (
                <div style={{ marginTop: 12, padding: 12, background: "var(--bg)", border: "1px solid var(--accent)", borderRadius: 8 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                    <strong style={{ fontSize: 12.5 }}>
                      Live Color Preview: {previewVariant} ({colorPreview.report.method} / {colorPreview.report.tier})
                    </strong>
                    <span className="badge badge-info">
                      Δ {colorPreview.report.delta_before} → {colorPreview.report.delta_after} | RMSE {colorPreview.report.rmse_before} → {colorPreview.report.rmse_after}
                    </span>
                  </div>
                  <img src={colorPreview.image_data_url} alt="Color Preview" style={{ width: "100%", maxHeight: 320, objectFit: "contain", borderRadius: 6 }} />
                </div>
              )}
            </div>

            {/* Right Telemetry & Actions Panel */}
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="stat-box">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span className="mono" style={{ fontWeight: 700, fontSize: 12.5 }}>{activeRec.filename}</span>
                  <span className={`badge ${activeRec.status === "kept" ? "badge-ok" : "badge-warn"}`}>
                    {activeRec.status.toUpperCase()}
                  </span>
                </div>
                <div className="mono" style={{ fontSize: 11, color: "var(--text-dim)", marginTop: 6, lineHeight: 1.7 }}>
                  <div>LR: {fmtTimeMs(activeRec.t_lr)} | HR: {fmtTimeMs(activeRec.t_hr)}</div>
                  <div>Align: {activeRec.align?.method_used}</div>
                  <div>NCC: {activeRec.align?.ncc_before?.toFixed(3)} → <strong style={{ color: "var(--green)" }}>{activeRec.align?.ncc_after?.toFixed(3)}</strong></div>
                  <div>Ghost α: <strong style={{ color: (activeRec.qc?.ghost_score || 0) >= 0.25 ? "var(--red)" : "var(--text)" }}>{activeRec.qc?.ghost_score?.toFixed(3)}</strong> (shift {activeRec.qc?.shifted_alpha?.toFixed(2)}, foreign {activeRec.qc?.foreign_alpha?.toFixed(2)})</div>
                  <div>Color Blend: {((activeRec.qc?.color_ghost_share || 0) * 100).toFixed(1)}%</div>
                  {activeRec.qc?.reasons?.length > 0 && (
                    <div style={{ color: "var(--amber)", marginTop: 4 }}>Flags: {activeRec.qc.reasons.join(", ")}</div>
                  )}
                </div>
              </div>

              <button
                className={`btn ${activeRec.status === "kept" ? "btn-danger" : "btn-success"}`}
                onClick={() => handleToggleQuarantine(activeRec)}
                title="Shortcut: Q"
              >
                {activeRec.status === "kept" ? <><ShieldAlert size={14} /> Move to Quarantine (Q)</> : <><CheckCircle2 size={14} /> Restore to Kept (Q)</>}
              </button>

              {/* Live Color Tester */}
              <div className="stat-box">
                <div className="stat-label" style={{ marginBottom: 6 }}><Palette size={12} /> Live Color-Grade Test</div>
                <div className="field" style={{ gap: 6 }}>
                  <select value={previewVariant} onChange={(e) => setPreviewVariant(e.target.value)}>
                    <option value="LR_HRColor">LR_HRColor (LR → HR Grade)</option>
                    <option value="HR_LRColor">HR_LRColor (HR → LR Grade)</option>
                  </select>
                  <select
                    value={config.color.method}
                    onChange={(e) => setConfig((prev) => ({ ...prev, color: { ...prev.color, method: e.target.value } }))}
                  >
                    <option value="coupled_regrade">Coupled Curve + 3×3</option>
                    <option value="lab_meanstd">Lab Mean-Std</option>
                    <option value="lab_pdf">Lab PDF</option>
                    <option value="histogram">RGB Histogram</option>
                    <option value="reinhard">Reinhard</option>
                  </select>
                  <button className="btn btn-sm" disabled={colorLoading} onClick={handleLiveColorPreview}>
                    <Sparkles size={12} /> {colorLoading ? "Computing..." : "Test Grade on Frame"}
                  </button>
                </div>
              </div>

              {/* Scrollable Pair List */}
              <div style={{ flex: 1, minHeight: 160, maxHeight: 260, overflowY: "auto", border: "1px solid var(--border)", borderRadius: 7, background: "var(--bg)" }}>
                {filtered.map((r) => (
                  <div
                    key={r.filename}
                    onClick={() => { setSelectedFile(r.filename); setColorPreview(null); }}
                    style={{
                      padding: "6px 9px", cursor: "pointer", display: "flex", justifyContent: "space-between", alignItems: "center",
                      borderBottom: "1px solid rgba(36,48,73,0.45)",
                      background: r.filename === activeRec.filename ? "var(--accent-bg)" : "transparent",
                      fontSize: 11.5,
                    }}
                  >
                    <span className="mono" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.filename}</span>
                    <span className={`badge ${r.status === "kept" ? "badge-ok" : "badge-warn"}`}>
                      {r.align?.ncc_after?.toFixed(2)}
                    </span>
                  </div>
                ))}
              </div>
              <div style={{ fontSize: 11, color: "var(--text-muted)", textAlign: "center" }}>
                Keys: <strong>← / →</strong> step • <strong>F</strong> flicker • <strong>Q</strong> quarantine
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Curate, Rank, Tile & Export */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title"><Download size={15} color="var(--accent)" /> Curate, Tile & Export Final Dataset</div>
            <div className="card-sub">Merge all kept pairs across episodes, optionally apply multi-metric Pareto sharpness ranking, paired tiling, and diversity validation split.</div>
          </div>
          <button
            className="btn btn-primary"
            disabled={jobRunning || !exportDir.trim()}
            onClick={() => onStartExport(exportDir.trim())}
          >
            <Download size={14} /> Export Dataset
          </button>
        </div>

        <div className="grid-2" style={{ marginBottom: 12 }}>
          <div className="field">
            <label>Export Destination Folder</label>
            <div className="field-row">
              <input type="text" style={{ flex: 1 }} value={exportDir} onChange={(e) => setExportDir(e.target.value)} />
              <button className="btn btn-sm" onClick={async () => { const p = await browseNative("folder", "Select Export Destination", exportDir); if (p) setExportDir(p); }}>
                <FolderOpen size={13} /> Browse
              </button>
            </div>
          </div>
          <div className="field">
            <label>Merged Naming Scheme</label>
            <select value={config.curation.naming_scheme} onChange={(e) => updateCuration({ naming_scheme: e.target.value })}>
              <option value="prefixed">Prefixed (akira_00001.png — traceable)</option>
              <option value="sequential">Sequential (000001.png — compact)</option>
              <option value="hash">Content Hash (a1b2c3d4e5.png)</option>
            </select>
          </div>
        </div>

        <div className="grid-3">
          {/* Pareto Quality Ranking */}
          <div className="stat-box">
            <label style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontWeight: 600, marginBottom: 8, cursor: "pointer" }}>
              <span>Pareto Quality Ranking</span>
              <input type="checkbox" checked={config.curation.enable_quality_ranking} onChange={(e) => updateCuration({ enable_quality_ranking: e.target.checked })} />
            </label>
            <div className="field" style={{ gap: 8 }}>
              <div className="field">
                <label>Keep Top Fraction <span className="mono">{Math.round(config.curation.keep_fraction * 100)}%</span></label>
                <input type="range" min={0.1} max={1.0} step={0.05} value={config.curation.keep_fraction} onChange={(e) => updateCuration({ keep_fraction: Number(e.target.value) })} />
              </div>
              <select value={config.curation.ranking_method} onChange={(e) => updateCuration({ ranking_method: e.target.value })}>
                <option value="soft_pareto">Soft Pareto (Recommended)</option>
                <option value="pareto">Strict Pareto</option>
                <option value="mean">Weighted Mean</option>
              </select>
            </div>
          </div>

          {/* Paired Tiling */}
          <div className="stat-box">
            <label style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontWeight: 600, marginBottom: 8, cursor: "pointer" }}>
              <span>Paired Tiling</span>
              <input type="checkbox" checked={config.curation.enable_tiling} onChange={(e) => updateCuration({ enable_tiling: e.target.checked })} />
            </label>
            <div className="field" style={{ gap: 8 }}>
              <select value={config.curation.tile_mode} onChange={(e) => updateCuration({ tile_mode: e.target.value })}>
                <option value="sharpness_nms">Sharpness-NMS Best Tiles</option>
                <option value="grid">Uniform Grid</option>
              </select>
              <div className="grid-2">
                <div className="field">
                  <label>HR Tile (px)</label>
                  <input type="number" step={64} min={128} value={config.curation.hr_tile_size} onChange={(e) => updateCuration({ hr_tile_size: Number(e.target.value) })} />
                </div>
                <div className="field">
                  <label>Max / Image</label>
                  <input type="number" min={1} max={32} value={config.curation.tile_max_per_image} onChange={(e) => updateCuration({ tile_max_per_image: Number(e.target.value) })} />
                </div>
              </div>
            </div>
          </div>

          {/* Validation Set */}
          <div className="stat-box">
            <label style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontWeight: 600, marginBottom: 8, cursor: "pointer" }}>
              <span>Validation Split (VAL/)</span>
              <input type="checkbox" checked={config.curation.create_validation_set} onChange={(e) => updateCuration({ create_validation_set: e.target.checked })} />
            </label>
            <div className="field" style={{ gap: 8 }}>
              <select value={config.curation.val_method} onChange={(e) => updateCuration({ val_method: e.target.value })}>
                <option value="diversity">Diversity (Farthest pHash)</option>
                <option value="uniform">Uniform Spaced</option>
                <option value="random">Random</option>
              </select>
              <div className="field">
                <label>Validation Pairs</label>
                <input type="number" min={1} max={100} value={config.curation.val_size} onChange={(e) => updateCuration({ val_size: Number(e.target.value) })} />
              </div>
            </div>
          </div>
        </div>

        {lastExportResult && (
          <div style={{ marginTop: 14, padding: 12, borderRadius: 8, background: "var(--green-bg)", border: "1px solid rgba(52,211,153,0.35)", fontSize: 12.5 }}>
            <strong>Export Complete:</strong> {lastExportResult.kept_after_ranking} pairs exported to <span className="mono">{lastExportResult.export_dir}</span>
            {lastExportResult.tiles_created > 0 && ` • ${lastExportResult.tiles_created} paired tiles`}
            {lastExportResult.val_pairs > 0 && ` • ${lastExportResult.val_pairs} VAL pairs`}
          </div>
        )}
      </div>
    </div>
  );
}
