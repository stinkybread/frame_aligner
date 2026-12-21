import React, { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, SlidersHorizontal, Smartphone } from "lucide-react";
import { apiJson, leftOver, plural, samePath } from "./api";
import { matchPreset } from "./settings";
import { useMusic } from "./useMusic";
import { chime } from "./music";
import { queueApi } from "./queue";
import { QueueBanners } from "./components/QueueParts";
import DeleteProject from "./components/DeleteProject";
import RemoteModal from "./components/RemoteModal";
import RemoteView from "./components/RemoteView";
import ThemePicker from "./components/ThemePicker";
import About from "./components/About";
import Logo from "./components/Logo";
import HomeView from "./components/HomeView";
import VideosView from "./components/VideosView";
import SyncView from "./components/SyncView";
import RunView from "./components/RunView";
import ReviewView from "./components/ReviewView";
import ExportView from "./components/ExportView";
import SettingsDrawer from "./components/SettingsDrawer";

const STEPS = [["videos", "Videos"], ["sync", "Sync"], ["export", "Export"], ["review", "Review"], ["run", "Queue"]];
const IDLE = { running: false, busy: false, job_type: null, stage: "", progress: 0, message: "", pairs: {}, result: null, error: null, output_dir: "" };
const SESSION = "framealigner.session";

const readSession = () => {
  try {
    return JSON.parse(sessionStorage.getItem(SESSION)) || null;
  } catch {
    return null;
  }
};

const mergePair = (prev, id, patch) => ({ ...prev, pairs: { ...prev.pairs, [id]: { ...prev.pairs?.[id], ...patch } } });
const pick = (msg, keys) => Object.fromEntries(keys.filter((k) => msg[k]).map((k) => [k, msg[k]]));

export default function App() {
  const [view, setView] = useState("home");
  const [booting, setBooting] = useState(() => Boolean(readSession()?.dir));
  const [presets, setPresets] = useState({});
  const [health, setHealth] = useState(null);

  const [config, setConfig] = useState(null); // null until a project is open
  const [saveState, setSaveState] = useState("saved"); // saved | saving | failed
  const [saves, setSaves] = useState(0); // goes up with each save, so previews know to refresh
  const [online, setOnline] = useState(true);
  const [syncMap, setSyncMap] = useState({});
  const [repeats, setRepeats] = useState({ groups: [], bands_by_pair: {} });
  const [summary, setSummary] = useState({});
  const [selectedId, setSelectedId] = useState("");
  const [target, setTarget] = useState({ pairName: "", filename: "" });

  const [rawJob, setRawJob] = useState(IDLE);
  const [frames, setFrames] = useState([]);
  const [aiLive, setAiLive] = useState({ items: [], stats: null });
  const [logs, setLogs] = useState([]);
  const [lastExport, setLastExport] = useState(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [remoteOpen, setRemoteOpen] = useState(false);
  const [remoteMode, setRemoteMode] = useState(null); // null | { is_remote, paired }
  const [toast, setToast] = useState(null);
  const [deleting, setDeleting] = useState(null); // the project being asked about
  const [listVersion, setListVersion] = useState(0);
  const [queue, setQueue] = useState(null);
  const [titleNote, setTitleNote] = useState(""); // "Done" or "Failed" in the tab until you look

  const page = useRef(null);
  const skipSave = useRef(true);
  const unsaved = useRef(null); // the latest settings, until they reach the server
  const openDir = useRef("");
  const jobDir = useRef("");
  openDir.current = config?.output_dir || "";

  // Only a job that belongs to the open project drives its screens; any job blocks starting another
  const mine = config && samePath(rawJob.output_dir, config.output_dir);
  const job = mine ? { ...rawJob, busy: rawJob.running } : { ...IDLE, busy: rawJob.running };
  const version = mine ? rawJob.finished_at || rawJob.started_at || 0 : 0;

  const music = useMusic(rawJob);

  const notify = (text, { error = false, undo = null } = {}) => setToast({ text, error, undo, key: Date.now() });
  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(null), toast.error || toast.undo ? 8000 : 4000);
    return () => clearTimeout(id);
  }, [toast]);

  const go = (next) => {
    setView(next);
    if (page.current) page.current.scrollTop = 0;
  };

  const save = async (cfg, keepalive = false) => {
    unsaved.current = null;
    const here = () => samePath(openDir.current, cfg.output_dir);
    try {
      const d = await apiJson("/api/project/save", { method: "POST", body: JSON.stringify(cfg), keepalive });
      if (!here()) return;
      // Changing a trim, crop or resize retires a sync. One that finished after this answer was made stays.
      setSyncMap((prev) => ({ ...d.sync, ...Object.fromEntries(Object.entries(prev).filter(([, s]) => s.updated > d.at)) }));
      setSaves((n) => n + 1);
      if (!unsaved.current) setSaveState("saved");
    } catch (e) {
      if (here()) setSaveState("failed");
      notify(`Could not save ${cfg.project_name}: ${e.message}`, { error: true });
    }
  };

  const openProject = (data, next = "videos") => {
    if (unsaved.current) save(unsaved.current); // last edits to the project being left
    skipSave.current = true;
    setConfig(data.config);
    setSyncMap(data.sync || {});
    setRepeats(data.repeats || { groups: [], bands_by_pair: {} });
    setSummary(data.records_summary || {});
    setSelectedId(data.config.pairs[0]?.id || "");
    setTarget({ pairName: "", filename: "" });
    setFrames([]);
    setAiLive({ items: [], stats: null });
    setLastExport(null);
    setSaveState("saved");
    go(next);
    if (data.notice) notify(data.notice, { error: true });
  };

  // First load. Detect if this is a phone/tablet on LAN first; otherwise restore PC session.
  useEffect(() => {
    apiJson("/api/remote/status")
      .then((st) => {
        setRemoteMode(st);
        if (st.is_remote) {
          setBooting(false);
          return;
        }
        apiJson("/api/health").then(setHealth).catch(() => {});
        apiJson("/api/presets").then(setPresets).catch(() => {});
        const last = readSession();
        if (!last?.dir) return;
        (async () => {
          try {
            const { projects } = await apiJson("/api/projects");
            if (projects.some((p) => samePath(p.path, last.dir))) {
              openProject(await apiJson("/api/project/load", { method: "POST", body: JSON.stringify({ path: last.dir }) }), last.view);
            }
          } catch {}
          setBooting(false);
        })();
      })
      .catch(() => {
        setRemoteMode({ is_remote: false, paired: true });
        apiJson("/api/health").then(setHealth).catch(() => {});
        apiJson("/api/presets").then(setPresets).catch(() => {});
        setBooting(false);
      });
  }, []);

  useEffect(() => {
    if (booting) return;
    try {
      if (config && view !== "home") sessionStorage.setItem(SESSION, JSON.stringify({ dir: config.output_dir, view }));
      else sessionStorage.removeItem(SESSION);
    } catch {}
  }, [config?.output_dir, view, booting]);

  // Save settings as they change
  useEffect(() => {
    if (!config) return;
    if (skipSave.current) {
      skipSave.current = false;
      return;
    }
    setSaveState("saving");
    unsaved.current = config;
    const id = setTimeout(() => unsaved.current === config && save(config), 500);
    return () => clearTimeout(id);
  }, [config]);
  useEffect(() => {
    const flush = () => unsaved.current && save(unsaved.current, true);
    window.addEventListener("pagehide", flush);
    return () => window.removeEventListener("pagehide", flush);
  }, []);

  const onDone = (msg) => {
    const { result, cancelled, job_type: type } = msg;
    const failed = result?.failed || [];
    const names = failed.map((f) => f.name).join(", ");
    (result?.pairs || []).forEach((p) => {
      setSummary((prev) => ({
        ...prev,
        [p.pair_name]: p.records,
      }));
    });
    if (type === "export" && result) setLastExport(result);
    else if (result?.export) setLastExport(result.export);

    if (type === "recheck" && !cancelled && !failed.length) {
      const sum = (k) => result.pairs.reduce((n, p) => n + p[k], 0);
      return notify(`Checked ${plural(sum("checked"), "frame")}. ${sum("flagged") ? `${plural(sum("flagged"), "frame")} ${sum("flagged") === 1 ? "differs or doesn't line up and is" : "differ or don't line up and are"} now quarantined.` : "All of them match."}`);
    }
    if (cancelled) return notify(type === "export" ? "Stopped. The unfinished export was removed." : "Stopped.");
    if (failed.length) return notify(`${plural(failed.length, "video")} failed and ${failed.length === 1 ? "was" : "were"} skipped: ${names}`, { error: true });
    if (type === "sync") return notify(`Synced ${plural(result.synced.length, "video")}.`);
    if (type === "repeats") return notify(result?.repeats?.message || "Finished scanning for repeated openings and endings.");
    if (type === "ai_check") return notify(`AI check finished: ${result?.checked || 0} pairs checked, ${result?.flagged || 0} flagged.`);
    notify(type === "align" ? "Alignment finished." : "Dataset exported.");
  };

  // Live updates from the server
  useEffect(() => {
    let ws;
    let alive = true;
    const handle = (msg) => {
      const here = () => openDir.current && samePath(jobDir.current, openDir.current);
      const log = (m) => setLogs((prev) => [...prev.slice(-250), m]);
      switch (msg.type) {
        case "snapshot":
          jobDir.current = msg.state?.output_dir || "";
          setRawJob({ ...IDLE, ...msg.state });
          setLogs(msg.logs || []);
          break;
        case "job_started":
          jobDir.current = msg.state.output_dir;
          setRawJob({ ...IDLE, ...msg.state });
          if (msg.job_type === "ai_check") setAiLive({ items: [], stats: null });
          break;
        case "progress":
          setRawJob((prev) => {
            const next = { ...prev, running: true, stage: msg.stage, progress: msg.progress, message: msg.message };
            return msg.pair_id ? mergePair(next, msg.pair_id, pick(msg, ["counts", "sampling"])) : next;
          });
          break;
        case "pair_state":
          setRawJob((prev) => mergePair(prev, msg.pair_id, pick(msg, ["state", "error", "counts"])));
          if (msg.pair_name && ["syncing", "aligning"].includes(msg.state)) setRawJob((prev) => ({ ...prev, pair_name: msg.pair_name }));
          break;
        case "pausing":
        case "paused":
        case "resumed":
          setRawJob((prev) => ({ ...prev, ...pick(msg.state, ["paused_at", "paused_total"]), paused: Boolean(msg.state.paused), pause_requested: Boolean(msg.state.pause_requested) }));
          break;
        case "queue":
          setQueue({ ...msg.queue, received: Date.now() / 1000 });
          break;
        case "alert":
          chime();
          setTitleNote(msg.tone === "error" ? "Failed" : "Done");
          setToast({ text: `${msg.title}. ${msg.body}`, error: msg.tone === "error", key: Date.now() });
          break;
        case "pair_item":
          setRawJob((prev) => mergePair(prev, msg.pair_id, pick(msg, ["counts"])));
          if (here() && msg.record) setFrames((prev) => [msg.record, ...prev].slice(0, 48));
          break;
        case "ai_item":
          if (here() && msg.item) {
            setAiLive((prev) => ({
              items: [msg.item, ...prev.items].slice(0, 24),
              stats: msg.stats || prev.stats,
            }));
          }
          break;
        case "ai_check_ready":
          if (here() && msg.report) {
            setAiLive((prev) => ({
              items: prev.items.length ? prev.items : (msg.report.items || []).slice(0, 12),
              stats: { checked: msg.report.checked, ok: msg.report.ok, flagged: msg.report.flagged, errors: msg.report.errors || 0, total: msg.report.checked },
            }));
          }
          break;
        case "sync_ready":
          if (here()) setSyncMap((prev) => ({ ...prev, [msg.pair_id]: msg.data }));
          break;
        case "repeats_ready":
          if (here() && msg.repeats) setRepeats(msg.repeats);
          break;
        case "log":
          log(msg);
          break;
        case "done":
          setRawJob({ ...IDLE, ...msg.state });
          if (here()) onDone(msg);
          break;
        case "error":
          setRawJob({ ...IDLE, ...msg.state });
          log(msg);
          if (here()) notify(msg.error || "The job failed.", { error: true });
          break;
        default:
      }
    };
    const connect = () => {
      ws = new WebSocket(`${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}/ws`);
      ws.onopen = () => {
        setOnline(true);
        apiJson("/api/queue").then((d) => setQueue({ ...d, received: Date.now() / 1000 })).catch(() => {});
      };
      ws.onmessage = (ev) => handle(JSON.parse(ev.data));
      ws.onclose = () => {
        if (!alive) return;
        setOnline(false);
        setTimeout(connect, 2000);
      };
    };
    connect();
    return () => {
      alive = false;
      ws.close();
    };
  }, []);

  const start = async (url, body, then) => {
    try {
      const r = await apiJson(url, { method: "POST", body: JSON.stringify({ config, ...body }) });
      if (r.queued && !r.started) notify(r.position === 1 ? "Added to the queue. It runs next." : `Added to the queue, number ${r.position} in line.`);
      if (then) go(then);
    } catch (e) {
      notify(e.message, { error: true });
    }
  };
  const sync = (ids) => {
    if (ids?.length === 1) setSelectedId(ids[0]);
    start("/api/jobs/sync", { pair_ids: ids }, "sync");
  };
  const run = (url) => {
    setFrames([]);
    start(url, { pair_ids: null }, "run");
  };
  const cancel = () => apiJson("/api/jobs/cancel", { method: "POST" })
    .then(() => notify(queue?.items.some((i) => i.state === "waiting") ? "Stopping after the current step. The rest of the queue waits until you start it." : "Stopping after the current step."))
    .catch((e) => notify(e.message, { error: true }));
  const pause = () => queueApi.pause().catch((e) => notify(e.message, { error: true }));
  const resume = () => queueApi.resume().catch((e) => notify(e.message, { error: true }));

  // The tab says how far along it is, so you can tell from another window
  useEffect(() => {
    const what = rawJob.pair_name || rawJob.label;
    document.title = rawJob.running
      ? `${rawJob.paused ? "Paused" : `${Math.round((rawJob.progress || 0) * 100)}%`}${what ? ` · ${what}` : ""} · FrameAligner`
      : titleNote ? `${titleNote} · FrameAligner` : "FrameAligner";
  }, [rawJob.running, rawJob.paused, Math.round((rawJob.progress || 0) * 100), rawJob.pair_name, rawJob.label, titleNote]);
  useEffect(() => {
    if (!titleNote) return;
    const seen = () => document.visibilityState === "visible" && document.hasFocus() && setTitleNote("");
    const id = setTimeout(seen, 4000); // long enough to notice if you were already looking
    window.addEventListener("focus", seen);
    return () => {
      clearTimeout(id);
      window.removeEventListener("focus", seen);
    };
  }, [titleNote]);

  const pairsFound = (found, unmatched) => {
    // Keep trims and ticks for videos that were already here
    const key = (p) => `${p.lr_path}|${p.hr_path}`.toLowerCase();
    const before = new Map(config.pairs.map((p) => [key(p), p]));
    const next = found.map((p) => before.get(key(p)) || p);
    const kept = new Set(next.filter((p) => before.has(key(p))).map((p) => p.id));
    const old = config.pairs;
    const dropped = config.pairs.length - kept.size;
    setConfig((prev) => ({ ...prev, pairs: next }));
    setSelectedId(next[0].id);
    const alone = leftOver(unmatched);
    notify(
      [`Found ${plural(next.length, "pair")}.`, dropped > 0 && `Removed ${dropped} that ${dropped === 1 ? "isn't" : "aren't"} in these folders.`, alone].filter(Boolean).join(" "),
      { error: Boolean(alone), undo: dropped > 0 ? () => setConfig((prev) => ({ ...prev, pairs: old })) : null },
    );
  };

  const applyPreset = (key) => {
    const { project_name, output_dir, export_dir, pairs } = config;
    const old = config;
    setConfig({ ...presets[key].config, project_name, output_dir, export_dir, pairs });
    notify(`Settings changed to ${presets[key].label}.`, {
      undo: () => setConfig((prev) => ({ ...old, pairs: prev.pairs })),
    });
  };

  const onCounts = (pairName, records) => {
    const n = (s) => records.filter((r) => r.status === s).length;
    setSummary((prev) => ({ ...prev, [pairName]: { total: records.length, kept: n("kept"), quarantined: n("quarantined"), failed: n("align_failed") } }));
  };

  const deleted = (project) => {
    setDeleting(null);
    setListVersion((n) => n + 1);
    if (samePath(project.path, openDir.current)) {
      unsaved.current = null; // nothing may write to it any more
      skipSave.current = true;
      setConfig(null);
      go("home");
    }
  };

  const activePreset = useMemo(() => (config ? matchPreset(config, presets) : ""), [config, presets]);
  const home = view === "home" || !config;
  const shared = { config, setConfig, job, summary, notify, onGo: go, version };

  if (remoteMode?.is_remote) {
    return <RemoteView initialPaired={Boolean(remoteMode.paired)} />;
  }

  return (
    <div className="app">
      <header className="topbar">
        <button className="brand" onClick={() => go("home")} title="All projects">
          <Logo /> FrameAligner
        </button>
        {!home && (
          <>
            <button className="project-btn" onClick={() => go("home")} title={`${config.output_dir}\nSwitch project`}>
              <span className="ellipsis">{config.project_name}</span>
              <ChevronDown size={16} style={{ flexShrink: 0 }} />
            </button>
            <nav className="steps" aria-label="Steps">
              {STEPS.map(([key, label]) => (
                <button key={key} className="step" aria-current={view === key ? "page" : undefined} onClick={() => go(key)}>
                  {label}
                  {key === "run" && job.running && <span className="live num">{Math.round(job.progress * 100)}%</span>}
                </button>
              ))}
            </nav>
            <span className="dim small" role="status" style={{ minWidth: 52, textAlign: "right", color: !online || saveState === "failed" ? "var(--red-ink)" : undefined }}>
              {!online ? "Reconnecting" : saveState === "saving" ? "Saving" : saveState === "failed" ? "Not saved" : "Saved"}
            </span>
            <button className="btn" onClick={() => setSettingsOpen(true)}><SlidersHorizontal size={16} /> Settings</button>
          </>
        )}
        <div className={`tools ${home ? "end" : ""}`}>
          <label className="btn music" title={music.trackName ? `Now playing: ${music.trackName} (toggle off & on for another track)` : "Plays soothing lounge music while something runs"}>
            Music <input type="checkbox" role="switch" className="switch" checked={music.on} onChange={music.toggle} />
          </label>
          <button className="btn" onClick={() => setRemoteOpen(true)} title="Watch from your phone, Discord and Telegram"><Smartphone size={16} /> Phone &amp; alerts</button>
          <ThemePicker />
          <About />
        </div>
      </header>

      <main className="page" ref={page}>
        <QueueBanners queue={queue} notify={notify} />
        {!online && (
          <div className="page-in" style={{ marginBottom: 16 }}>
            <div className="notice">FrameAligner isn't answering. Check that its window is still open; this page reconnects by itself.</div>
          </div>
        )}
        {!home && rawJob.running && !mine && (
          <div className="page-in" style={{ marginBottom: 16 }}>
            <div className="notice soft">{rawJob.label || "Another project"} is running. A run or export you start here joins the queue; syncing waits until it finishes.</div>
          </div>
        )}
        {booting ? null : home ? (
          <HomeView key={listVersion} onDelete={setDeleting} currentDir={config?.output_dir} presets={presets} jobDir={rawJob.running ? rawJob.output_dir : ""} onOpened={(d) => openProject(d)} onContinue={() => go("videos")} notify={notify} />
        ) : view === "videos" ? (
          <VideosView
            {...shared}
            presets={presets}
            activePreset={activePreset}
            applyPreset={applyPreset}
            syncMap={syncMap}
            onPairsFound={pairsFound}
            onTrimChanged={(id) => setSyncMap(({ [id]: _, ...rest }) => rest)}
            onSync={sync}
            onRunPipeline={() => run("/api/jobs/pipeline")}
            onInspect={(id) => { setSelectedId(id); go("sync"); }}
            onOpenSettings={() => setSettingsOpen(true)}
          />
        ) : view === "sync" ? (
          <SyncView
            {...shared}
            onCancel={cancel}
            syncMap={syncMap}
            repeats={repeats}
            onRepeatsChanged={setRepeats}
            onDetectRepeats={() => start("/api/jobs/detect-repeats", { pair_ids: null })}
            saves={saves}
            selectedId={selectedId}
            setSelectedId={setSelectedId}
            onSync={sync}
          />
        ) : view === "run" ? (
          <RunView
            {...shared}
            frames={frames}
            aiLive={aiLive}
            logs={logs}
            onRunPipeline={() => run("/api/jobs/pipeline")}
            onAlignOnly={() => run("/api/jobs/run")}
            onCancel={cancel}
            onPause={pause}
            onResume={resume}
            queue={queue}
            anyJob={rawJob}
            onOpenFrame={(pairName, filename) => { setTarget({ pairName, filename }); go("review"); }}
          />
        ) : view === "review" ? (
          <ReviewView
            {...shared}
            target={target}
            setTarget={setTarget}
            onCounts={onCounts}
            onRecheck={() => start("/api/jobs/recheck", { pair_ids: null })}
            onStartAiCheck={() => start("/api/jobs/ai-check", { pair_ids: null }, "run")}
            onCancel={cancel}
          />
        ) : (
          <ExportView {...shared} onCancel={cancel} lastExport={lastExport} onExport={(dir) => start("/api/jobs/export", { export_dir: dir })} />
        )}
      </main>

      {settingsOpen && config && (
        <SettingsDrawer
          config={config}
          setConfig={setConfig}
          presets={presets}
          activePreset={activePreset}
          onPresetsChanged={setPresets}
          onApplyPreset={applyPreset}
          presetLabel={presets[activePreset]?.label}
          raft={health ? health.raft : true}
          device={health ? (health.cuda ? "graphics card" : "processor") : ""}
          notify={notify}
          onClose={() => setSettingsOpen(false)}
        />
      )}

      {deleting && <DeleteProject project={deleting} onClose={() => setDeleting(null)} onDeleted={deleted} notify={notify} />}

      {remoteOpen && <RemoteModal onClose={() => setRemoteOpen(false)} notify={notify} />}

      {toast && (
        <div key={toast.key} className={`toast ${toast.error ? "error" : ""}`} role={toast.error ? "alert" : "status"}>
          <span>{toast.text}</span>
          {toast.undo && <button className="link" onClick={() => { toast.undo(); setToast(null); }}>Undo</button>}
        </div>
      )}
    </div>
  );
}
