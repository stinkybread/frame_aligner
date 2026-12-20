import React, { useEffect, useState } from "react";
import { Activity, Crop, ListChecks, Play, RefreshCw } from "lucide-react";
import { apiJson, fmtTime, fmtTimeMs, syncPreviewUrl } from "../api";
import SyncTimeline from "./SyncTimeline";
import WipeCompare from "./WipeCompare";

export default function SyncInspectorView({
  config,
  syncMap,
  selectedPairId,
  setSelectedPairId,
  jobState,
  onRunSync,
  onGoRun,
}) {
  const pairs = config.pairs || [];
  const jobRunning = jobState.running;

  // Sync queue: every enabled pair is selected unless the user unticks it here
  const [unticked, setUnticked] = useState(() => new Set());
  const queue = pairs.filter((p) => p.enabled);
  const chosen = queue.filter((p) => !unticked.has(p.id));
  const allChosen = queue.length > 0 && chosen.length === queue.length;
  const notSynced = queue.filter((p) => !syncMap[p.id]?.solution?.ok);
  const lastFailures = !jobRunning && jobState.job_type === "sync" && jobState.result?.output_dir === config.output_dir
    ? jobState.result.failed || []
    : [];

  const toggleChosen = (id) => {
    setUnticked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };
  const chooseOnly = (list) => {
    const keep = new Set(list.map((p) => p.id));
    setUnticked(new Set(queue.filter((p) => !keep.has(p.id)).map((p) => p.id)));
  };

  const activePair = pairs.find((p) => p.id === selectedPairId) || pairs[0];
  const syncData = activePair ? syncMap[activePair.id] : null;
  const sol = syncData?.solution;
  const lrInfo = syncData?.lr_info;

  const [scrubTime, setScrubTime] = useState(null);
  const [previewTime, setPreviewTime] = useState(null);
  const [exactMatch, setExactMatch] = useState(true);
  const [applyAlign, setApplyAlign] = useState(false);
  const [previewMeta, setPreviewMeta] = useState(null);
  const [metaLoading, setMetaLoading] = useState(false);

  useEffect(() => {
    if (sol?.time_map?.anchors?.length) {
      const mid = sol.time_map.anchors[Math.floor(sol.time_map.anchors.length / 2)].t_lr;
      setScrubTime(mid);
      setPreviewTime(mid);
    } else {
      setScrubTime(null);
      setPreviewTime(null);
      setPreviewMeta(null);
    }
  }, [activePair?.id, syncData?.updated]);

  // Pre-resolve exact frame match + populate backend cache before img tags hit /api/preview/sync
  useEffect(() => {
    if (!sol?.ok || previewTime == null || !activePair) return;
    let alive = true;
    setMetaLoading(true);
    const q = new URLSearchParams({
      output_dir: config.output_dir,
      pair_id: activePair.id,
      t_lr: String(previewTime.toFixed(3)),
      exact_match: String(exactMatch),
      apply_align: String(applyAlign),
    });
    apiJson(`/api/preview/sync-meta?${q.toString()}`)
      .then((m) => { if (alive) setPreviewMeta(m); })
      .catch(() => { if (alive) setPreviewMeta(null); })
      .finally(() => { if (alive) setMetaLoading(false); });
    return () => { alive = false; };
  }, [sol?.ok, previewTime, activePair?.id, config.output_dir, exactMatch, applyAlign]);

  if (!activePair) {
    return (
      <div className="card" style={{ textAlign: "center", padding: 36, color: "var(--text-dim)" }}>
        Add video pairs in <strong>1. Sources & Setup</strong> first.
      </div>
    );
  }

  const predictHr = (t) => {
    if (!sol?.time_map?.segments?.length || t == null) return null;
    const segs = sol.time_map.segments;
    const seg = segs.find((s) => t >= s.lr_start && t <= s.lr_end) || segs[0];
    return seg.a * t + seg.b;
  };

  const predHr = predictHr(previewTime);

  return (
    <div>
      {/* Batch sync queue */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title"><ListChecks size={16} color="var(--accent)" /> Sync Videos</div>
            <div className="card-sub">All videos are ticked by default. Click a name to inspect it below.</div>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            {notSynced.length > 0 && notSynced.length < queue.length && (
              <button className="btn" disabled={jobRunning} onClick={() => chooseOnly(notSynced)}>
                Select Unsynced ({notSynced.length})
              </button>
            )}
            <button
              className="btn btn-primary"
              disabled={jobRunning || !chosen.length}
              onClick={() => onRunSync(chosen.map((p) => p.id))}
            >
              <RefreshCw size={13} /> {allChosen || !chosen.length ? "Sync All" : "Sync Selected"} ({chosen.length})
            </button>
          </div>
        </div>

        {queue.length === 0 ? (
          <div style={{ fontSize: 12.5, color: "var(--text-dim)" }}>
            No videos are ticked in <strong>1. Sources & Setup</strong>.
          </div>
        ) : (
          <div style={{ maxHeight: 260, overflowY: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th style={{ width: 32 }}>
                    <input
                      type="checkbox"
                      aria-label="Select all videos to sync"
                      checked={allChosen}
                      ref={(el) => { if (el) el.indeterminate = chosen.length > 0 && !allChosen; }}
                      onChange={(e) => chooseOnly(e.target.checked ? queue : [])}
                    />
                  </th>
                  <th>Video</th>
                  <th style={{ width: 200 }}>Sync Status</th>
                </tr>
              </thead>
              <tbody>
                {queue.map((p) => {
                  const ps = syncMap[p.id]?.solution;
                  const failure = lastFailures.find((f) => f.pair_id === p.id);
                  const isSyncing = jobRunning && jobState.stage === "sync" && jobState.pair_id === p.id;
                  return (
                    <tr key={p.id}>
                      <td>
                        <input type="checkbox" aria-label={`Sync ${p.name}`} checked={!unticked.has(p.id)} onChange={() => toggleChosen(p.id)} />
                      </td>
                      <td style={{ cursor: "pointer" }} onClick={() => setSelectedPairId(p.id)}>
                        <span style={{ fontWeight: 600, color: p.id === activePair?.id ? "var(--accent)" : undefined }}>{p.name}</span>
                        {failure && <div style={{ fontSize: 11, color: "var(--red)", marginTop: 2 }}>{failure.error}</div>}
                      </td>
                      <td>
                        {isSyncing ? (
                          <span className="badge badge-info">Syncing…</span>
                        ) : failure || (ps && !ps.ok) ? (
                          <span className="badge badge-err">FAILED</span>
                        ) : ps?.ok ? (
                          <span className="badge badge-ok">OK • {((ps.time_map?.confidence || 0) * 100).toFixed(0)}%</span>
                        ) : (
                          <span className="badge badge-dim">Not synced</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Header selector */}
      <div className="card">
        <div className="card-header" style={{ marginBottom: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <div className="card-title"><Activity size={16} color="var(--accent)" /> Pre-Flight Sync & Mutual-FOV Inspector</div>
            <select value={activePair.id} onChange={(e) => setSelectedPairId(e.target.value)}>
              {pairs.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button className="btn" disabled={jobRunning} onClick={() => onRunSync([activePair.id])}>
              <RefreshCw size={13} /> Sync This Video
            </button>
            {sol?.ok && (
              <button className="btn btn-primary" onClick={onGoRun}>
                <Play size={13} /> Proceed to Align
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Diagnostic KPIs */}
      {sol && (
        <div className="grid-4" style={{ marginBottom: 16 }}>
          <div className="stat-box">
            <div className="stat-label">Sync Confidence</div>
            <div className="stat-value" style={{ color: sol.ok ? "var(--green)" : "var(--red)" }}>
              {(sol.time_map.confidence * 100).toFixed(0)}%
            </div>
            <div style={{ fontSize: 11, color: "var(--text-dim)" }}>
              {sol.time_map.segments.length} segment(s) • {sol.time_map.anchors.length} anchors ({sol.time_map.mode_used})
            </div>
          </div>
          <div className="stat-box">
            <div className="stat-label">Detected Borders</div>
            <div className="stat-value" style={{ fontSize: 15 }}>
              {sol.hr_border_crop ? `HR ${sol.hr_border_crop.right - sol.hr_border_crop.left}×${sol.hr_border_crop.bottom - sol.hr_border_crop.top}` : "HR Full"}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-dim)" }}>
              {sol.lr_border_crop ? `LR ${sol.lr_border_crop.right - sol.lr_border_crop.left}×${sol.lr_border_crop.bottom - sol.lr_border_crop.top}` : "LR Full"}
            </div>
          </div>
          <div className="stat-box">
            <div className="stat-label">Spatial Scale (HR→LR)</div>
            <div className="stat-value" style={{ fontSize: 15 }}>
              {sol.spatial_scale_x ? `${sol.spatial_scale_x.toFixed(4)} / ${sol.spatial_scale_y.toFixed(4)}` : "—"}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-dim)" }}>
              {sol.spatial_inliers} RANSAC inliers • {(sol.spatial_overlap * 100).toFixed(0)}% overlap
            </div>
          </div>
          <div className="stat-box">
            <div className="stat-label">Mutual-FOV Crop</div>
            <div className="stat-value" style={{ fontSize: 15 }}>
              {sol.hr_fov_crop ? `HR ${sol.hr_fov_crop.right - sol.hr_fov_crop.left}×${sol.hr_fov_crop.bottom - sol.hr_fov_crop.top}` : sol.lr_fov_crop ? `LR ${sol.lr_fov_crop.right - sol.lr_fov_crop.left}×${sol.lr_fov_crop.bottom - sol.lr_fov_crop.top}` : "Matched"}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-dim)" }}>
              {sol.spatial_method || "none"}
            </div>
          </div>
        </div>
      )}

      {/* Timeline chart */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title">Piecewise Timeline Map (HR − LR Offset vs. Time)</div>
            <div className="card-sub">Automatically captures start offsets, analog/PAL drift slopes, and LaserDisc side-breaks or edit jumps.</div>
          </div>
        </div>

        <SyncTimeline
          timeMap={sol?.time_map}
          duration={lrInfo?.duration || 1}
          selectedTime={previewTime}
          onSelectTime={(t) => {
            setScrubTime(t);
            setPreviewTime(t);
          }}
        />

        {sol?.time_map?.segments?.length > 0 && (
          <div style={{ marginTop: 12, overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Segment</th>
                  <th>LR Range</th>
                  <th>Rate Slope (a)</th>
                  <th>Offset at Start</th>
                  <th>Anchors</th>
                  <th>Mean NCC</th>
                </tr>
              </thead>
              <tbody>
                {sol.time_map.segments.map((seg, i) => (
                  <tr key={i}>
                    <td className="mono">#{i + 1}</td>
                    <td className="mono">{fmtTime(seg.lr_start)} – {fmtTime(seg.lr_end)}</td>
                    <td className="mono">{seg.a.toFixed(5)}</td>
                    <td className="mono">{((seg.a - 1) * seg.lr_start + seg.b >= 0 ? "+" : "") + ((seg.a - 1) * seg.lr_start + seg.b).toFixed(2)}s</td>
                    <td className="mono">{seg.n_anchors}</td>
                    <td className="mono" style={{ color: "var(--green)" }}>{seg.mean_score.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Live Visual Wipe Verification */}
      {sol?.ok && previewTime != null && (
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title"><Crop size={15} color="var(--accent)" /> Live Synced Frame Preview {applyAlign ? "(Sub-Pixel Aligned)" : exactMatch ? "(Exact Layer-2 Matched Frame)" : "(Coarse TimeMap Only)"}</div>
              <div className="card-sub mono">
                LR {fmtTimeMs(previewMeta?.t_lr_actual ?? previewTime)} ↔ HR {fmtTimeMs(previewMeta?.t_hr_matched ?? predHr)}
                {previewMeta?.match_ncc != null && (
                  <> • Match NCC <strong style={{ color: "var(--green)" }}>{previewMeta.match_ncc.toFixed(3)}</strong> (Δ from TimeMap {previewMeta.delta_from_pred_sec >= 0 ? "+" : ""}{previewMeta.delta_from_pred_sec.toFixed(3)}s)</>
                )}
                {previewMeta?.aligned && (
                  <> • Align NCC <strong style={{ color: "var(--accent)" }}>{previewMeta.align_ncc_before?.toFixed(3)} → {previewMeta.align_ncc_after?.toFixed(3)}</strong> ({previewMeta.align_method})</>
                )}
                {previewMeta?.is_live_blended && (
                  <> • <span style={{ color: "var(--amber)" }}>BLENDED FRAME DETECTED (gain {previewMeta.blend_gain})</span></>
                )}
              </div>
            </div>
            <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap", fontSize: 12 }}>
              <label style={{ display: "flex", alignItems: "center", gap: 5, cursor: "pointer" }}>
                <input type="checkbox" checked={exactMatch} onChange={(e) => setExactMatch(e.target.checked)} />
                Exact Frame Match
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 5, cursor: "pointer" }}>
                <input type="checkbox" checked={applyAlign} onChange={(e) => setApplyAlign(e.target.checked)} />
                Test Sub-Pixel Align
              </label>
            </div>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
            <span className="mono" style={{ fontSize: 12, color: "var(--text-dim)" }}>{fmtTime(scrubTime)}</span>
            <input
              type="range"
              style={{ flex: 1 }}
              min={0}
              max={Math.max(1, Math.floor(lrInfo?.duration || 100))}
              step={1}
              value={scrubTime ?? 0}
              onChange={(e) => setScrubTime(Number(e.target.value))}
              onMouseUp={() => setPreviewTime(scrubTime)}
              onTouchEnd={() => setPreviewTime(scrubTime)}
            />
            <button className="btn btn-sm" disabled={metaLoading} onClick={() => setPreviewTime(scrubTime)}>
              {metaLoading ? "Matching..." : "Load Frame"}
            </button>
          </div>

          {!metaLoading && (
            <WipeCompare
              lrUrl={syncPreviewUrl(config.output_dir, activePair.id, previewTime, "lr", exactMatch, applyAlign)}
              hrUrl={syncPreviewUrl(config.output_dir, activePair.id, previewTime, "hr", exactMatch, applyAlign)}
              overlayUrl={syncPreviewUrl(config.output_dir, activePair.id, previewTime, "overlay", exactMatch, applyAlign)}
              leftLabel={`LR @ ${fmtTimeMs(previewMeta?.t_lr_actual ?? previewTime)}`}
              rightLabel={`HR @ ${fmtTimeMs(previewMeta?.t_hr_matched ?? predHr)}`}
              allowDiagnostics={false}
            />
          )}
        </div>
      )}
    </div>
  );
}
