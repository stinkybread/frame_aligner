import React, { useEffect, useState } from "react";
import { ChevronDown, FolderOpen, Play, SlidersHorizontal, Trash2 } from "lucide-react";
import { apiJson, browseNative, fmtTime, leftOver, parseTimeInput, plural, samePath } from "../api";
import { runMessage, syncStatus } from "../status";
import { Check, Field, Select } from "./fields";
import OutputOptions from "./OutputOptions";

const parentOf = (p) => {
  const i = Math.max((p || "").lastIndexOf("\\"), (p || "").lastIndexOf("/"));
  return i > 0 ? p.slice(0, i) : "";
};

function PathInput({ label, mode, value, onChange, onPick, placeholder }) {
  return (
    <div className="field grow">
      <label>{label}
        <span className="row" style={{ marginTop: 6, gap: 6 }}>
          <input className="input grow" value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
          <button type="button" className="btn icon" aria-label={`Browse for ${label}`} onClick={() => onPick(mode)}>
            <FolderOpen size={17} />
          </button>
        </span>
      </label>
    </div>
  );
}

function TimeInput({ label, value, placeholder, onCommit }) {
  const shown = value != null ? fmtTime(value) : "";
  const [draft, setDraft] = useState(shown);
  useEffect(() => setDraft(shown), [shown]);
  const commit = () => {
    if (draft.trim() === shown) return;
    const t = parseTimeInput(draft);
    if ((draft.trim() && t == null) || onCommit(t) === false) setDraft(shown);
  };
  return (
    <Field label={label}>
      <input className="input sm num" placeholder={placeholder} value={draft} onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={(e) => e.key === "Enter" && commit()} />
    </Field>
  );
}

export default function VideosView({
  config, setConfig, presets, activePreset, applyPreset, syncMap, summary, job,
  onPairsFound, onTrimChanged, onSync, onRunPipeline, onGo, onInspect, onOpenSettings, notify,
}) {
  const pairs = config.pairs;
  const [lr, setLr] = useState("");
  const [hr, setHr] = useState("");
  const [scanning, setScanning] = useState(false);
  const [adding, setAdding] = useState(false);
  const [one, setOne] = useState({ name: "", lr: "", hr: "" });
  const [openTrim, setOpenTrim] = useState("");

  useEffect(() => {
    setLr(parentOf(pairs[0]?.lr_path));
    setHr(parentOf(pairs[0]?.hr_path));
  }, [config.output_dir]);

  const enabled = pairs.filter((p) => p.enabled);
  const kept = Object.values(summary).reduce((n, s) => n + s.kept, 0);
  const quarantined = Object.values(summary).reduce((n, s) => n + s.quarantined, 0);
  const sameFolder = lr.trim() && samePath(lr, hr);

  const scan = async (lrDir, hrDir) => {
    setScanning(true);
    try {
      const { pairs: found, unmatched } = await apiJson("/api/scan-folders", {
        method: "POST",
        body: JSON.stringify({ lr_folder: lrDir.trim(), hr_folder: hrDir.trim() }),
      });
      if (!found.length) notify(`No matching file names in those two folders. An LR and HR video pair up when their names are the same. ${leftOver(unmatched)}`, { error: true });
      else onPairsFound(found, unmatched);
    } catch (e) {
      notify(e.message, { error: true });
    } finally {
      setScanning(false);
    }
  };

  const pickFolder = async (side) => {
    try {
      const picked = await browseNative("folder", `Choose the ${side.toUpperCase()} video folder`, side === "lr" ? lr : hr);
      if (!picked) return;
      let next = side === "lr" ? { lr: picked, hr } : { lr, hr: picked };
      const other = side === "lr" ? hr : lr;
      // Picking ...\LR fills in ...\HR when the other side is empty or belongs to another movie
      if (!other || samePath(other, picked) || !samePath(parentOf(other), parentOf(picked))) {
        const { sibling } = await apiJson("/api/detect-sibling", { method: "POST", body: JSON.stringify({ folder: picked, side }) });
        if (sibling) next = side === "lr" ? { ...next, hr: sibling } : { ...next, lr: sibling };
      }
      setLr(next.lr);
      setHr(next.hr);
      if (!pairs.length && next.lr && next.hr && !samePath(next.lr, next.hr)) scan(next.lr, next.hr);
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const pickFile = async (side) => {
    try {
      const p = await browseNative("file", `Choose the ${side.toUpperCase()} video`);
      if (p) setOne((o) => ({ ...o, [side]: p }));
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const addOne = () => {
    if (samePath(one.lr, one.hr)) return notify("LR and HR are the same file. Choose two different videos.", { error: true });
    const base = one.name.trim() || one.lr.split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
    // Frames are stored by name, so two entries must never share one
    let name = base;
    for (let k = 2; pairs.some((p) => p.name.toLowerCase() === name.toLowerCase()); k++) name = `${base}_${k}`;
    setConfig((prev) => ({
      ...prev,
      pairs: [...prev.pairs, {
        id: `pair_${Date.now()}_${name.replace(/\W+/g, "_")}`, name,
        lr_path: one.lr.trim(), hr_path: one.hr.trim(),
        lr_start: null, lr_end: null, hr_start: null, hr_end: null, offset_hint: null, enabled: true,
      }],
    }));
    setOne({ name: "", lr: "", hr: "" });
    setAdding(false);
    notify(`Added ${name}.`);
  };

  const update = (id, patch) => setConfig((prev) => ({ ...prev, pairs: prev.pairs.map((p) => (p.id === id ? { ...p, ...patch } : p)) }));

  const trim = (p, key, t) => {
    const next = { ...p, [key]: t };
    const bad = (a, b) => a != null && b != null && b <= a;
    if (bad(next.lr_start, next.lr_end) || bad(next.hr_start, next.hr_end)) {
      notify("The end has to be later than the start.", { error: true });
      return false;
    }
    update(p.id, { [key]: t });
    onTrimChanged(p.id);
    return true;
  };

  const remove = (p) => {
    const at = pairs.findIndex((x) => x.id === p.id);
    setConfig((prev) => ({ ...prev, pairs: prev.pairs.filter((x) => x.id !== p.id) }));
    notify(`Removed ${p.name} from the project.`, {
      undo: () => setConfig((prev) => ({ ...prev, pairs: [...prev.pairs.slice(0, at), p, ...prev.pairs.slice(at)] })),
    });
  };

  const heading = job.running
    ? ["Working on it", `${Math.round(job.progress * 100)}% done`]
    : !pairs.length
      ? ["Add your videos", "LR in one folder, HR in another"]
      : !enabled.length
        ? ["Nothing ticked", "Tick a video below to include it"]
        : [`${plural(enabled.length, "video")} ready`, "One click to a dataset"];

  return (
    <div className="page-in">
      <div className="split g-hero">
        <section className="glow pink hero">
          <div>
            <h1>{heading[0]}</h1>
            <p className="num">{heading[1]}</p>
            {enabled.length > 0 && !job.running && (
              <div className="hero-note">
                Syncs, aligns and exports without stopping.
                {kept + quarantined > 0 && " Frames are aligned again from scratch, including any you quarantined by hand. The current ones move to a dated folder in the project."}{" "}
                <button className="link" disabled={job.busy} onClick={() => onSync(null)}>Just sync</button>
              </div>
            )}
            {job.running && <div className="hero-note num">{runMessage(job)}</div>}
          </div>
          <div className="orb-wrap">
            <button
              className="orb"
              disabled={!job.running && !enabled.length}
              onClick={job.running ? () => onGo("run") : onRunPipeline}
              aria-label={job.running ? "Watch progress" : job.busy ? "Add to queue" : "Run full pipeline"}
            >
              <i /><i /><span><Play size={34} strokeWidth={1.6} fill="currentColor" style={{ marginLeft: 5 }} /></span>
            </button>
            <b aria-hidden="true">{job.running ? "Watch progress" : job.busy ? "Add to queue" : "Run full pipeline"}</b>
          </div>
        </section>

        <section className="glow green" style={{ display: "flex", flexDirection: "column", justifyContent: "space-between", gap: 18 }}>
          <div>
            <div style={{ fontSize: 16 }}>Frames kept</div>
            <div className="big num" style={{ marginTop: 10 }}>{kept.toLocaleString()}</div>
          </div>
          {kept + quarantined > 0 ? (
            <div className="row between wrap">
              <span className="num">{quarantined.toLocaleString()} quarantined</span>
              <button className="btn on-color sm" onClick={() => onGo("review")}>Review frames</button>
            </div>
          ) : (
            <span>Aligned frames count up here.</span>
          )}
        </section>
      </div>

      <div className="split g-videos">
        <section className="card">
          <div className="card-head" style={{ alignItems: "flex-end", flexWrap: "nowrap" }}>
            <PathInput label="LR folder" mode="lr" value={lr} onChange={setLr} onPick={pickFolder} placeholder="Folder with the LR videos" />
            <PathInput label="HR folder" mode="hr" value={hr} onChange={setHr} onPick={pickFolder} placeholder="Folder with the HR videos" />
            <button className={`btn ${pairs.length ? "" : "primary"}`} disabled={scanning || sameFolder || !lr.trim() || !hr.trim()} onClick={() => scan(lr, hr)}>
              {scanning ? "Looking" : "Find pairs"}
            </button>
          </div>
          {sameFolder && <div className="notice" style={{ marginBottom: 14 }}>LR and HR point to the same folder. Choose a different one for HR.</div>}

          {!pairs.length ? (
            <div className="empty">Choose both folders and videos with matching names pair up here.</div>
          ) : (
            <>
              <label className="row" style={{ padding: "2px 0 10px", cursor: "pointer" }}>
                <Check
                  checked={enabled.length === pairs.length}
                  some={enabled.length > 0}
                  onChange={(e) => setConfig((prev) => ({ ...prev, pairs: prev.pairs.map((p) => ({ ...p, enabled: e.target.checked })) }))}
                />
                <span className="dim">{enabled.length === pairs.length ? "All videos included" : `${enabled.length} of ${pairs.length} included`}</span>
              </label>
              <div className="list">
                {pairs.map((p) => {
                  const st = syncStatus(p, job, syncMap);
                  const info = syncMap[p.id];
                  const sum = summary[p.name];
                  const trimmed = [p.lr_start, p.lr_end, p.hr_start, p.hr_end].some((x) => x != null);
                  const isOpen = openTrim === p.id;
                  return (
                    <div key={p.id} style={{ borderTop: "1px solid var(--line)" }}>
                      <div className="item" style={{ border: 0 }}>
                        <Check aria-label={`Include ${p.name}`} checked={p.enabled} onChange={(e) => update(p.id, { enabled: e.target.checked })} />
                        <div className="grow" style={{ opacity: p.enabled ? 1 : 0.55 }}>
                          <div className="item-name ellipsis" title={`LR: ${p.lr_path}\nHR: ${p.hr_path}`}>{p.name}</div>
                          <div className="dim small num">
                            {info?.lr_info
                              ? `${info.lr_info.width}×${info.lr_info.height} to ${info.hr_info.width}×${info.hr_info.height}, ${fmtTime(info.lr_info.duration)}`
                              : `${p.lr_path.split(/[\\/]/).pop()} and ${p.hr_path.split(/[\\/]/).pop()}`}
                            {trimmed && ", trimmed"}
                          </div>
                          {st.error && <div className="small" style={{ color: "var(--red-ink)" }}>{st.error}</div>}
                        </div>
                        {sum && <span className="small num dim">{sum.kept.toLocaleString()} kept</span>}
                        <button className={`tag ${st.tone}`} style={{ border: 0, cursor: "pointer" }} onClick={() => onInspect(p.id)} title="Open in Sync">{st.text}</button>
                        <button className="btn bare sm" aria-expanded={isOpen} onClick={() => setOpenTrim(isOpen ? "" : p.id)}>Trim <ChevronDown size={14} style={{ transform: isOpen ? "rotate(180deg)" : "none" }} /></button>
                        <button className="btn bare sm icon" aria-label={`Remove ${p.name}`} disabled={job.running} onClick={() => remove(p)}><Trash2 size={15} /></button>
                      </div>
                      {isOpen && (
                        <div className="trim">
                          <div className="row">
                            <TimeInput label="LR from" placeholder="Start" value={p.lr_start} onCommit={(t) => trim(p, "lr_start", t)} />
                            <TimeInput label="LR to" placeholder="End" value={p.lr_end} onCommit={(t) => trim(p, "lr_end", t)} />
                          </div>
                          <div className="row">
                            <TimeInput label="HR from" placeholder="Start" value={p.hr_start} onCommit={(t) => trim(p, "hr_start", t)} />
                            <TimeInput label="HR to" placeholder="End" value={p.hr_end} onCommit={(t) => trim(p, "hr_end", t)} />
                          </div>
                          <span className="dim small">Use hh:mm:ss. Changing a trim means this video syncs again.</span>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </>
          )}

          <div style={{ marginTop: 14 }}>
            {!adding ? (
              <button className="link" onClick={() => setAdding(true)}>Add a single pair</button>
            ) : (
              <div className="stack" style={{ background: "var(--canvas)", padding: 18, borderRadius: 18 }}>
                <div className="row wrap" style={{ alignItems: "flex-end" }}>
                  <PathInput label="LR video" mode="lr" value={one.lr} onChange={(v) => setOne({ ...one, lr: v })} onPick={pickFile} />
                  <PathInput label="HR video" mode="hr" value={one.hr} onChange={(v) => setOne({ ...one, hr: v })} onPick={pickFile} />
                </div>
                <div className="row" style={{ alignItems: "flex-end" }}>
                  <Field label="Name (optional)" className="grow">
                    <input className="input" value={one.name} onChange={(e) => setOne({ ...one, name: e.target.value })} />
                  </Field>
                  <button className="btn" onClick={() => setAdding(false)}>Cancel</button>
                  <button className="btn primary" disabled={!one.lr.trim() || !one.hr.trim()} onClick={addOne}>Add pair</button>
                </div>
              </div>
            )}
          </div>
        </section>

        <section className="card tool stack">
          <Field label="Source type">
            <Select
              value={activePreset}
              onChange={(k) => k && applyPreset(k)}
              options={[...(activePreset ? [] : [["", "Customised"]]), ...Object.entries(presets).map(([k, p]) => [k, p.label])]}
            />
          </Field>
          <div>
            <h2 className="title" style={{ margin: "6px 0 12px" }}>In the dataset</h2>
            <OutputOptions config={config} setConfig={setConfig} />
          </div>
          <button className="btn" onClick={onOpenSettings}><SlidersHorizontal size={16} /> All settings</button>
        </section>
      </div>
    </div>
  );
}
