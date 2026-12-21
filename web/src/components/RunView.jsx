import React, { useEffect, useRef, useState } from "react";
import { ChevronDown, Download, FolderOpen, Pause, Play, Square } from "lucide-react";
import { alignedPreviewUrl, apiJson, openFolder, plural, summaryImageUrl, thumbUrl } from "../api";
import { runMessage, runStatus, totals } from "../status";
import AlignVisual from "./AlignVisual";
import { QueueCard, TimeLeft } from "./QueueParts";

function Elapsed({ job }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!job.running) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [job.running]);
  if (!job.started_at) return null;
  const end = job.finished_at || now / 1000;
  const paused = (job.paused_total || 0) + (job.paused && job.paused_at ? end - job.paused_at : 0);
  const s = Math.max(0, Math.round(end - job.started_at - paused));
  const text = s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return <span className="num">{job.running ? `${text} so far` : `Took ${text}`}</span>;
}

export default function RunView({ config, job, summary, frames, aiLive, logs, version, queue, anyJob, onRunPipeline, onAlignOnly, onCancel, onPause, onResume, onGo, onOpenFrame, notify }) {
  const log = useRef(null);
  const [runSummary, setRunSummary] = useState(null);
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [logs.length]);

  useEffect(() => {
    if (!config?.output_dir) return;
    apiJson(`/api/projects/summary?${new URLSearchParams({ output_dir: config.output_dir })}`)
      .then((d) => setRunSummary(d))
      .catch(() => {});
  }, [config?.output_dir, version, job.finished_at]);

  const videos = config.pairs.filter((p) => p.enabled);
  const isAi = job.job_type === "ai_check";
  const inRun = ["pipeline", "align", "ai_check"].includes(job.job_type);
  const running = job.running && inRun;
  const result = !job.running && inRun ? job.result : null;
  const cancelled = !job.running && inRun && job.message === "Cancelled";
  const finished = Boolean(result) && !cancelled;
  const sum = totals(inRun && !isAi ? job : {});
  const now = videos.find((p) => runStatus(p, job, inRun).now);
  const hasOld = Object.values(summary).some((s) => s.kept + s.quarantined > 0);
  const aiStats = aiLive?.stats || (isAi && result ? { checked: result.checked || 0, ok: result.ok || 0, flagged: result.flagged || 0, errors: result.errors || 0, total: result.checked || 0 } : null);

  const title = running
    ? isAi ? "AI visual check" : job.stage === "ai_check" ? "AI visual check" : job.stage === "export" ? "Exporting the dataset" : now ? `${runStatus(now, job, inRun).text} ${now.name}` : "Starting"
    : job.error && inRun ? "The run stopped"
      : cancelled ? "Run cancelled"
        : finished ? (isAi ? "AI check finished" : result.export ? "Dataset ready" : "Alignment finished")
          : videos.length ? "Ready to run" : "No videos ticked";
  const elsewhere = anyJob.running && !running;
  const otherLabel = job.running
    ? (job.job_type === "sync" ? "A sync" : job.job_type === "repeats" ? "A repeat scan" : job.job_type === "recheck" ? "A difference check" : job.job_type === "export" ? "An export" : "A job")
    : anyJob.label || "Another project";
  const sub = running ? runMessage(job)
    : elsewhere ? `${otherLabel} is running now. What you start here waits its turn in the queue.`
    : job.error && inRun ? job.error
      : finished && isAi ? `${aiStats?.ok ?? 0} of ${aiStats?.checked ?? 0} sampled kept pairs passed (${aiStats?.flagged ?? 0} flagged for review)`
      : finished && result.export ? `${plural(result.export.kept_after_ranking, "pair")} exported${result.export.tiles_created ? `, cut into ${plural(result.export.tiles_created, "tile")}` : ""}`
        : finished ? "Review the frames, then export them"
          : cancelled ? "Frames aligned before you stopped are kept"
            : videos.length ? `${plural(videos.length, "video")}. Full pipeline syncs, aligns and exports. Align only stops before export.` : "Tick some on the Videos page";

  const percent = Math.round((job.progress || 0) * 100);

  return (
    <div className="page-in">
      <div className="split g-run">
        <section className={`glow run-stage ${running ? "orange" : finished ? "done" : "idle"}`}>
          <div className="row between wrap" style={{ alignItems: "flex-start" }}>
            <div className="grow" style={{ minWidth: 240 }}>
              <h1 className="title">{title}</h1>
              <p className="num" style={{ marginTop: 4, overflowWrap: "anywhere" }}>{sub}</p>
              {running && <p className="num small" style={{ marginTop: 4 }}><TimeLeft queue={queue} job={job} /></p>}
            </div>
            {running ? (
              <div className="row wrap">
                {job.pause_requested ? (
                  <button className="btn on-color" onClick={onResume}><Play size={14} fill="currentColor" /> Resume</button>
                ) : (
                  <button className="btn on-color" onClick={onPause} title="Holds the run at its next step. Memory stays in use; Stop frees it."><Pause size={14} fill="currentColor" /> Pause</button>
                )}
                <button className="btn stop" onClick={onCancel}><Square size={14} fill="currentColor" /> Stop this run</button>
              </div>
            ) : (
              <div className="row wrap">
                <button className="btn on-color" disabled={!videos.length} onClick={onAlignOnly}>{elsewhere ? "Queue align only" : "Align only"}</button>
                <button className="btn primary" disabled={!videos.length} onClick={onRunPipeline}><Play size={15} fill="currentColor" /> {elsewhere ? "Add to queue" : "Run full pipeline"}</button>
              </div>
            )}
          </div>

          <div className="run-visual">
            <AlignVisual
              mode={running ? "running" : finished ? "done" : "idle"}
              text={running ? `${percent}%` : finished ? (isAi ? `${Math.round(((aiStats?.ok || 0) / Math.max(1, aiStats?.checked || 1)) * 100)}%` : sum.kept.toLocaleString()) : String(videos.length)}
              callouts={(running || finished || cancelled) ? (
                (isAi || job.stage === "ai_check") && aiStats ? [
                  { label: "Checked", value: aiStats.checked },
                  { label: "Passed", value: aiStats.ok },
                  { label: "Flagged", value: aiStats.flagged },
                  { label: "Errors", value: aiStats.errors },
                ] : [
                  { label: "Kept", value: sum.kept },
                  { label: "Quarantined", value: sum.quarantined },
                  { label: "Dropped early", value: sum.dropped },
                  { label: "Could not align", value: sum.align_failed },
                ]
              ) : []}
            />
          </div>

          <div className="row between" style={{ marginBottom: 8 }}>
            <span className="num">
              {inRun && (running || finished) ? `${videos.filter((p) => runStatus(p, job, inRun).done).length} of ${plural(videos.length, "video")} done` : ""}
            </span>
            {inRun && <Elapsed job={job} />}
          </div>
          <div className="ruler" aria-hidden="true">
            {videos.map((p) => {
              const st = runStatus(p, job, inRun);
              return <span key={p.id} className={st.now ? "now" : st.done ? "done" : st.error ? "failed" : ""} />;
            })}
          </div>
        </section>

        <section className="card" style={{ display: "flex", flexDirection: "column" }}>
          <h2 className="title" style={{ marginBottom: 8 }}>Videos in this run</h2>
          <div className="list" style={{ overflowY: "auto", flex: "1 1 0", minHeight: 220 }}>
            {videos.map((p) => {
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
            {!videos.length && <p className="dim">None ticked.</p>}
          </div>
          {!running && !finished && hasOld && (
            <div className="notice soft small" style={{ marginTop: 12 }}>Running again aligns every frame from scratch, including any you quarantined by hand. The current ones move to a dated folder in the project.</div>
          )}
        </section>
      </div>

      <QueueCard queue={queue} job={anyJob} notify={notify} />

      {aiLive?.items?.length > 0 && (running && (isAi || job.stage === "ai_check") || (finished && isAi)) && (
        <section className="card">
          <div className="card-head">
            <div>
              <h2 className="title">Live AI check notes</h2>
              <span className="dim small num">
                {aiStats ? `${aiStats.checked}${aiStats.total ? ` of ${aiStats.total}` : ""} checked · ${aiStats.ok} passed · ${aiStats.flagged} flagged` : ""}
              </span>
            </div>
            <button className="btn sm" onClick={() => onGo("review")}>Open Review</button>
          </div>
          <div className="ai-feed">
            {aiLive.items.slice(0, 10).map((it) => (
              <button key={`${it.pair_name}/${it.filename}`} className="ai-feed-row" onClick={() => onOpenFrame(it.pair_name, it.filename)}>
                <img src={thumbUrl(config.output_dir, it.pair_name, it.filename, version)} alt="" loading="lazy" />
                <div className="grow" style={{ minWidth: 0, textAlign: "left" }}>
                  <div className="row between wrap" style={{ gap: 6 }}>
                    <span className="small num ellipsis" style={{ fontWeight: 500 }}>{it.filename}</span>
                    <span className={`tag ${it.flagged ? "warn" : "ok"}`}>{it.verdict} · {Math.round((it.confidence || 0) * 100)}%</span>
                  </div>
                  <div className="small dim ellipsis">{it.reason || "No comment."}</div>
                </div>
              </button>
            ))}
          </div>
        </section>
      )}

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

      {runSummary?.latest && !running && (() => {
        const s = runSummary.latest;
        const [bestPair, bestFile] = (s.best_frame || "").includes("/") ? s.best_frame.split("/", 2) : ["", ""];
        const sec = Math.max(0, Math.round(s.elapsed_sec || 0));
        const dur = sec < 60 ? `${sec}s` : sec < 3600 ? `${Math.floor(sec / 60)}m ${sec % 60}s` : `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`;
        const failedN = (s.failed || []).length;
        const cards = [
          ["Videos", `${s.videos_done}/${s.videos_total}`],
          ["Kept frames", (s.kept || 0).toLocaleString()],
          ["Quarantined", (s.quarantined || 0).toLocaleString()],
          [s.ai_pass_rate != null ? "AI check pass" : s.tiles ? "Tiles exported" : "Exported",
            s.ai_pass_rate != null ? `${Math.round(s.ai_pass_rate * 100)}%` : (s.tiles || s.exported || 0).toLocaleString()],
          ["Time taken", dur],
        ];
        return (
          <section className="card summary-card stack" style={{ gap: 16 }}>
            <div className="row between wrap" style={{ gap: 12 }}>
              <div>
                <div className="row" style={{ gap: 10 }}>
                  <h2 className="title">{s.project_name}</h2>
                  <span className={`tag ${failedN ? "err" : "ok"}`}>{failedN ? `${failedN} failed` : "Done"}</span>
                </div>
                <span className="dim small num">{s.job_label} · {s.finished_str}</span>
              </div>
              <div className="row wrap" style={{ gap: 8 }}>
                {runSummary.has_image && (
                  <a
                    className="btn sm"
                    style={{ textDecoration: "none" }}
                    href={summaryImageUrl(config.output_dir, s.image_file, s.finished_at)}
                    download={s.image_file || "summary.png"}
                  >
                    <Download size={14} /> Save summary.png
                  </a>
                )}
                <button className="btn sm" onClick={() => openFolder(config.output_dir).catch((e) => notify(e.message, { error: true }))}>
                  <FolderOpen size={14} /> Open folder
                </button>
              </div>
            </div>

            <div className="summary-stats">
              {cards.map(([lbl, val]) => (
                <div key={lbl} className="summary-stat">
                  <span className="dim small">{lbl}</span>
                  <strong className="num">{val}</strong>
                </div>
              ))}
            </div>

            {bestPair && bestFile && (
              <div className="summary-pair">
                {[["lr", "LR · Source"], ["hr", "HR · Aligned target"]].map(([side, label]) => (
                  <button
                    key={side}
                    className="summary-frame"
                    title="Inspect this frame in Review"
                    onClick={() => onOpenFrame(bestPair, bestFile)}
                  >
                    <img src={alignedPreviewUrl(config.output_dir, bestPair, bestFile, side, { width: 800, version: s.finished_at })} alt={label} loading="lazy" />
                    <span className="wipe-tag" style={{ left: 12 }}>{label}</span>
                  </button>
                ))}
              </div>
            )}

            {s.ai_samples?.length > 0 && (
              <div className="stack" style={{ gap: 8 }}>
                <div className="row between wrap">
                  <span className="small" style={{ fontWeight: 500 }}>
                    Sample AI check notes {s.ai_model ? <span className="dim">({s.ai_model})</span> : null}
                  </span>
                  <span className="dim small num">
                    {s.ai_checked - s.ai_flagged} of {s.ai_checked} passed · click any note to inspect
                  </span>
                </div>
                <div className="ai-feed">
                  {s.ai_samples.map((it) => (
                    <button key={`${it.pair_name}/${it.filename}`} className="ai-feed-row" onClick={() => onOpenFrame(it.pair_name, it.filename)}>
                      <img src={thumbUrl(config.output_dir, it.pair_name, it.filename, s.finished_at)} alt="" loading="lazy" />
                      <div className="grow" style={{ minWidth: 0, textAlign: "left" }}>
                        <div className="row between wrap" style={{ gap: 6 }}>
                          <span className="small num ellipsis" style={{ fontWeight: 500 }}>{it.filename}</span>
                          <span className={`tag ${it.flagged ? "warn" : "ok"}`}>{it.verdict} · {Math.round((it.confidence || 0) * 100)}%</span>
                        </div>
                        <div className="small dim">{it.reason || "No comment."}</div>
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </section>
        );
      })()}

      {frames.length > 0 && (
        <section className="card">
          <div className="card-head">
            <h2 className="title">Live frames ({Math.min(48, frames.length)})</h2>
            <span className="dim small">New frames fade in as they finish. Click any tile to inspect it in Review.</span>
          </div>
          <div className="mosaic">
            {frames.slice(0, 48).map((f) => (
              <button key={`${f.pair_name}/${f.filename}`} className="thumb mosaic-tile" title={f.filename} onClick={() => onOpenFrame(f.pair_name, f.filename)}>
                <img src={thumbUrl(config.output_dir, f.pair_name, f.filename, version)} alt={f.filename} loading="lazy" />
                <em className={f.status === "kept" ? "" : "q"}>{f.status === "kept" ? "Kept" : "Q"}</em>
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
