import React, { useEffect, useState } from "react";
import { Pause, Play, Square } from "lucide-react";
import { apiJson, plural, summaryImageUrl, thumbUrl } from "../api";
import { clock, fmtLeft, queueApi, secondsLeft, since } from "../queue";
import Logo from "./Logo";
import { TimeLeft, useTick } from "./QueueParts";

const IDLE = { running: false, job_type: null, stage: "", progress: 0, message: "Idle", label: "", output_dir: "", paused: false, pause_requested: false };

/** Slim mobile-friendly watch & control screen served to paired phones/tablets on the LAN. */
export default function RemoteView({ initialPaired = false }) {
  const [paired, setPaired] = useState(initialPaired);
  const [code, setCode] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const [job, setJob] = useState(IDLE);
  const [queue, setQueue] = useState(null);
  const [frames, setFrames] = useState([]);
  const [online, setOnline] = useState(true);
  const [toast, setToast] = useState("");

  useTick(Boolean(job.running || queue?.shutdown?.at));

  const notify = (m) => {
    setToast(m);
    setTimeout(() => setToast(""), 4000);
  };

  useEffect(() => {
    if (!paired) return;
    let ws;
    let alive = true;
    const connect = () => {
      ws = new WebSocket(`${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}/ws`);
      ws.onopen = () => {
        setOnline(true);
        apiJson("/api/queue").then((d) => setQueue({ ...d, received: Date.now() / 1000 })).catch(() => {});
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "snapshot") setJob({ ...IDLE, ...msg.state });
        else if (msg.type === "job_started") { setJob({ ...IDLE, ...msg.state }); setFrames([]); }
        else if (msg.type === "progress") setJob((p) => ({ ...p, running: true, stage: msg.stage, progress: msg.progress, message: msg.message }));
        else if (["pausing", "paused", "resumed"].includes(msg.type)) setJob((p) => ({ ...p, ...msg.state }));
        else if (msg.type === "queue") setQueue({ ...msg.queue, received: Date.now() / 1000 });
        else if (msg.type === "pair_item" && msg.record) setFrames((p) => [msg.record, ...p].slice(0, 24));
        else if (msg.type === "done" || msg.type === "error") setJob({ ...IDLE, ...msg.state });
      };
      ws.onclose = () => {
        if (!alive) return;
        setOnline(false);
        setTimeout(connect, 2500);
      };
    };
    connect();
    return () => { alive = false; ws?.close(); };
  }, [paired]);

  const submitCode = async (e) => {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      await apiJson("/api/remote/pair", {
        method: "POST",
        body: JSON.stringify({ code: code.trim(), device_name: navigator.userAgent.includes("iPhone") ? "iPhone" : navigator.userAgent.includes("Android") ? "Android" : "Phone" }),
      });
      setPaired(true);
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setBusy(false);
    }
  };

  const act = (fn, msg) => fn().then(() => msg && notify(msg)).catch((e) => notify(e.message));

  if (!paired) {
    return (
      <div className="remote-shell">
        <div className="card stack" style={{ maxWidth: 400, margin: "40px auto", width: "100%" }}>
          <div className="row" style={{ gap: 10 }}>
            <Logo />
            <div>
              <h1 className="title">FrameAligner</h1>
              <span className="dim small">Watch &amp; control from your phone</span>
            </div>
          </div>
          <p className="dim small">Enter the 6-digit code shown in <strong>Phone watch &amp; alerts</strong> on your PC.</p>
          <form className="stack" onSubmit={submitCode}>
            <input
              className="input num pair-input"
              inputMode="numeric"
              autoFocus
              maxLength={6}
              placeholder="000000"
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D+/g, "").slice(0, 6))}
            />
            {err && <div className="notice small">{err}</div>}
            <button className="btn primary" disabled={busy || code.length !== 6}>Connect</button>
          </form>
        </div>
      </div>
    );
  }

  const pendingShutdown = queue?.shutdown?.at;
  const shutLeft = pendingShutdown ? Math.max(0, Math.round(pendingShutdown - queue.now - since(queue))) : 0;
  const shutMmss = `${Math.floor(shutLeft / 60)}:${String(shutLeft % 60).padStart(2, "0")}`;
  const pct = Math.round((job.progress || 0) * 100);
  const items = (queue?.items || []).filter((i) => i.state !== "interrupted");
  const lastDone = items.find((i) => i.state === "done" && i.summary?.image_file);

  return (
    <div className="remote-shell">
      <header className="row between" style={{ marginBottom: 14 }}>
        <div className="row" style={{ gap: 10 }}>
          <Logo />
          <strong style={{ fontSize: 18 }}>FrameAligner</strong>
        </div>
        <span className={`tag ${online ? "ok" : "err"}`}>{online ? "Live" : "Reconnecting"}</span>
      </header>

      <div className="stack">
        {pendingShutdown && (
          <div className="notice stack" role="alert">
            <div><strong>PC shuts down in {shutMmss}.</strong> The queue is done.</div>
            <button className="btn stop" onClick={() => act(queueApi.cancelShutdown, "Shutdown cancelled.")}>Cancel shutdown</button>
          </div>
        )}

        <section className={`glow ${job.running ? "orange" : "idle"} stack`}>
          <div className="row between">
            <div>
              <div className="small">{job.running ? (job.label || "Running") : "Idle"}</div>
              <div className="big num">{job.running ? `${pct}%` : "Ready"}</div>
            </div>
            {job.running && (
              <div className="row wrap">
                {job.pause_requested ? (
                  <button className="btn on-color sm" onClick={() => act(queueApi.resume, "Resumed")}><Play size={13} fill="currentColor" /> Resume</button>
                ) : (
                  <button className="btn on-color sm" onClick={() => act(queueApi.pause, "Pausing…")}><Pause size={13} fill="currentColor" /> Pause</button>
                )}
                <button className="btn stop sm" onClick={() => act(() => apiJson("/api/jobs/cancel", { method: "POST" }), "Stopping…")}><Square size={12} fill="currentColor" /> Stop</button>
              </div>
            )}
          </div>
          <div className="small num">{job.message}</div>
          {job.running && <div className="small num"><TimeLeft queue={queue} job={job} /></div>}
        </section>

        <section className="card">
          <div className="card-head">
            <h2 className="title">Queue</h2>
            {queue?.eta?.total != null && (
              <span className="small dim num">Done around {clock(Date.now() / 1000 + secondsLeft(queue.eta.total, queue))}</span>
            )}
          </div>
          <div className="list">
            {items.map((it) => (
              <div key={it.id} className="item">
                <div className="grow" style={{ minWidth: 0 }}>
                  <div className="item-name ellipsis">{it.project_name}</div>
                  <div className="small dim num">{it.label}{it.videos ? `, ${plural(it.videos, "video")}` : ""}{it.active_sec ? ` · ${fmtLeft(it.active_sec)}` : ""}</div>
                </div>
                <span className={`tag ${it.state === "done" ? "ok" : it.state === "failed" ? "err" : it.state === "running" ? "warn" : ""}`}>{it.state}</span>
              </div>
            ))}
            {!items.length && <p className="dim small">Nothing queued right now.</p>}
          </div>
        </section>

        {frames.length > 0 && job.output_dir && (
          <section className="card">
            <h2 className="title" style={{ marginBottom: 10 }}>Live frames</h2>
            <div className="mosaic">
              {frames.map((f) => (
                <div key={`${f.pair_name}/${f.filename}`} className="thumb mosaic-tile" style={{ cursor: "default" }}>
                  <img src={thumbUrl(job.output_dir, f.pair_name, f.filename)} alt="" loading="lazy" />
                </div>
              ))}
            </div>
          </section>
        )}

        {lastDone && (
          <section className="card">
            <h2 className="title" style={{ marginBottom: 10 }}>Latest summary</h2>
            <img className="summary-img" src={summaryImageUrl(lastDone.project_dir, lastDone.summary.image_file, lastDone.finished_at)} alt="Run summary" />
          </section>
        )}

        <p className="dim small" style={{ textAlign: "center" }}>Watch &amp; control only. Files, settings and projects stay on the PC.</p>
      </div>

      {toast && <div className="toast" role="status">{toast}</div>}
    </div>
  );
}
