import React, { useEffect, useRef } from "react";
import { Play, Square, Terminal, Zap } from "lucide-react";
import { alignedPreviewUrl } from "../api";

export default function RunView({
  config,
  jobState,
  liveCounts,
  liveSampling,
  recentPairs,
  logs,
  onStartRun,
  onRunPipeline,
  onGoReview,
  onCancel,
  onOpenReview,
}) {
  const logRef = useRef(null);

  useEffect(() => {
    if (logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [logs.length]);

  const enabledCount = config.pairs.filter((p) => p.enabled).length;
  const finished = !jobState.running && ["pipeline", "align"].includes(jobState.job_type) && jobState.result?.output_dir === config.output_dir
    ? jobState.result
    : null;

  const pct = Math.round((jobState.progress || 0) * 100);

  return (
    <div>
      {/* Control Banner */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title">Streaming Alignment & Quality Control Pipeline</div>
            <div className="card-sub">
              Single-pass LR sampling → Sliding-window exact HR match → Live 3-frame blend gate → Ground-up sub-pixel alignment → Ghost QC & color variants.
            </div>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            {!jobState.running ? (
              <>
                <button className="btn" disabled={!enabledCount} onClick={() => onStartRun(null)} title="Sync if needed, then align. Stops before export.">
                  <Play size={14} /> Align Only ({enabledCount})
                </button>
                <button className="btn btn-primary" disabled={!enabledCount} onClick={onRunPipeline} title="Sync, align and export every ticked video without stopping">
                  <Zap size={14} /> Run Full Pipeline ({enabledCount})
                </button>
              </>
            ) : (
              <button className="btn btn-danger" onClick={onCancel}>
                <Square size={14} /> Stop Job
              </button>
            )}
          </div>
        </div>

        <div style={{ marginTop: 10 }}>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 6 }}>
            <span>{jobState.message || "Ready"}</span>
            <span className="mono">{pct}%</span>
          </div>
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${pct}%` }} />
          </div>
        </div>

        {finished?.export && (
          <div style={{ marginTop: 14, padding: 12, borderRadius: 8, background: "var(--green-bg)", border: "1px solid rgba(52,211,153,0.35)", fontSize: 12.5, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
            <div>
              <strong>Dataset exported:</strong> {finished.export.kept_after_ranking} of {finished.export.total_source_pairs} pairs
              {finished.export.tiles_created > 0 && ` • ${finished.export.tiles_created} tiles`}
              {finished.export.val_pairs > 0 && ` • ${finished.export.val_pairs} validation pairs`}
              <div className="mono" style={{ fontSize: 11.5, marginTop: 2, wordBreak: "break-all" }}>{finished.export.export_dir}</div>
            </div>
            <button className="btn btn-sm" onClick={onGoReview}>Review</button>
          </div>
        )}
        {finished?.failed?.length > 0 && (
          <div style={{ marginTop: 10, padding: 12, borderRadius: 8, background: "var(--red-bg)", border: "1px solid rgba(248,113,113,0.45)", fontSize: 12.5 }}>
            <strong>{finished.failed.length} video{finished.failed.length === 1 ? "" : "s"} failed and {finished.failed.length === 1 ? "was" : "were"} skipped:</strong>
            {finished.failed.map((f) => (
              <div key={f.pair_id} style={{ marginTop: 3 }}>{f.name} ({f.step}): {f.error}</div>
            ))}
          </div>
        )}

        {/* Live Telemetry Counters */}
        <div className="grid-5" style={{ marginTop: 14 }}>
          <div className="stat-box">
            <div className="stat-label">Kept Pairs</div>
            <div className="stat-value" style={{ color: "var(--green)" }}>{liveCounts.kept || 0}</div>
          </div>
          <div className="stat-box">
            <div className="stat-label">Quarantined</div>
            <div className="stat-value" style={{ color: "var(--amber)" }}>{liveCounts.quarantined || 0}</div>
          </div>
          <div className="stat-box">
            <div className="stat-label">Blend-Gated</div>
            <div className="stat-value" style={{ color: "var(--purple)" }}>{liveSampling.live_blend_rejected || 0}</div>
          </div>
          <div className="stat-box">
            <div className="stat-label">Dupes / Blank</div>
            <div className="stat-value" style={{ color: "var(--text-dim)" }}>
              {(liveSampling.dropped_duplicate || 0) + (liveSampling.dropped_low_info || 0)}
            </div>
          </div>
          <div className="stat-box">
            <div className="stat-label">Align Failed</div>
            <div className="stat-value" style={{ color: "var(--red)" }}>{liveCounts.align_failed || 0}</div>
          </div>
        </div>
      </div>

      {/* Live Thumbnail Feed */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title">Live Aligned Frame Stream</div>
            <div className="card-sub">Click any card to open full-resolution Wipe / Flicker / Ghost inspection.</div>
          </div>
          {recentPairs.length > 0 && (
            <button className="btn btn-sm" onClick={() => onOpenReview(recentPairs[0].pair_name, recentPairs[0].filename)}>
              Open Review Studio →
            </button>
          )}
        </div>

        {recentPairs.length === 0 ? (
          <div style={{ padding: 28, textAlign: "center", color: "var(--text-dim)", background: "var(--bg)", borderRadius: 8, border: "1px dashed var(--border)" }}>
            Aligned pairs will stream here in real time as the pipeline runs.
          </div>
        ) : (
          <div className="thumb-grid">
            {recentPairs.slice(0, 24).map((item) => (
              <div
                key={`${item.pair_name}-${item.filename}`}
                className="thumb-card"
                onClick={() => onOpenReview(item.pair_name, item.filename)}
              >
                <img
                  src={alignedPreviewUrl(config.output_dir, item.pair_name, item.filename, "hr")}
                  alt={item.filename}
                  loading="lazy"
                />
                <div className="thumb-meta">
                  <span className="mono" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {item.filename.replace(/\.png$/, "")}
                  </span>
                  <span className={`badge ${item.status === "kept" ? "badge-ok" : "badge-warn"}`}>
                    {item.align?.ncc_after?.toFixed(2) ?? "?"}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Console Log */}
      <div className="card">
        <div className="card-header" style={{ marginBottom: 8 }}>
          <div className="card-title"><Terminal size={14} color="var(--accent)" /> Activity Log</div>
        </div>
        <div ref={logRef} className="log-box">
          {logs.length === 0 ? (
            <div style={{ color: "var(--text-muted)" }}>No activity yet.</div>
          ) : (
            logs.map((l, i) => (
              <div key={i} style={{ color: l.type === "error" || l.level === "error" ? "var(--red)" : undefined }}>
                {l.message || l.error || JSON.stringify(l)}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
