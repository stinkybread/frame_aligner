import React, { useEffect, useState } from "react";
import { ChevronDown, RefreshCw, Square } from "lucide-react";
import { apiJson, fmtTime, fmtTimeMs, syncPreviewUrl } from "../api";
import { syncStatus } from "../status";
import { Check } from "./fields";
import SyncTimeline from "./SyncTimeline";
import WipeCompare from "./WipeCompare";

const size = (c) => `${c.right - c.left}×${c.bottom - c.top}`;

export default function SyncView({ config, syncMap, repeats, onRepeatsChanged, onDetectRepeats, saves, job, selectedId, setSelectedId, onSync, onCancel, onGo, notify }) {
  const queue = config.pairs.filter((p) => p.enabled);
  const active = config.pairs.find((p) => p.id === selectedId) || queue[0] || config.pairs[0];
  const data = active ? syncMap[active.id] : null;
  const sol = data?.solution;

  // Everything is ticked unless unticked here; this only affects the next sync
  const [unticked, setUnticked] = useState(() => new Set());
  const chosen = queue.filter((p) => !unticked.has(p.id));
  const todo = queue.filter((p) => !syncMap[p.id]?.solution?.ok);
  const choose = (list) => {
    const keep = new Set(list.map((p) => p.id));
    setUnticked(new Set(queue.filter((p) => !keep.has(p.id)).map((p) => p.id)));
  };
  const toggle = (id) => setUnticked((prev) => {
    const next = new Set(prev);
    if (!next.delete(id)) next.add(id);
    return next;
  });

  const [scrub, setScrub] = useState(0);
  const [time, setTime] = useState(null);
  const [exact, setExact] = useState(true);
  const [align, setAlign] = useState(false);
  const [meta, setMeta] = useState(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const a = sol?.time_map?.anchors || [];
    const mid = a.length ? a[Math.floor(a.length / 2)].t_lr : null;
    setScrub(mid ?? 0);
    setTime(mid);
    setMeta(null);
  }, [active?.id, data?.updated]);

  // Resolve the match first so the image requests hit the server's cache
  useEffect(() => {
    if (!sol?.ok || time == null) return;
    let alive = true;
    setLoading(true);
    const q = new URLSearchParams({ output_dir: config.output_dir, pair_id: active.id, t_lr: time.toFixed(3), exact_match: String(exact), apply_align: String(align) });
    apiJson(`/api/preview/sync-meta?${q}`)
      .then((m) => alive && setMeta(m))
      .catch(() => alive && setMeta(null))
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
  }, [sol?.ok, time, active?.id, data?.updated, config.output_dir, exact, align, saves]);

  if (!active) {
    return (
      <div className="page-in"><div className="empty">
        Sync lines up the LR and HR timelines. <button className="link" onClick={() => onGo("videos")}>Add videos</button> first.
      </div></div>
    );
  }

  const status = syncStatus(active, job, syncMap);
  const url = (mode) => syncPreviewUrl(config.output_dir, active.id, time, mode, exact, align, `${data?.updated}-${saves}`);
  const jump = (t) => { setScrub(t); setTime(t); };
  const segs = sol?.time_map?.segments || [];
  const activeBands = (repeats?.bands_by_pair || {})[active.id] || [];
  const groups = repeats?.groups || [];
  const detectingRepeats = job.running && job.job_type === "repeats";

  const toggleBand = async (bandId, skip) => {
    try {
      const next = await apiJson("/api/projects/repeats/toggle", {
        method: "POST",
        body: JSON.stringify({ output_dir: config.output_dir, band_id: bandId, skip }),
      });
      onRepeatsChanged?.(next);
    } catch (e) {
      notify?.(e.message, { error: true });
    }
  };

  return (
    <div className="page-in">
      <div className="split g-sync">
        <section className="card" style={{ padding: 18 }}>
          <div className="row between" style={{ padding: "4px 6px 12px 12px" }}>
            <label className="row" style={{ cursor: "pointer" }}>
              <Check checked={queue.length > 0 && chosen.length === queue.length} some={chosen.length > 0} disabled={!queue.length} onChange={(e) => choose(e.target.checked ? queue : [])} />
              <span className="title">Videos</span>
            </label>
            {todo.length > 0 && todo.length < queue.length && (
              <button className="link small" onClick={() => choose(todo)}>Tick unsynced</button>
            )}
          </div>
          <div className="list pick" style={{ maxHeight: "56vh", overflowY: "auto" }}>
            {queue.map((p) => {
              const st = syncStatus(p, job, syncMap);
              return (
                <div key={p.id} className={`item ${p.id === active.id ? "active" : ""}`}>
                  <Check aria-label={`Sync ${p.name}`} checked={!unticked.has(p.id)} onChange={() => toggle(p.id)} />
                  <button className="pick-btn ellipsis" aria-current={p.id === active.id} onClick={() => setSelectedId(p.id)}>{p.name}</button>
                  <span className={`tag ${st.tone} num`}>{st.text}</span>
                </div>
              );
            })}
            {!queue.length && <p className="dim" style={{ padding: 12 }}>No videos are ticked on the Videos page.</p>}
          </div>
          {job.running && job.job_type === "sync" ? (
            <button className="btn stop" style={{ width: "100%", marginTop: 14 }} onClick={onCancel}><Square size={14} fill="currentColor" /> Stop syncing, {Math.round(job.progress * 100)}%</button>
          ) : <button className="btn primary" style={{ width: "100%", marginTop: 14 }} disabled={job.busy || !chosen.length} onClick={() => onSync(chosen.map((p) => p.id))}>
            <RefreshCw size={16} /> {chosen.length === queue.length ? "Sync all" : "Sync selected"} ({chosen.length})
          </button>}
        </section>

        <div className="stack" style={{ minWidth: 0, gap: 16 }}>
          <section className="card">
            <div className="card-head">
              <div style={{ minWidth: 0 }}>
                <h1 className="title" style={{ fontSize: 28, fontWeight: 300 }}>{active.name}</h1>
                <span className="dim">
                  {sol?.ok
                    ? `${segs.length === 1 ? "One continuous stretch" : `${segs.length} stretches with edits between them`}, from ${sol.time_map.anchors.length} matched points`
                    : status.error ? "" : job.running && status.text === "Syncing" ? "Matching the two timelines" : "Not synced yet"}
                </span>
              </div>
              <div className="row">
                <button className="btn" disabled={job.busy || !active.enabled} onClick={() => onSync([active.id])}>
                  <RefreshCw size={15} /> {sol ? "Sync again" : "Sync this video"}
                </button>
                {sol?.ok && <button className="btn" onClick={() => onGo("export")}>Continue to Export</button>}
              </div>
            </div>
            {status.error && <div className="notice"><strong>Sync failed.</strong> {status.error}</div>}
            {sol?.ok ? (
              <SyncTimeline timeMap={sol.time_map} duration={data.lr_info?.duration} selectedTime={time} repeatBands={activeBands} onSelectTime={jump} />
            ) : !status.error && (
              <div className="empty">After syncing, the offset between LR and HR is plotted here.</div>
            )}
          </section>

          {queue.length >= 2 && (
            <section className="card">
              <div className="card-head">
                <div>
                  <h2 className="title">Repeated openings &amp; endings</h2>
                  <span className="dim small">
                    {groups.length
                      ? groups.map((g) => `${g.label}: kept in ${g.kept_in}, skipped in ${g.skipped_count} other${g.skipped_count === 1 ? "" : "s"}`).join(" · ")
                      : "Find intros and outros shared across episodes so they are processed once instead of every episode."}
                  </span>
                </div>
                {detectingRepeats ? (
                  <button className="btn stop sm" onClick={onCancel}><Square size={12} fill="currentColor" /> Stop ({Math.round((job.progress || 0) * 100)}%)</button>
                ) : (
                  <button className="btn sm" disabled={job.busy} onClick={onDetectRepeats}>
                    <RefreshCw size={14} /> {groups.length ? "Scan again" : "Find repeated OP/ED"}
                  </button>
                )}
              </div>
              {activeBands.length > 0 && (
                <div className="list">
                  {activeBands.map((b) => (
                    <div key={b.id} className="item">
                      <div className="grow">
                        <div className="item-name">{b.label} <span className="dim small num">({fmtTime(b.start)} – {fmtTime(b.end)})</span></div>
                        <div className="small dim">
                          {b.skip ? `Skipped during alignment (kept in ${b.kept_in}).` : "Kept and aligned in this episode."}
                          {b.visual_match && b.visual_match !== "reference" ? ` Visual match ${b.visual_match}.` : ""}
                        </div>
                      </div>
                      <label className="row small" style={{ gap: 8, cursor: "pointer" }}>
                        <span>{b.skip ? "Skipped" : "Kept"}</span>
                        <input type="checkbox" role="switch" className="switch" checked={!b.skip} onChange={(e) => toggleBand(b.id, !e.target.checked)} />
                      </label>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {sol?.ok && time != null && (
            <section className="card">
              <div className="card-head">
                <h2 className="title">Check a frame</h2>
                <div className="row wrap" style={{ gap: 18 }}>
                  <label className="row small" style={{ gap: 8, cursor: "pointer" }}><Check checked={exact} onChange={(e) => setExact(e.target.checked)} /> Match exact frame</label>
                  <label className="row small" style={{ gap: 8, cursor: "pointer" }}><Check checked={align} onChange={(e) => setAlign(e.target.checked)} /> Preview alignment</label>
                </div>
              </div>
              <div className="row" style={{ marginBottom: 14 }}>
                <span className="num dim">{fmtTime(scrub)}</span>
                <input
                  type="range" aria-label="Time in the LR video" min={0} max={Math.max(1, Math.floor(data.lr_info?.duration || 1))} step={1} value={scrub}
                  onChange={(e) => setScrub(Number(e.target.value))}
                  onPointerUp={(e) => setTime(Number(e.target.value))}
                  onKeyUp={(e) => setTime(Number(e.target.value))}
                />
                <span className="num dim">{fmtTime(data.lr_info?.duration)}</span>
              </div>
              {loading || !meta ? (
                <div className="wipe-stage" style={{ display: "grid", placeItems: "center", color: "#cfcfcf" }}>{loading ? "Finding the matching frame" : "No frame could be matched at this time. Try another point."}</div>
              ) : (
                <WipeCompare lrUrl={url("lr")} hrUrl={url("hr")} overlayUrl={url("overlay")} leftLabel={`LR ${fmtTimeMs(meta.t_lr_actual)}`} rightLabel={`HR ${fmtTimeMs(meta.t_hr_matched)}`} />
              )}
              {meta && !loading && (
                <div className="row wrap" style={{ marginTop: 12, gap: 8 }}>
                  {meta.match_ncc != null && <span className={`tag num ${meta.match_ncc >= config.sampling.match_min_ncc ? "ok" : "warn"}`}>Match {meta.match_ncc.toFixed(3)}</span>}
                  {meta.aligned && <span className="tag ok num">Aligned {meta.align_ncc_before?.toFixed(3)} to {meta.align_ncc_after?.toFixed(3)}</span>}
                  {meta.is_live_blended && <span className="tag warn">Blended frame, would be rejected</span>}
                </div>
              )}
            </section>
          )}

          {sol?.ok && (
            <details className="card tool">
              <summary><span className="title">Details</span><ChevronDown size={18} /></summary>
              <dl className="facts num" style={{ marginTop: 16 }}>
                <dt>Scale, HR to LR</dt><dd>{sol.spatial_scale_x ? `${sol.spatial_scale_x.toFixed(4)} wide, ${sol.spatial_scale_y.toFixed(4)} high` : "Not solved"}</dd>
                <dt>Picture overlap</dt><dd>{Math.round((sol.spatial_overlap || 0) * 100)}% from {(sol.spatial_inliers || 0).toLocaleString()} matches</dd>
                <dt>Stretch in LR</dt><dd>{!data.distortion ? "Checked when the queue runs" : data.distortion.grid ? `Up to ${data.distortion.grid.largest_px.toFixed(1)} pixels, the same in every frame. ${config.align.correct_distortion ? "HR follows it." : "Not corrected, it's off in Settings."}` : "None"}</dd>
                <dt>Picture inside borders</dt><dd>LR {sol.lr_border_crop ? size(sol.lr_border_crop) : "full frame"}, HR {sol.hr_border_crop ? size(sol.hr_border_crop) : "full frame"}</dd>
                <dt>Field-of-view crop</dt><dd>{sol.hr_fov_crop || sol.lr_fov_crop ? [sol.lr_fov_crop && `LR ${size(sol.lr_fov_crop)}`, sol.hr_fov_crop && `HR ${size(sol.hr_fov_crop)}`].filter(Boolean).join(", ") : "None needed"}</dd>
                {segs.map((s, i) => {
                  const off = (s.a - 1) * s.lr_start + s.b;
                  return (
                    <React.Fragment key={i}>
                      <dt>{fmtTime(s.lr_start)} to {fmtTime(s.lr_end)}</dt>
                      <dd>offset {off >= 0 ? "+" : "−"}{Math.abs(off).toFixed(2)}s, rate {s.a.toFixed(5)}, match {s.mean_score.toFixed(3)} over {s.n_anchors} points</dd>
                    </React.Fragment>
                  );
                })}
              </dl>
            </details>
          )}
        </div>
      </div>
    </div>
  );
}
