import React, { useEffect, useMemo, useRef, useState } from "react";
import { ArchiveRestore, ChevronDown, ChevronLeft, ChevronRight, Image, ShieldAlert, Sparkles, Square } from "lucide-react";
import { alignedPreviewUrl, apiJson, fmtTimeMs } from "../api";
import { Field, Segmented, Select } from "./fields";
import AiCheckView from "./AiCheckView";
import WipeCompare from "./WipeCompare";

const METHODS = [["coupled_regrade", "Tone curve + 3×3"], ["lab_meanstd", "Lab mean-std"], ["lab_pdf", "Lab PDF"], ["histogram", "RGB histogram"], ["reinhard", "Reinhard"]];
const STRIP = 11;
const REASONS = { different_content: "LR and HR show different things", misplaced: "Part of the picture doesn't line up" };

/** Frames whose LR-to-HR offset differs from the frames around them: a repeated drawing, or a real edit. */
function oddTiming(records) {
  const list = records.filter((r) => r.offset != null && r.status !== "align_failed").sort((a, b) => a.t_lr - b.t_lr);
  const odd = list.filter((r, i) => {
    const near = [...list.slice(Math.max(0, i - 4), i), ...list.slice(i + 1, i + 5)].map((x) => x.offset).sort((a, b) => a - b);
    return near.length >= 4 && Math.abs(r.offset - near[Math.floor(near.length / 2)]) > 0.3;
  });
  return new Set(odd.map((r) => r.filename));
}

export default function ReviewView({ config, setConfig, target, setTarget, version, summary, job, onCounts, onRecheck, onStartAiCheck, onCancel, onGo, notify }) {
  const names = config.pairs.map((p) => p.name);
  // Open on a video that actually has frames
  const pairName = names.includes(target.pairName) ? target.pairName
    : names.find((n) => (summary[n]?.kept || 0) + (summary[n]?.quarantined || 0) > 0) || names[0] || "";
  const [records, setRecords] = useState(null);
  const [aiReport, setAiReport] = useState(null);
  const [aiPanel, setAiPanel] = useState(false);
  const [filter, setFilter] = useState("all");
  const [sort, setSort] = useState("time");
  const [file, setFile] = useState(target.filename || "");
  const [left, setLeft] = useState("lr");
  const [method, setMethod] = useState(config.color.method);
  const [variant, setVariant] = useState("LR_HRColor");
  const [test, setTest] = useState(null);
  const [testing, setTesting] = useState(false);
  const moving = useRef(new Set()); // frames whose move hasn't been confirmed yet

  const shownVideo = useRef(pairName);
  shownVideo.current = pairName;

  const load = () => {
    if (!pairName) return setRecords([]);
    apiJson(`/api/pairs/${encodeURIComponent(pairName)}/records?${new URLSearchParams({ output_dir: config.output_dir })}`)
      .then((d) => shownVideo.current === pairName && setRecords(d.records || []))
      .catch((e) => { setRecords([]); notify(e.message, { error: true }); });
  };
  useEffect(() => { setRecords(null); load(); }, [pairName, config.output_dir, version]);
  useEffect(() => { if (target.filename) setFile(target.filename); }, [target.pairName, target.filename]);
  useEffect(() => {
    if (!config?.output_dir) return;
    apiJson(`/api/projects/ai-check?${new URLSearchParams({ output_dir: config.output_dir })}`)
      .then((d) => setAiReport(d.report || null))
      .catch(() => {});
  }, [config?.output_dir, version, job.finished_at, aiPanel]);

  const aiByFile = useMemo(() => {
    const map = new Map();
    for (const it of (aiReport?.items || [])) {
      if (it.pair_name === pairName) map.set(it.filename, it);
    }
    return map;
  }, [aiReport, pairName]);

  const odd = useMemo(() => oddTiming(records || []), [records]);
  const shown = useMemo(() => {
    let list = (records || []).filter((r) => r.status !== "align_failed");
    if (filter === "ghost") list = list.filter((r) => (r.qc?.ghost_score || 0) >= 0.12);
    else if (filter === "different") list = list.filter((r) => r.qc?.different_content || r.qc?.misplaced);
    else if (filter === "ai") list = list.filter((r) => aiByFile.get(r.filename)?.flagged);
    else if (filter === "ai_checked") list = list.filter((r) => aiByFile.has(r.filename));
    else if (filter === "odd") list = list.filter((r) => odd.has(r.filename));
    else if (filter !== "all") list = list.filter((r) => r.status === filter);
    if (sort === "match") list = [...list].sort((a, b) => (a.align?.ncc_after || 0) - (b.align?.ncc_after || 0));
    if (sort === "ghost") list = [...list].sort((a, b) => (b.qc?.ghost_score || 0) - (a.qc?.ghost_score || 0));
    return list;
  }, [records, odd, aiByFile, filter, sort]);

  const at = Math.max(0, shown.findIndex((r) => r.filename === file));
  const rec = shown[at];
  const go = (i) => { if (shown[i]) { setFile(shown[i].filename); setTest(null); } };

  const all = (records || []).filter((r) => r.status !== "align_failed");
  const count = (s) => all.filter((r) => r.status === s).length;
  const different = all.filter((r) => r.qc?.different_content || r.qc?.misplaced).length;
  const aiFlaggedHere = all.filter((r) => aiByFile.get(r.filename)?.flagged).length;
  const aiCheckedHere = all.filter((r) => aiByFile.has(r.filename)).length;
  const aiFlaggedTotal = aiReport?.flagged || 0;
  const unchecked = all.some((r) => r.status === "kept" && (!r.qc?.content_score || r.qc?.misplaced_pct == null));
  const checking = job.running && job.job_type === "recheck";

  // Several moves can be under way at once, so each one changes the newest list, not the one it started from
  const latest = useRef([]);
  latest.current = records || [];
  const apply = (change) => {
    latest.current = latest.current.map(change);
    setRecords(latest.current);
    onCounts(pairName, latest.current);
  };

  const toggle = async () => {
    if (!rec || moving.current.has(rec.filename)) return;
    moving.current.add(rec.filename);
    const video = pairName;
    const out = rec.status === "kept";
    // When the frame leaves the current filter, carry on from its neighbour instead of jumping to the start
    const neighbour = shown[at + 1] || shown[at - 1];
    try {
      await apiJson(`/api/pairs/${encodeURIComponent(pairName)}/quarantine`, {
        method: "POST",
        body: JSON.stringify({ output_dir: config.output_dir, filename: rec.filename, quarantine: out }),
      });
      if (shownVideo.current !== video) return;
      apply((r) => (r.filename === rec.filename ? { ...r, status: out ? "quarantined" : "kept" } : r));
      if (out && aiByFile.get(rec.filename)?.flagged && aiByFile.get(rec.filename)?.resolution !== "quarantined") {
        apiJson("/api/projects/ai-check/resolve", {
          method: "POST",
          body: JSON.stringify({ output_dir: config.output_dir, pair_name: pairName, filename: rec.filename, action: "quarantine" }),
        }).then((d) => setAiReport(d.report)).catch(() => {});
      }
      if ((filter === "kept" || filter === "quarantined") && neighbour) setFile(neighbour.filename);
    } catch (e) {
      notify(e.message, { error: true });
      if (e.status === 404) load(); // the list here is out of date
    } finally {
      moving.current.delete(rec.filename);
    }
  };

  useEffect(() => {
    const onKey = (e) => {
      if (/INPUT|SELECT/.test(e.target.tagName) || e.target.closest?.(".drawer") || e.ctrlKey || e.metaKey) return;
      if (e.key === "ArrowRight") go(at + 1);
      else if (e.key === "ArrowLeft") go(at - 1);
      else if (e.key.toLowerCase() === "q" && !e.repeat) toggle();
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const dismissAiFlag = async () => {
    if (!rec) return;
    try {
      const d = await apiJson("/api/projects/ai-check/resolve", {
        method: "POST",
        body: JSON.stringify({ output_dir: config.output_dir, pair_name: pairName, filename: rec.filename, action: "dismiss" }),
      });
      setAiReport(d.report);
      notify(`${rec.filename} AI flag dismissed.`);
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const useAsCover = async () => {
    if (!rec) return;
    try {
      await apiJson("/api/projects/cover", {
        method: "POST",
        body: JSON.stringify({ output_dir: config.output_dir, pair_name: pairName, filename: rec.filename }),
      });
      notify("Project cover updated.");
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const restoreAll = async () => {
    try {
      const d = await apiJson(`/api/pairs/${encodeURIComponent(pairName)}/restore-all`, { method: "POST", body: JSON.stringify({ path: config.output_dir }) });
      apply((r) => (r.status === "quarantined" ? { ...r, status: "kept" } : r));
      notify(`Restored ${d.restored} frames.`);
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const tryGrade = async () => {
    setTesting(true);
    try {
      const d = await apiJson("/api/preview/color-live", {
        method: "POST",
        body: JSON.stringify({ output_dir: config.output_dir, pair_name: pairName, filename: rec.filename, variant, color: { ...config.color, method } }),
      });
      setTest({ ...d, variant, filename: rec.filename });
    } catch (e) {
      notify(e.message, { error: true });
    } finally {
      setTesting(false);
    }
  };

  const picker = names.length > 0 && (
    <Select aria-label="Video" style={{ width: "auto", maxWidth: 280 }} value={pairName} onChange={(v) => { setTarget({ pairName: v, filename: "" }); setFile(""); setTest(null); }} options={names.map((n) => [n, n])} />
  );

  if (records !== null && !all.length) {
    return (
      <div className="page-in">
        <section className="card">
          <div className="card-head"><h1 className="title">Review frames</h1>{picker}</div>
          <div className="empty">{pairName ? `${pairName} has no aligned frames yet. ` : "No videos yet. "}
            <button className="link" onClick={() => onGo(pairName ? "run" : "videos")}>{pairName ? "Go to the queue" : "Add videos"}</button>
          </div>
        </section>
      </div>
    );
  }

  const img = (view, f = rec?.filename, opts = {}) => alignedPreviewUrl(config.output_dir, pairName, f, view, { version, ...opts });
  const graded = Boolean(rec?.color?.LR_HRColor);
  const useGraded = graded && left === "graded";
  const liveTest = test && test.filename === rec?.filename ? test : null;
  const lrUrl = liveTest?.variant === "LR_HRColor" ? liveTest.image_data_url : rec && img(useGraded ? "variant:LR_HRColor" : "lr");
  const hrUrl = liveTest?.variant === "HR_LRColor" ? liveTest.image_data_url : rec && img("hr");
  const start = Math.max(0, Math.min(at - Math.floor(STRIP / 2), shown.length - STRIP));
  const ghost = rec?.qc?.ghost_score || 0;

  if (aiPanel) {
    return (
      <div className="page-in">
        <div className="row between wrap">
          <button className="btn" onClick={() => setAiPanel(false)}><ChevronLeft size={16} /> Back to frame review</button>
          <span className="dim small">Advisory AI visual check (runs standalone here or at the end of a full pipeline)</span>
        </div>
        <AiCheckView
          config={config}
          setConfig={setConfig}
          summary={summary}
          job={job}
          version={version}
          onStartAiCheck={onStartAiCheck}
          onCancel={onCancel}
          onOpenFrame={(pn, fn) => { setTarget({ pairName: pn, filename: fn }); setFile(fn); setAiPanel(false); }}
          onCounts={onCounts}
          notify={notify}
        />
      </div>
    );
  }

  return (
    <div className="page-in">
      <div className="row between wrap">
        <div className="row wrap">
          {picker}
          <Segmented
            label="Show"
            value={filter}
            onChange={(f) => { setFilter(f); setTest(null); }}
            options={[
              ["all", `All ${all.length}`],
              ["kept", `Kept ${count("kept")}`],
              ["quarantined", `Quarantined ${count("quarantined")}`],
              ["ghost", "Ghosting"],
              ...(different ? [["different", `Doesn't match ${different}`]] : []),
              ["ai", aiFlaggedHere ? `AI flagged ${aiFlaggedHere}` : (aiReport ? "AI flagged 0" : "AI flagged")],
              ...(aiCheckedHere ? [["ai_checked", `AI checked ${aiCheckedHere}`]] : []),
              ...(odd.size ? [["odd", `Odd timing ${odd.size}`]] : []),
            ]}
          />
        </div>
        <div className="row wrap">
          <button className="btn" onClick={() => setAiPanel(true)} title="Configure or run an advisory local vision-model check on this project">
            <Sparkles size={15} /> AI check{aiFlaggedTotal ? ` (${aiFlaggedTotal} flagged)` : ""}
          </button>
          {checking ? (
            <button className="btn stop" onClick={onCancel}><Square size={13} fill="currentColor" /> Stop checking, {Math.round(job.progress * 100)}%</button>
          ) : unchecked && (
            <button className="btn" disabled={job.busy} title="Checks every video for parts that don't line up, credits in another font, missing objects and changed poses, and quarantines those frames" onClick={onRecheck}>Find LR/HR differences</button>
          )}
          {count("quarantined") > 0 && <button className="btn" onClick={restoreAll}>Restore all quarantined</button>}
          <Select aria-label="Sort" style={{ width: "auto" }} value={sort} onChange={setSort} options={[["time", "In time order"], ["match", "Weakest alignment first"], ["ghost", "Strongest ghosting first"]]} />
        </div>
      </div>

      {!rec ? (
        <div className="empty">
          {records === null ? "Loading frames"
            : filter === "ai" ? (
              !aiReport ? (
                <>No AI check has been run on this project yet. <button className="link" onClick={() => setAiPanel(true)}>Open AI check</button></>
              ) : aiCheckedHere > 0 ? (
                <>AI check passed — no frames were flagged in this video ({aiCheckedHere} checked). <button className="link" onClick={() => setFilter("ai_checked")}>Browse {aiCheckedHere} AI-checked frames</button></>
              ) : (
                <>No frames from this video were flagged by the AI check. <button className="link" onClick={() => setAiPanel(true)}>Open AI check</button></>
              )
            ) : "No frames match this filter."}
        </div>
      ) : (
        <div className="split g-review">
          <section className="card" style={{ padding: 18 }}>
            <WipeCompare
              lrUrl={lrUrl}
              hrUrl={hrUrl}
              overlayUrl={img("overlay")}
              diffUrl={img("diff")}
              ghostUrl={img("ghost")}
              leftLabel={liveTest?.variant === "LR_HRColor" ? "LR, test regrade" : useGraded ? "LR, regraded" : "LR"}
              rightLabel={liveTest?.variant === "HR_LRColor" ? "HR, test regrade" : "HR"}
              extra={graded && <Segmented label="LR version" value={left} onChange={(v) => { setLeft(v); setTest(null); }} options={[["lr", "Original LR"], ["graded", "Regraded LR"]]} />}
            />
            <div className="row" style={{ marginTop: 14 }}>
              <button className="btn icon sm" aria-label="Previous frame" disabled={at === 0} onClick={() => go(at - 1)}><ChevronLeft size={17} /></button>
              <div className="strip grow">
                {shown.slice(start, start + STRIP).map((r) => (
                  <button key={r.filename} className={`thumb ${r === rec ? "active" : ""}`} title={r.filename} aria-label={`${r.filename}, ${r.status}`} aria-current={r === rec} onClick={(e) => { go(shown.indexOf(r)); e.currentTarget.blur(); }}>
                    <img src={img("lr", r.filename, { width: 180 })} alt="" loading="lazy" />
                    {aiByFile.get(r.filename)?.flagged && <span title="Flagged by AI check" style={{ position: "absolute", inset: "0 0 auto 0", height: 4, background: "var(--accent)" }} />}
                    {r.status === "quarantined" && <span style={{ position: "absolute", inset: "auto 0 0 0", height: 5, background: "var(--orange)" }} />}
                  </button>
                ))}
              </div>
              <button className="btn icon sm" aria-label="Next frame" disabled={at >= shown.length - 1} onClick={() => go(at + 1)}><ChevronRight size={17} /></button>
            </div>
          </section>

          <aside className="stack">
            <section className="card">
              <div className="row between" style={{ marginBottom: 14 }}>
                <span className="title num">{at + 1} <span className="dim">of {shown.length}</span></span>
                <span className={`tag ${rec.status === "kept" ? "ok" : "warn"}`}>{rec.status === "kept" ? "Kept" : "Quarantined"}</span>
              </div>
              <button className={`btn ${rec.status === "kept" ? "" : "primary"}`} style={{ width: "100%" }} onClick={toggle}>
                {rec.status === "kept" ? <><ShieldAlert size={16} /> Quarantine</> : <><ArchiveRestore size={16} /> Keep this frame</>}
              </button>
              {aiByFile.get(rec.filename)?.flagged && aiByFile.get(rec.filename)?.resolution !== "dismissed" && (
                <button className="btn sm" style={{ width: "100%", marginTop: 8 }} onClick={dismissAiFlag}>
                  <Sparkles size={15} /> Dismiss AI flag
                </button>
              )}
              <button className="btn sm" style={{ width: "100%", marginTop: 8 }} onClick={useAsCover}>
                <Image size={15} /> Use as cover
              </button>
              <dl className="facts num" style={{ marginTop: 18 }}>
                <dt>File</dt><dd>{rec.filename}</dd>
                <dt>LR time</dt><dd>{fmtTimeMs(rec.t_lr)}</dd>
                <dt>HR time</dt><dd>{fmtTimeMs(rec.t_hr)}</dd>
                {rec.align && (
                  <>
                    <dt>LR size</dt><dd>{rec.align.lr_width}×{rec.align.lr_height}</dd>
                    <dt>Alignment</dt><dd>{rec.align.ncc_before?.toFixed(3)} to {rec.align.ncc_after?.toFixed(3)}</dd>
                    <dt>Method</dt><dd>{rec.align.method_used}</dd>
                  </>
                )}
                <dt>Ghosting</dt><dd style={{ color: ghost >= config.qc.ghost_strong_alpha ? "var(--red-ink)" : undefined }}>{ghost.toFixed(3)}</dd>
                <dt>Shifted, foreign</dt><dd>{(rec.qc?.shifted_alpha || 0).toFixed(2)}, {(rec.qc?.foreign_alpha || 0).toFixed(2)}</dd>
                {config.qc.ghost_check_color_consistency && <><dt>Colour blend</dt><dd>{((rec.qc?.color_ghost_share || 0) * 100).toFixed(1)}%</dd></>}
                {odd.has(rec.filename) && <><dt>Timing</dt><dd style={{ color: "var(--orange-ink)" }}>Differs from nearby frames. Check that LR and HR show the same moment.</dd></>}
                {rec.rebuilt && <><dt>Note</dt><dd>The list of frames was damaged and rebuilt, so the measurements are gone.</dd></>}
                {rec.qc?.reasons?.length > 0 && <><dt>Flagged for</dt><dd style={{ color: "var(--orange-ink)" }}>{rec.qc.reasons.map((x) => REASONS[x] || x).join(", ")}</dd></>}
                {aiByFile.get(rec.filename) && (
                  <>
                    <dt>AI check</dt>
                    <dd style={{ color: aiByFile.get(rec.filename).flagged ? "var(--orange-ink)" : "var(--green-ink)" }}>
                      {aiByFile.get(rec.filename).verdict} ({Math.round((aiByFile.get(rec.filename).confidence || 0) * 100)}%)
                      {aiByFile.get(rec.filename).resolution ? ` [${aiByFile.get(rec.filename).resolution}]` : ""} — {aiByFile.get(rec.filename).reason}
                    </dd>
                  </>
                )}
              </dl>
              <p className="dim small" style={{ marginTop: 16 }}>Arrow keys step through frames, Q quarantines or restores, F flickers.</p>
            </section>

            <details className="card tool">
              <summary><span>Try a regrade</span><ChevronDown size={17} /></summary>
              <div className="stack" style={{ marginTop: 14 }}>
                <Field label="Direction"><Select value={variant} onChange={setVariant} options={[["LR_HRColor", "LR to HR colours"], ["HR_LRColor", "HR to LR colours"]]} /></Field>
                <Field label="Method"><Select value={method} onChange={setMethod} options={METHODS} /></Field>
                <button className="btn" disabled={testing} onClick={tryGrade}>{testing ? "Regrading" : "Try on this frame"}</button>
                {liveTest && (
                  <div className="small">
                    <span className="num">Colour error {liveTest.report.delta_before} to {liveTest.report.delta_after}.</span>{" "}
                    <button className="link" onClick={() => setTest(null)}>Clear</button>
                  </div>
                )}
                {method !== config.color.method && (
                  <button className="link small" style={{ textAlign: "left" }} onClick={() => { setConfig((p) => ({ ...p, color: { ...p.color, method } })); notify("Saved. The next run uses this method."); }}>
                    Use this method for the project
                  </button>
                )}
              </div>
            </details>
          </aside>
        </div>
      )}
    </div>
  );
}
