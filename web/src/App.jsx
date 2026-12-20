import React, { useEffect, useRef, useState } from "react";
import {
  Activity,
  Check,
  ChevronDown,
  Cpu,
  FolderOpen,
  Layers,
  Play,
  Sliders,
  Sparkles,
  Square,
} from "lucide-react";
import { apiJson } from "./api";
import ProjectModal from "./components/ProjectModal";
import SetupView from "./components/SetupView";
import SyncInspectorView from "./components/SyncInspectorView";
import RunView from "./components/RunView";
import ReviewExportView from "./components/ReviewExportView";

const DEFAULT_CONFIG = {
  project_name: "New Dataset",
  output_dir: "D:\\FrameAligner_Projects\\default",
  pairs: [],
  preprocess: {
    deinterlace_mode: "auto",
    deinterlace_filter: "bwdif",
    chroma_upsample_lanczos: true,
    hdr_tonemap_mode: "auto",
    crop_black_borders: true,
    black_threshold: 16,
    crop_white_borders: false,
    white_threshold: 240,
    border_probe_samples: 16,
    min_content_dim: 200,
    lr_resize_mode: "none",
    lr_resize_width: 720,
    lr_resize_height: 540,
    lr_resize_aspect: "4:3",
    lr_resize_aspect_base: "height",
    lr_resize_scaler: "bilinear",
  },
  sync: {
    mode: "auto",
    probe_count: 18,
    fast_search_window_sec: 30.0,
    expanded_search_window_sec: 150.0,
    bisect_jump_threshold_sec: 1.2,
    bisect_max_depth: 4,
    min_anchor_ncc: 0.65,
    blind_burst_count: 10,
    blind_burst_frames: 6,
    blind_burst_step_sec: 1.0,
    blind_hr_index_step_sec: 2.0,
    blind_rate_min: 0.94,
    blind_rate_max: 1.06,
    enable_mutual_fov: true,
    spatial_samples: 12,
  },
  sampling: {
    mode: "scene",
    scene_threshold: 0.22,
    min_scene_gap_sec: 0.35,
    interval_sec: 1.0,
    max_frames_per_pair: 0,
    enable_low_info_filter: true,
    low_info_variance_min: 90.0,
    low_info_detail_min: 3.5,
    low_info_require_both: true,
    phash_dedupe_threshold: 4,
    hr_window_sec: 1.8,
    match_min_ncc: 0.68,
    fine_radius_frames: 4,
    enable_live_blend_gate: true,
    live_blend_gain_threshold: 1.2,
    live_blend_min_alpha: 0.15,
  },
  align: {
    scale: 2,
    mode: "warp_hr",
    geometric_model: "scale_shift",
    enable_ecc_refine: true,
    ecc_iterations: 60,
    flow_method: "dis",
    flow_smooth_sigma: 12.0,
    flow_max_displacement_px: 8.0,
    raft_auto_stepdown: true,
    max_flow_grad_range: 3.25,
    max_flow_grad_std: 0.15,
    min_post_align_ncc: 0.72,
    min_lr_width: 256,
    min_lr_height: 256,
  },
  qc: {
    enable_ghost_check: true,
    ghost_quarantine: true,
    ghost_strong_alpha: 0.25,
    ghost_light_alpha: 0.12,
    ghost_quarantine_light: false,
    ghost_min_blocks: 3,
    ghost_blur_sigma: 1.0,
    ghost_block_px: 64,
    ghost_max_shift: 24,
    ghost_check_foreign: true,
    ghost_foreign_min_pct: 1.0,
    ghost_check_color_consistency: false,
    ghost_color_share_thr: 0.16,
    enable_artifact_qc: true,
    max_black_border_ratio: 0.05,
    black_border_threshold: 10,
    edge_std_threshold: 4.0,
  },
  color: {
    enable_variants: true,
    variants: ["HR", "LR_HRColor"],
    method: "coupled_regrade",
    preserve_luminance: false,
    edge_drop: 0.25,
    use_tone_curves: true,
  },
  curation: {
    naming_scheme: "prefixed",
    generate_manifest: true,
    enable_quality_ranking: true,
    keep_fraction: 0.8,
    ranking_method: "soft_pareto",
    weight_edge_sharpness: 2.0,
    weight_detail: 2.0,
    weight_blockiness: 1.0,
    weight_ringing: 1.0,
    weight_noise: 1.0,
    enable_tiling: true,
    tile_mode: "sharpness_nms",
    hr_tile_size: 512,
    tile_stride: 64,
    tile_overlap: 32,
    tile_min_distance: 0,
    tile_max_per_image: 4,
    tile_local_factor: 0.3,
    tile_global_percentile: 25.0,
    create_validation_set: true,
    val_size: 12,
    val_method: "diversity",
    val_min_phash_distance: 8,
  },
};

export default function App() {
  const [tab, setTab] = useState("setup"); // setup | sync | run | review
  const [health, setHealth] = useState(null);
  const [presets, setPresets] = useState({});
  const [activePreset, setActivePreset] = useState("anime_ld_bd");

  const [projectReady, setProjectReady] = useState(false);
  const [projectModalOpen, setProjectModalOpen] = useState(true);
  const [saveState, setSaveState] = useState("saved"); // saved | saving

  const [config, setConfig] = useState(DEFAULT_CONFIG);
  const [syncMap, setSyncMap] = useState({});
  const [recordsSummary, setRecordsSummary] = useState({});

  const [selectedPairId, setSelectedPairId] = useState("");
  const [reviewTarget, setReviewTarget] = useState({ pairName: "", filename: "" });

  const [jobState, setJobState] = useState({ running: false, stage: "", progress: 0, message: "Idle" });
  const [liveCounts, setLiveCounts] = useState({});
  const [liveSampling, setLiveSampling] = useState({});
  const [recentPairs, setRecentPairs] = useState([]);
  const [logs, setLogs] = useState([]);
  const [lastExportResult, setLastExportResult] = useState(null);

  const [toast, setToast] = useState(null);
  const toastTimer = useRef(null);
  const autosaveTimer = useRef(null);
  const skipNextAutosave = useRef(true);
  const mainPaneRef = useRef(null);

  const notify = (text, isError = false) => {
    setToast({ text, isError });
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 4500);
  };

  // Initial health & presets fetch
  useEffect(() => {
    apiJson("/api/health").then(setHealth).catch(() => {});
    apiJson("/api/presets").then(setPresets).catch(() => {});
  }, []);

  // Auto-save project.json whenever config edits settle (debounced 500ms)
  useEffect(() => {
    if (!projectReady || !config.output_dir) return;
    if (skipNextAutosave.current) {
      skipNextAutosave.current = false;
      return;
    }
    setSaveState("saving");
    if (autosaveTimer.current) clearTimeout(autosaveTimer.current);
    autosaveTimer.current = setTimeout(() => {
      apiJson("/api/project/save", { method: "POST", body: JSON.stringify(config) })
        .then(() => setSaveState("saved"))
        .catch(() => setSaveState("saved"));
    }, 500);
    return () => {
      if (autosaveTimer.current) clearTimeout(autosaveTimer.current);
    };
  }, [config, projectReady]);

  // WebSocket live event stream with auto-reconnect
  useEffect(() => {
    let ws;
    let alive = true;
    const connect = () => {
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${window.location.host}/ws`);
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "snapshot") {
            if (msg.state) setJobState(msg.state);
            if (msg.logs) setLogs(msg.logs);
          } else if (msg.type === "job_started") {
            setJobState(msg.state);
            setLogs((prev) => [...prev.slice(-200), { message: `Started ${msg.job_type} job` }]);
          } else if (msg.type === "progress") {
            setJobState((prev) => ({ ...prev, running: true, pair_id: msg.pair_id, stage: msg.stage, progress: msg.progress, message: msg.message }));
            if (msg.counts) setLiveCounts(msg.counts);
            if (msg.sampling) setLiveSampling(msg.sampling);
          } else if (msg.type === "log") {
            setLogs((prev) => [...prev.slice(-200), msg]);
          } else if (msg.type === "sync_ready") {
            setSyncMap((prev) => ({ ...prev, [msg.pair_id]: msg.data }));
          } else if (msg.type === "pair_item") {
            if (msg.counts) setLiveCounts(msg.counts);
            if (msg.record) {
              setRecentPairs((prev) => [msg.record, ...prev].slice(0, 48));
            }
          } else if (msg.type === "done") {
            setJobState(msg.state);
            setLogs((prev) => [...prev.slice(-200), { message: `Job finished (${msg.job_type})` }]);
            if (msg.job_type === "export" && msg.result) {
              setLastExportResult(msg.result);
              notify("Dataset export complete!");
            } else if (msg.job_type === "sync") {
              const ok = msg.result?.synced?.length || 0;
              const bad = msg.result?.failed || [];
              if (msg.cancelled) notify(`Sync cancelled (${ok} finished).`);
              else if (bad.length) notify(`Synced ${ok} of ${ok + bad.length}. Failed: ${bad.map((f) => f.name).join(", ")}`, true);
              else notify(`Sync complete: ${ok} video${ok === 1 ? "" : "s"}.`);
            } else if (msg.job_type === "pipeline" || msg.job_type === "align") {
              const isFull = msg.job_type === "pipeline";
              const done = msg.result?.pairs || [];
              const bad = msg.result?.failed || [];
              setRecordsSummary((prev) => {
                const next = { ...prev };
                done.forEach((p) => {
                  next[p.pair_name] = {
                    total: p.counts.matched,
                    kept: p.counts.kept,
                    quarantined: p.counts.quarantined,
                    failed: p.counts.align_failed,
                  };
                });
                return next;
              });
              if (msg.result?.export) setLastExportResult(msg.result.export);
              if (msg.cancelled) notify(isFull ? "Full pipeline cancelled." : "Alignment cancelled.");
              else if (bad.length) notify(`${isFull ? "Pipeline" : "Alignment"} finished. Failed and skipped: ${bad.map((f) => f.name).join(", ")}`, true);
              else notify(isFull ? "Full pipeline complete. Dataset exported!" : "Alignment complete!");
            }
          } else if (msg.type === "error") {
            setJobState(msg.state);
            setLogs((prev) => [...prev.slice(-200), msg]);
            notify(msg.error || "Job failed", true);
          }
        } catch {}
      };
      ws.onclose = () => {
        if (alive) setTimeout(connect, 2000);
      };
    };
    connect();
    return () => {
      alive = false;
      if (ws) ws.close();
    };
  }, []);

  const handleProjectLoaded = (data, presetKey = null) => {
    skipNextAutosave.current = true;
    setConfig(data.config);
    setSyncMap(data.sync || {});
    setRecordsSummary(data.records_summary || {});
    setSelectedPairId(data.config.pairs?.[0]?.id || "");
    setReviewTarget({ pairName: data.config.pairs?.[0]?.name || "", filename: "" });
    setRecentPairs([]);
    setLiveCounts({});
    setLiveSampling({});
    setLastExportResult(null);
    if (presetKey) setActivePreset(presetKey);
    setProjectReady(true);
    setSaveState("saved");
    setTab("setup");
  };

  const handlePairsReplaced = (newPairs) => {
    // Clear stale syncMap entries so changed LR/HR paths never show old cached sync
    setSyncMap({});
    setSelectedPairId(newPairs[0]?.id || "");
    setConfig((prev) => ({ ...prev, pairs: newPairs }));
  };

  const applyPreset = (key) => {
    const p = presets[key];
    if (!p) return;
    setActivePreset(key);
    setConfig((prev) => ({
      ...p.config,
      project_name: prev.project_name,
      output_dir: prev.output_dir,
      pairs: prev.pairs,
    }));
    notify(`Applied preset: ${p.label}`);
  };

  const handleRunSync = async (pairIds) => {
    if (!projectReady || !config.output_dir) {
      setProjectModalOpen(true);
      return;
    }
    try {
      await apiJson("/api/jobs/sync", {
        method: "POST",
        body: JSON.stringify({ config, pair_ids: pairIds }),
      });
      if (pairIds?.length === 1) setSelectedPairId(pairIds[0]);
      setTab("sync");
    } catch (e) {
      notify(e.message, true);
    }
  };

  const handleStartRun = async (pairIds) => {
    if (!projectReady || !config.output_dir) {
      setProjectModalOpen(true);
      return;
    }
    setRecentPairs([]);
    setLiveCounts({});
    setLiveSampling({});
    try {
      await apiJson("/api/jobs/run", {
        method: "POST",
        body: JSON.stringify({ config, pair_ids: pairIds }),
      });
      setTab("run");
    } catch (e) {
      notify(e.message, true);
    }
  };

  // One click: sync -> align & QC -> export with the project's current settings
  const handleRunPipeline = async () => {
    if (!projectReady || !config.output_dir) {
      setProjectModalOpen(true);
      return;
    }
    setRecentPairs([]);
    setLiveCounts({});
    setLiveSampling({});
    setLastExportResult(null);
    try {
      await apiJson("/api/jobs/pipeline", {
        method: "POST",
        body: JSON.stringify({ config, pair_ids: null }),
      });
      setTab("run");
    } catch (e) {
      notify(e.message, true);
    }
  };

  const goHome = () => {
    setTab("setup");
    if (mainPaneRef.current) mainPaneRef.current.scrollTop = 0;
  };

  const handleStartExport = async (exportDir) => {
    if (!projectReady || !config.output_dir) {
      setProjectModalOpen(true);
      return;
    }
    try {
      await apiJson("/api/jobs/export", {
        method: "POST",
        body: JSON.stringify({ config, export_dir: exportDir }),
      });
      notify("Export started...");
    } catch (e) {
      notify(e.message, true);
    }
  };

  const handleCancel = async () => {
    await apiJson("/api/jobs/cancel", { method: "POST" });
  };

  return (
    <div className="app-shell">
      {/* Top Bar */}
      <header className="topbar">
        <button type="button" className="brand" onClick={goHome} title="Back to Sources & Setup">
          <span className="brand-dot"><Layers size={15} /></span>
          <span>FrameAligner</span>
        </button>

        {/* Prominent Project Switcher Pill */}
        <button className="project-switcher-btn" onClick={() => setProjectModalOpen(true)} title="Switch or create a project">
          <FolderOpen size={15} color="var(--accent)" />
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 12.5, fontWeight: 600, display: "flex", alignItems: "center", gap: 6 }}>
              <span>{projectReady ? config.project_name : "Select / Create Project"}</span>
              {projectReady && (
                <span style={{ fontSize: 10.5, color: saveState === "saving" ? "var(--amber)" : "var(--green)", fontWeight: 500, display: "inline-flex", alignItems: "center", gap: 2 }}>
                  {saveState === "saving" ? "Saving..." : <><Check size={11} /> Saved</>}
                </span>
              )}
            </div>
            {projectReady && (
              <div className="mono" style={{ fontSize: 10.5, color: "var(--text-muted)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 340 }}>
                {config.output_dir}
              </div>
            )}
          </div>
          <ChevronDown size={14} color="var(--text-dim)" style={{ marginLeft: 4, flexShrink: 0 }} />
        </button>

        {jobState.running && (
          <div className="job-pill">
            <span className="mono">{Math.round((jobState.progress || 0) * 100)}%</span>
            <span style={{ maxWidth: 210, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{jobState.message}</span>
            <button className="btn btn-sm btn-danger" style={{ padding: "2px 6px" }} onClick={handleCancel}>
              <Square size={10} />
            </button>
          </div>
        )}

        <div className="hw-pill" style={{ marginLeft: "auto" }}>
          <span className="hw-dot" />
          <Cpu size={13} />
          <span>{health?.gpu ? health.gpu.replace("NVIDIA GeForce ", "") : "CPU"} • PyAV {health?.pyav || ""}</span>
        </div>
      </header>

      <div className="workspace-body">
        {/* Left Step Navigation */}
        <aside className="sidebar">
          <button className={`nav-item ${tab === "setup" ? "active" : ""}`} onClick={() => setTab("setup")}>
            <span className="nav-step">1</span>
            <Sliders size={15} /> Sources & Setup
          </button>
          <button className={`nav-item ${tab === "sync" ? "active" : ""}`} onClick={() => setTab("sync")}>
            <span className="nav-step">2</span>
            <Activity size={15} /> Sync & FOV
          </button>
          <button className={`nav-item ${tab === "run" ? "active" : ""}`} onClick={() => setTab("run")}>
            <span className="nav-step">3</span>
            <Play size={15} /> Align & Run
          </button>
          <button className={`nav-item ${tab === "review" ? "active" : ""}`} onClick={() => setTab("review")}>
            <span className="nav-step">4</span>
            <Sparkles size={15} /> Review & Export
          </button>

          <div className="sidebar-footer">
            <div style={{ fontWeight: 600, color: "var(--text)", marginBottom: 4 }}>Zero External Tools</div>
            <div>• In-process PyAV decoding</div>
            <div>• Piecewise temporal sync</div>
            <div>• Ground-up ECC + DIS/RAFT</div>
            <div>• Reversible ghost quarantine</div>
          </div>
        </aside>

        {/* Main Active Pane */}
        <main className="main-pane" ref={mainPaneRef}>
          {tab === "setup" && (
            <SetupView
              config={config}
              setConfig={setConfig}
              presets={presets}
              activePreset={activePreset}
              applyPreset={applyPreset}
              syncMap={syncMap}
              onPairsReplaced={handlePairsReplaced}
              recordsSummary={recordsSummary}
              jobRunning={jobState.running}
              onRunSync={handleRunSync}
              onRunPipeline={handleRunPipeline}
              onGoInspect={(pid) => { setSelectedPairId(pid); setTab("sync"); }}
              onOpenProjectModal={() => setProjectModalOpen(true)}
              notify={notify}
            />
          )}

          {tab === "sync" && (
            <SyncInspectorView
              config={config}
              syncMap={syncMap}
              selectedPairId={selectedPairId}
              setSelectedPairId={setSelectedPairId}
              jobState={jobState}
              onRunSync={handleRunSync}
              onGoRun={() => setTab("run")}
            />
          )}

          {tab === "run" && (
            <RunView
              config={config}
              jobState={jobState}
              liveCounts={liveCounts}
              liveSampling={liveSampling}
              recentPairs={recentPairs}
              logs={logs}
              onStartRun={handleStartRun}
              onRunPipeline={handleRunPipeline}
              onGoReview={() => setTab("review")}
              onCancel={handleCancel}
              onOpenReview={(pairName, filename) => {
                setReviewTarget({ pairName, filename });
                setTab("review");
              }}
            />
          )}

          {tab === "review" && (
            <ReviewExportView
              config={config}
              setConfig={setConfig}
              initialPairName={reviewTarget.pairName}
              initialFilename={reviewTarget.filename}
              jobRunning={jobState.running}
              lastExportResult={lastExportResult}
              onStartExport={handleStartExport}
              notify={notify}
            />
          )}
        </main>
      </div>

      <ProjectModal
        open={projectModalOpen}
        canClose={projectReady}
        currentOutputDir={config.output_dir}
        presets={presets}
        onClose={() => setProjectModalOpen(false)}
        onProjectLoaded={handleProjectLoaded}
        notify={notify}
      />

      {toast && (
        <div className={`toast ${toast.isError ? "error" : ""}`}>
          {toast.text}
        </div>
      )}
    </div>
  );
}
