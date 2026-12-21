import React, { useEffect, useState } from "react";
import { CheckCircle2, ShieldAlert, Sparkles, Square } from "lucide-react";
import { alignedPreviewUrl, apiJson, plural } from "../api";
import { patchSection } from "../settings";
import { Field, NumberInput, Select } from "./fields";

const VERDICT_LABELS = {
  ok: "OK",
  misaligned: "Misaligned",
  different_picture: "Different picture",
  ghosting: "Ghosting",
  warped: "Warped",
  damaged: "Damaged",
  unsure: "Unsure",
};

export default function AiCheckView({ config, setConfig, summary, job, version, onStartAiCheck, onCancel, onOpenFrame, onCounts, notify }) {
  const [settings, setSettings] = useState(null);
  const [report, setReport] = useState(null);
  const [testing, setTesting] = useState(false);
  const [detectedModels, setDetectedModels] = useState([]);
  const [showAll, setShowAll] = useState(false);

  const loadSettings = () => apiJson("/api/ai/settings").then(setSettings).catch(() => {});
  const loadReport = () => {
    if (!config?.output_dir) return;
    apiJson(`/api/projects/ai-check?${new URLSearchParams({ output_dir: config.output_dir })}`)
      .then((d) => setReport(d.report || null))
      .catch(() => {});
  };

  useEffect(() => { loadSettings(); }, []);
  useEffect(() => { loadReport(); }, [config?.output_dir, version, job.finished_at]);

  const saveSettings = async (patch) => {
    const next = { ...settings, ...patch };
    setSettings(next);
    try {
      setSettings(await apiJson("/api/ai/settings", { method: "POST", body: JSON.stringify(patch) }));
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const testConn = async () => {
    setTesting(true);
    try {
      const d = await apiJson("/api/ai/test", { method: "POST", body: JSON.stringify(settings) });
      setDetectedModels(d.models || []);
      notify(d.detail, { error: !d.ok });
    } catch (e) {
      notify(e.message, { error: true });
    } finally {
      setTesting(false);
    }
  };

  const resolve = async (item, action) => {
    try {
      const d = await apiJson("/api/projects/ai-check/resolve", {
        method: "POST",
        body: JSON.stringify({
          output_dir: config.output_dir,
          pair_name: item.pair_name,
          filename: item.filename,
          action,
        }),
      });
      setReport(d.report);
      if (action === "quarantine") {
        // Refresh counts for that pair
        apiJson(`/api/pairs/${encodeURIComponent(item.pair_name)}/records?${new URLSearchParams({ output_dir: config.output_dir })}`)
          .then((r) => onCounts?.(item.pair_name, r.records || []))
          .catch(() => {});
        notify(`${item.filename} moved to quarantine.`);
      } else {
        notify(`${item.filename} marked fine.`);
      }
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const readyFrames = config.pairs.reduce((n, p) => n + (p.enabled ? summary[p.name]?.kept || 0 : 0), 0);
  const running = job.running && job.job_type === "ai_check";
  const items = report?.items || [];
  const flagged = items.filter((it) => it.flagged);
  const visible = showAll ? items : flagged;

  return (
    <div className="page-in">
      <div className="split g-export">
        <section className="card stack">
          <div className="card-head" style={{ marginBottom: 0 }}>
            <div>
              <h1 className="title" style={{ fontSize: 28, fontWeight: 300 }}>AI visual check</h1>
              <span className="dim small">Optional local vision-model audit on ~5% of kept pairs per video (half borderline, half random).</span>
            </div>
          </div>

          <div className="notice soft small">
            Runs locally on your own PC and <strong>advises only</strong> — it never quarantines frames on its own. Queues after alignment so it doesn't fight RAFT for graphics memory.
          </div>

          {setConfig && (
            <label className="toggle" style={{ padding: "6px 0" }}>
              <span>
                <strong>Run automatically in full pipeline</strong>
                <small>Adds an advisory AI check as the last step of Full pipeline for this project (skipped if no model is set).</small>
              </span>
              <input
                type="checkbox"
                role="switch"
                className="switch"
                checked={Boolean(config.qc?.enable_ai_check)}
                onChange={(e) => setConfig(patchSection("qc", { enable_ai_check: e.target.checked }))}
              />
            </label>
          )}

          {settings && (
            <div className="stack" style={{ gap: 12 }}>
              <div className="two">
                <Field label="Local server">
                  <Select
                    value={settings.provider}
                    onChange={(v) => saveSettings({
                      provider: v,
                      endpoint: v === "ollama" ? "http://127.0.0.1:11434" : "http://127.0.0.1:1234/v1",
                    })}
                    options={[["ollama", "Ollama (local)"], ["openai_compat", "OpenAI-compatible (LM Studio, vLLM)"]]}
                  />
                </Field>
                <Field label="Server address">
                  <input
                    className="input"
                    value={settings.endpoint}
                    onChange={(e) => setSettings((s) => ({ ...s, endpoint: e.target.value }))}
                    onBlur={() => saveSettings({ endpoint: settings.endpoint })}
                  />
                </Field>
              </div>

              <div className="field">
                <label htmlFor="ai-model">Vision model name (type the exact name from your local server)</label>
                <div className="row">
                  <input
                    id="ai-model"
                    className="input grow"
                    placeholder="e.g. your installed local vision model"
                    value={settings.model}
                    onChange={(e) => setSettings((s) => ({ ...s, model: e.target.value }))}
                    onBlur={() => saveSettings({ model: settings.model })}
                  />
                  <button className="btn" disabled={testing} onClick={testConn}>{testing ? "Testing…" : "Test server"}</button>
                </div>
                {detectedModels.length > 0 && (
                  <div className="row wrap" style={{ gap: 6, marginTop: 4 }}>
                    <span className="dim small">Installed on server:</span>
                    {detectedModels.slice(0, 8).map((m) => (
                      <button key={m} className="btn bare sm" style={{ background: "var(--panel)" }} onClick={() => saveSettings({ model: m })}>{m}</button>
                    ))}
                  </div>
                )}
              </div>

              <div className="two">
                <Field label="Share of kept frames (%)">
                  <NumberInput
                    value={Math.round((settings.sample_fraction || 0.05) * 100)}
                    min={1}
                    max={100}
                    step={1}
                    onCommit={(v) => saveSettings({ sample_fraction: v / 100 })}
                  />
                </Field>
                <Field label="Min / max pairs per video">
                  <div className="row">
                    <NumberInput value={settings.min_per_video} min={1} max={100} step={1} onCommit={(v) => saveSettings({ min_per_video: Math.round(v) })} />
                    <span className="dim">to</span>
                    <NumberInput value={settings.max_per_video} min={1} max={500} step={5} onCommit={(v) => saveSettings({ max_per_video: Math.round(v) })} />
                  </div>
                </Field>
              </div>
            </div>
          )}
        </section>

        <section className={`glow ${running ? "orange" : report ? "done" : "idle"} stack`} style={{ justifyContent: "space-between", minHeight: 260 }}>
          <div>
            <div className="small">{running ? "AI check running" : report ? `Last check · ${report.model}` : "Ready to check"}</div>
            <div className="big num" style={{ marginTop: 10 }}>
              {running ? `${Math.round((job.progress || 0) * 100)}%` : report ? `${Math.round((report.pass_rate || 0) * 100)}%` : readyFrames.toLocaleString()}
            </div>
            <p className="num small" style={{ marginTop: 10 }}>
              {running
                ? job.message
                : report
                  ? `${report.ok} of ${report.checked} sampled kept pairs passed (${report.flagged} flagged for your eye). Agreement with FrameAligner: ${Math.round((report.agreement_rate || 0) * 100)}%.`
                  : readyFrames
                    ? `${plural(readyFrames, "kept frame")} available across ticked videos.`
                    : "Align at least one video before running an AI check."}
            </p>
          </div>
          {running ? (
            <button className="btn stop" style={{ alignSelf: "flex-start" }} onClick={onCancel}><Square size={14} fill="currentColor" /> Stop AI check</button>
          ) : (
            <button
              className="btn primary"
              style={{ alignSelf: "flex-start" }}
              disabled={!readyFrames || !settings?.model?.trim()}
              onClick={onStartAiCheck}
            >
              <Sparkles size={15} /> {job.busy ? "Add AI check to queue" : "Run AI check"}
            </button>
          )}
        </section>
      </div>

      {report && (
        <>
          <section className="card">
            <div className="card-head">
              <h2 className="title">Pass rate by video</h2>
              <span className="dim small">Sorted lowest first so a troubled episode stands out.</span>
            </div>
            <div className="list">
              {(report.per_video || []).map((pv) => (
                <div key={pv.pair_name} className="item">
                  <div className="grow">
                    <div className="item-name">{pv.pair_name}</div>
                    <div className="small dim num">{pv.ok} passed, {pv.flagged} flagged out of {pv.checked} sampled</div>
                  </div>
                  <span className={`tag num ${pv.flagged === 0 ? "ok" : pv.pass_rate < 0.85 ? "err" : "warn"}`}>
                    {Math.round((pv.pass_rate || 0) * 100)}% pass
                  </span>
                </div>
              ))}
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <div>
                <h2 className="title">{showAll ? `All checked pairs (${items.length})` : `Flagged pairs (${flagged.length})`}</h2>
                <span className="dim small">Frames FrameAligner kept that the vision model questioned.</span>
              </div>
              <button className="btn sm" onClick={() => setShowAll((s) => !s)}>
                {showAll ? `Show flagged only (${flagged.length})` : `Show all (${items.length})`}
              </button>
            </div>

            {visible.length === 0 ? (
              <div className="empty">No pairs were flagged — the vision model agreed with FrameAligner on every sampled pair.</div>
            ) : (
              <div className="ai-grid">
                {visible.map((it) => (
                  <div key={`${it.pair_name}/${it.filename}`} className="ai-card stack" style={{ gap: 10 }}>
                    <button
                      className="ai-preview"
                      title="Open in Review"
                      onClick={() => onOpenFrame(it.pair_name, it.filename)}
                    >
                      <img src={alignedPreviewUrl(config.output_dir, it.pair_name, it.filename, "lr", { width: 320, version })} alt="" loading="lazy" />
                      <img src={alignedPreviewUrl(config.output_dir, it.pair_name, it.filename, "hr", { width: 320, version })} alt="" loading="lazy" />
                    </button>
                    <div className="row between wrap" style={{ gap: 6 }}>
                      <span className="small num ellipsis" style={{ fontWeight: 500 }}>{it.filename}</span>
                      <span className={`tag ${it.verdict === "ok" ? "ok" : "warn"}`}>
                        {VERDICT_LABELS[it.verdict] || it.verdict} · {Math.round((it.confidence || 0) * 100)}%
                      </span>
                    </div>
                    <p className="small dim" style={{ minHeight: 34 }}>{it.reason || "No comment."}</p>
                    <div className="row between wrap" style={{ gap: 6, marginTop: "auto" }}>
                      {it.resolution === "quarantined" ? (
                        <span className="tag warn">Quarantined</span>
                      ) : it.resolution === "dismissed" ? (
                        <span className="tag ok">Marked fine</span>
                      ) : it.flagged ? (
                        <div className="row" style={{ gap: 6 }}>
                          <button className="btn sm danger" onClick={() => resolve(it, "quarantine")}><ShieldAlert size={13} /> Quarantine</button>
                          <button className="btn sm" onClick={() => resolve(it, "dismiss")}><CheckCircle2 size={13} /> It's fine</button>
                        </div>
                      ) : (
                        <span className="tag ok">Agreed</span>
                      )}
                      <button className="link small" onClick={() => onOpenFrame(it.pair_name, it.filename)}>Inspect</button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
