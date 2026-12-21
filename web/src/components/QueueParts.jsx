import React, { useEffect, useState } from "react";
import { plural } from "../api";
import { clock, fmtLeft, leftText, queueApi, secondsLeft, since } from "../queue";

/** Re-render every second, for countdowns. */
export function useTick(on = true) {
  const [, set] = useState(0);
  useEffect(() => {
    if (!on) return;
    const id = setInterval(() => set((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, [on]);
}

const act = (call, notify) => call().catch((e) => notify(e.message, { error: true }));

function outcomeLine(item) {
  const o = item.outcome || {};
  if (o.error) return o.error;
  const bits = [];
  if (o.kept != null) bits.push(`${plural(o.kept, "frame")} kept`);
  if (o.exported != null) bits.push(`${plural(o.exported, "pair")} exported`);
  if (o.failed?.length) bits.push(`${plural(o.failed.length, "video")} failed`);
  return bits.join(", ");
}

function stateTag(item, job) {
  switch (item.state) {
    case "running":
      return job.paused ? ["warn", "Paused"] : job.pause_requested ? ["warn", "Pausing"] : ["warn", `Running ${Math.round((job.progress || 0) * 100)}%`];
    case "waiting": return item.resume ? ["", "Carries on next"] : ["", "Waiting"];
    case "done": return ["ok", "Done"];
    case "failed": return ["err", "Failed"];
    case "stopped": return ["", "Stopped"];
    case "interrupted": return ["warn", "Cut short"];
    default: return ["", item.state];
  }
}

/** Every job from every project, in the order they run. */
export function QueueCard({ queue, job, notify }) {
  useTick(job.running);
  if (!queue) return null;
  const items = queue.items.filter((i) => i.state !== "interrupted");
  const waiting = items.filter((i) => i.state === "waiting");
  const finished = items.filter((i) => ["done", "failed", "stopped"].includes(i.state));
  const total = secondsLeft(queue.eta?.total, queue);
  const totalText = waiting.length && total != null ? `Everything ${queue.eta.unknown ? "done after" : "done around"} ${clock(Date.now() / 1000 + total)}` : "";

  return (
    <section className="card">
      <div className="card-head">
        <h2 className="title">Queue</h2>
        <span className="dim small num">{totalText}</span>
      </div>

      {queue.held && waiting.length > 0 && !job.running && (
        <div className="notice soft row between wrap" style={{ marginBottom: 12 }}>
          <span>The queue is on hold because a run was stopped. {plural(waiting.length, "job")} waiting.</span>
          <button className="btn sm" onClick={() => act(queueApi.start, notify)}>Start the queue</button>
        </div>
      )}

      <div className="list">
        {items.map((item) => {
          const [tone, text] = stateTag(item, job);
          const k = waiting.indexOf(item);
          const detail = item.state === "running"
            ? job.message
            : item.state === "waiting"
              ? item.minutes ? `${fmtLeft(item.minutes * 60)} of video` : ""
              : [item.finished_at && `${item.state === "done" ? "Finished" : "Ended"} at ${clock(item.finished_at)}`, item.active_sec && `took ${fmtLeft(item.active_sec)}`, outcomeLine(item)].filter(Boolean).join(", ");
          return (
            <div key={item.id} className="item">
              <div className="grow" style={{ minWidth: 0 }}>
                <div className="item-name ellipsis">{item.project_name}</div>
                <div className="small dim num ellipsis">{item.label}{item.videos ? `, ${plural(item.videos, "video")}` : ""}</div>
                {detail && <div className="small num" style={{ color: item.state === "failed" ? "var(--red-ink)" : "var(--ink-2)", overflowWrap: "anywhere" }}>{detail}</div>}
              </div>
              {item.state === "waiting" && (
                <div className="row" style={{ gap: 4 }}>
                  {k > 0 && <button className="btn bare sm" onClick={() => act(() => queueApi.move(item.id, k - 1), notify)}>Move up</button>}
                  <button className="btn bare sm" onClick={() => act(() => queueApi.remove(item.id), notify)}>Remove</button>
                </div>
              )}
              <span className={`tag ${tone}`}>{text}</span>
            </div>
          );
        })}
        {!items.length && <p className="dim">Nothing queued. Jobs you start in any project line up here and run one after another.</p>}
      </div>

      <div className="queue-switches">
        <label className="row" style={{ gap: 10 }}>
          <input type="checkbox" role="switch" className="switch" checked={queue.alerts} onChange={(e) => act(() => queueApi.alerts(e.target.checked), notify)} />
          <span>Alert when done</span>
        </label>
        <button className="link small" onClick={() => act(queueApi.testAlert, notify)}>Try it</button>
        <label className="row" style={{ gap: 10 }}>
          <input type="checkbox" role="switch" className="switch" checked={queue.shutdown.armed} onChange={(e) => act(() => queueApi.shutdown(e.target.checked), notify)} />
          <span>Shut down the PC when the queue is done</span>
        </label>
        {finished.length > 0 && <button className="link small" style={{ marginLeft: "auto" }} onClick={() => act(queueApi.clearFinished, notify)}>Clear finished</button>}
      </div>
    </section>
  );
}

/** Shown on every page: a shutdown about to happen, or work cut short when FrameAligner closed. */
export function QueueBanners({ queue, notify }) {
  const pending = queue?.shutdown?.at;
  useTick(Boolean(pending));
  if (!queue) return null;
  const cut = queue.items.filter((i) => i.state === "interrupted");
  const left = pending ? Math.max(0, Math.round(pending - queue.now - since(queue))) : 0;
  const mmss = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
  return (
    <>
      {pending && (
        <div className="page-in" style={{ marginBottom: 16 }}>
          <div className="notice row between wrap" role="alert">
            <span><strong>The PC shuts down in {mmss}.</strong> The queue is done.</span>
            <button className="btn stop" onClick={() => act(queueApi.cancelShutdown, notify)}>Cancel shutdown</button>
          </div>
        </div>
      )}
      {cut.length > 0 && (
        <div className="page-in" style={{ marginBottom: 16 }}>
          <div className="notice soft row between wrap">
            <span>
              FrameAligner closed while it was working on <strong>{cut.map((i) => `${i.project_name} (${i.label.toLowerCase()})`).join(", ")}</strong>.
              Carry on from the last saved frame?
            </span>
            <div className="row">
              <button className="btn sm" onClick={() => act(queueApi.dropInterrupted, notify)}>Take it off the queue</button>
              <button className="btn sm primary" onClick={() => act(queueApi.carryOn, notify)}>Carry on</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

/** "About 40 min left, done around 3:25 pm", or why there is no number yet. */
export function TimeLeft({ queue, job }) {
  useTick(job.running);
  if (!job.running) return null;
  if (job.paused) return <span>Paused. Press Resume to carry on.</span>;
  if (job.pause_requested) return <span>Pausing at the next step</span>;
  const left = secondsLeft(queue?.eta?.current, queue);
  return <span>{left == null ? "Working out time left" : leftText(left)}</span>;
}
