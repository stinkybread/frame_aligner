import React, { useEffect, useRef, useState } from "react";
import { ChevronDown, FolderOpen, Music, Play, Square } from "lucide-react";
import { alignedPreviewUrl, openFolder, plural } from "../api";
import { runMessage, runStatus, totals } from "../status";
import AlignVisual from "./AlignVisual";

function Elapsed({ job }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!job.running) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [job.running]);
  if (!job.started_at) return null;
  const s = Math.max(0, Math.round((job.finished_at || now / 1000) - job.started_at));
  const text = s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return <span className="num">{job.running ? `${text} so far` : `Took ${text}`}</span>;
}

function MusicSwitch({ on, volume, toggle, setVolume }) {
  return (
    <div className="music">
      <button className="btn on-color" aria-pressed={on} title="Plays while the queue runs, and dings when it's done" onClick={toggle}>
        <Music size={15} /> {on ? "Music on" : "Elevator music"}
      </button>
      {on && <input type="range" aria-label="Music volume" min={0.05} max={1} step={0.05} value={volume} onChange={(e) => setVolume(Number(e.target.value))} />}
    </div>
  );
}

export default function RunView({ config, job, summary, frames, logs, music, version, onRunPipeline, onAlignOnly, onCancel, onGo, onOpenFrame, notify }) {
  const log = useRef(null);
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [logs.length]);

  const queue = config.pairs.filter((p) => p.enabled);
  // Sync and export jobs have their own pages; this one is about aligning
  const inRun = ["pipeline", "align"].includes(job.job_type);
  const running = job.running && inRun;
  const result = !job.running && inRun ? job.result : null;
  const cancelled = !job.running && inRun && job.message === "Cancelled";
  const finished = Boolean(result) && !cancelled;
  const sum = totals(inRun ? job : {});
  const now = queue.find((p) => runStatus(p, job, inRun).now);
  const hasOld = Object.values(summary).some((s) => s.kept + s.quarantined > 0);

  const title = running
    ? job.stage === "export" ? "Exporting the dataset" : now ? `${runStatus(now, job, inRun).text} ${now.name}` : "Starting"
    : job.error && inRun ? "The run stopped"
      : cancelled ? "Run cancelled"
        : finished ? (result.export ? "Dataset ready" : "Alignment finished")
          : queue.length ? "Ready to run" : "No videos ticked";
  const sub = running ? runMessage(job)
    : job.error && inRun ? job.error
      : finished && result.export ? `${plural(result.export.kept_after_ranking, "pair")} exported${result.export.tiles_created ? `, cut into ${plural(result.export.tiles_created, "tile")}` : ""}`
        : finished ? "Review the frames, then export them"
          : cancelled ? "Frames aligned before you stopped are kept"
            : queue.length ? `${plural(queue.length, "video")}. Full pipeline syncs, aligns and exports. Align only stops before export.` : "Tick some on the Videos page";

  const percent = Math.round((job.progress || 0) * 100);

  return (
    <div className="page-in">
      <div className="split g-run">
        <section className={`glow run-stage ${running ? "orange" : finished ? "done" : "idle"}`}>
          <div className="row between wrap" style={{ alignItems: "flex-start" }}>
            <div className="grow" style={{ minWidth: 240 }}>
              <h1 className="title">{title}</h1>
              <p className="num" style={{ marginTop: 4, overflowWrap: "anywhere" }}>{sub}</p>
            </div>
            {running ? (
              <div className="row wrap">
                <MusicSwitch {...music} />
                <button className="btn on-color" onClick={onCancel}><Square size={14} fill="currentColor" /> Stop</button>
              </div>
            ) : (
              <div className="row wrap">
                <MusicSwitch {...music} />
                <button className="btn on-color" disabled={job.busy || !queue.length} onClick={onAlignOnly}>Align only</button>
                <button className="btn primary" disabled={job.busy || !queue.length} onClick={onRunPipeline}><Play size={15} fill="currentColor" /> Run full pipeline</button>
              </div>
            )}
          </div>

          <div className="run-visual">
            <AlignVisual
              mode={running ? "running" : finished ? "done" : "idle"}
              text={running ? `${percent}%` : finished ? sum.kept.toLocaleString() : String(queue.length)}
              callouts={running || finished || cancelled ? [
                { label: "Kept", value: sum.kept },
                { label: "Quarantined", value: sum.quarantined },
                { label: "Dropped early", value: sum.dropped },
                { label: "Could not align", value: sum.align_failed },
              ] : []}
            />
          </div>

          <div className="row between" style={{ marginBottom: 8 }}>
            <span className="num">
              {inRun && (running || finished) ? `${queue.filter((p) => runStatus(p, job, inRun).done).length} of ${plural(queue.length, "video")} done` : ""}
            </span>
            {inRun && <Elapsed job={job} />}
          </div>
          <div className="ruler" aria-hidden="true">
            {queue.map((p) => {
              const st = runStatus(p, job, inRun);
              return <span key={p.id} className={st.now ? "now" : st.done ? "done" : st.error ? "failed" : ""} />;
            })}
          </div>
        </section>

        <section className="card" style={{ display: "flex", flexDirection: "column" }}>
          <h2 className="title" style={{ marginBottom: 8 }}>In the queue</h2>
          <div className="list" style={{ overflowY: "auto", flex: "1 1 0", minHeight: 220 }}>
            {queue.map((p) => {
              const st = runStatus(p, job, inRun);
              const c = inRun ? job.pairs?.[p.id]?.counts : null;
              return (
                <div key={p.id} className="item">
                  <div className="grow">
                    <div className="item-name ellipsis">{p.name}</div>
                    {st.error ? (
                      <div className="small" style={{ color: "var(--red-ink)", overflowWrap: "anywhere" }}>{st.error}</div>
                    ) : c && <div className="small dim num">{c.kept} kept, {c.quarantined} quarantined</div>}
                  </div>
                  <span className={`tag ${st.tone}`}>{st.text}</span>
                </div>
              );
            })}
            {!queue.length && <p className="dim">None ticked.</p>}
          </div>
          {!running && !finished && hasOld && (
            <div className="notice soft small" style={{ marginTop: 12 }}>Running again aligns every frame from scratch, including any you quarantined by hand. The current ones move to a dated folder in the project.</div>
          )}
        </section>
      </div>

      {finished && (
        <div className={`notice ${result.failed?.length ? "" : "good"} row between wrap`}>
          <div className="grow">
            {result.failed?.length > 0 && <div><strong>{plural(result.failed.length, "video")} failed and {result.failed.length === 1 ? "was" : "were"} skipped.</strong> The reason is next to each one above.</div>}
            {result.export && <div>Saved in {result.export.export_dir}</div>}
            {!result.export && !result.failed?.length && <div>Every video aligned.</div>}
          </div>
          <div className="row">
            {result.export && (
              <button className="btn on-color" onClick={() => openFolder(result.export.export_dir).catch((e) => notify(e.message, { error: true }))}>
                <FolderOpen size={16} /> Open folder
              </button>
            )}
            <button className="btn on-color" onClick={() => onGo("review")}>Review frames</button>
          </div>
        </div>
      )}

      {frames.length > 0 && (
        <section className="card">
          <div className="card-head"><h2 className="title">Latest frames</h2><span className="dim small">Click one to inspect it</span></div>
          <div className="thumbs">
            {frames.slice(0, 18).map((f) => (
              <button key={`${f.pair_name}/${f.filename}`} className="thumb" title={f.filename} onClick={() => onOpenFrame(f.pair_name, f.filename)}>
                <img src={alignedPreviewUrl(config.output_dir, f.pair_name, f.filename, "hr", { width: 320, version })} alt={f.filename} loading="lazy" />
                <em className={f.status === "kept" ? "" : "q"}>{f.status === "kept" ? "Kept" : "Quarantined"}</em>
              </button>
            ))}
          </div>
        </section>
      )}

      <details className="card tool">
        <summary><span className="title">Activity log</span><ChevronDown size={18} /></summary>
        <div className="log num" ref={log} style={{ marginTop: 14 }}>
          {logs.length ? logs.map((l, i) => (
            <div key={i} className={l.type === "error" || l.level === "error" ? "bad" : ""}>{l.message || l.error}</div>
          )) : "Nothing has run yet."}
        </div>
      </details>
    </div>
  );
}
