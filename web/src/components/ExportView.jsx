import React from "react";
import { Download, FolderOpen, Square } from "lucide-react";
import { browseNative, joinPath, openFolder, plural, samePath } from "../api";
import { patchSection } from "../settings";
import { Field, Select } from "./fields";
import OutputOptions from "./OutputOptions";

export default function ExportView({ config, setConfig, summary, job, lastExport, onExport, onCancel, onGo, notify }) {
  // Saved with the project, because the queue exports here too. Empty means the usual folder in the project.
  const usual = joinPath(config.output_dir, "EXPORT_DATASET");
  const dir = config.export_dir || usual;
  const setDir = (v) => setConfig((prev) => ({ ...prev, export_dir: v.trim() && !samePath(v, usual) ? v : "" }));

  const ready = config.pairs.filter((p) => p.enabled && summary[p.name]?.kept > 0);
  const frames = ready.reduce((n, p) => n + summary[p.name].kept, 0);
  const keep = config.curation.enable_quality_ranking ? Math.ceil(frames * config.curation.keep_fraction - 1e-9) : frames;
  const exporting = job.running && job.stage === "export";
  const failed = !job.running && job.job_type === "export" && job.error;

  const browse = async () => {
    try {
      const p = await browseNative("folder", "Choose where to export", dir);
      if (p) setDir(p);
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  return (
    <div className="page-in">
      <div className="split g-export">
        <div className="stack" style={{ gap: 16 }}>
        <section className="card stack">
          <div className="card-head" style={{ marginBottom: 0 }}>
            <h1 className="title" style={{ fontSize: 28, fontWeight: 300 }}>Export the dataset</h1>
          </div>
          <div className="field">
            <label htmlFor="dest">Folder</label>
            <div className="row">
              <input id="dest" className="input grow" value={config.export_dir} placeholder={usual} onChange={(e) => setConfig((prev) => ({ ...prev, export_dir: e.target.value }))} />
              <button className="btn icon" aria-label="Choose export folder" onClick={browse}><FolderOpen size={17} /></button>
            </div>
            <span className="dim small">The queue exports here too. If the folder already has files, a new numbered one is made next to it.</span>
          </div>
          <Field label="File names">
            <Select
              value={config.curation.naming_scheme}
              onChange={(v) => setConfig(patchSection("curation", { naming_scheme: v }))}
              options={[["prefixed", "Video name and number, episode1_00001.png"], ["sequential", "Number only, 000001.png"], ["hash", "Content hash, a1b2c3d4e5.png"]]}
            />
          </Field>
        </section>
        <section className="card tool" style={{ padding: 14 }}>
          <OutputOptions config={config} setConfig={setConfig} detailed />
        </section>
        </div>

        <div className="stack">
          <section className="glow green" style={{ minHeight: 270, display: "flex", flexDirection: "column", justifyContent: "space-between", gap: 22 }}>
            <div>
              <div style={{ fontSize: 16 }}>{exporting ? "Exporting" : "Pairs to export"}</div>
              <div className="big num" style={{ fontSize: 72, marginTop: 12 }}>{exporting ? `${Math.round(job.progress * 100)}%` : keep.toLocaleString()}</div>
              <p style={{ marginTop: 10 }} className="num">
                {exporting ? job.message : !frames ? "Nothing aligned yet. Choose what you want here, then run the queue: it exports when it’s done." : keep < frames ? `The best of ${frames.toLocaleString()} kept frames from ${plural(ready.length, "video")}` : `Every kept frame from ${plural(ready.length, "video")}`}
              </p>
            </div>
            {exporting ? (
              <button className="btn stop" style={{ alignSelf: "flex-start" }} onClick={onCancel}><Square size={14} fill="currentColor" /> {job.job_type === "export" ? "Stop exporting" : "Stop this run"}</button>
            ) : frames ? (
              <button className="btn on-color" style={{ alignSelf: "flex-start" }} onClick={() => onExport(dir.trim())}>
                <Download size={16} /> {job.busy ? "Add export to queue" : "Export dataset"}
              </button>
            ) : (
              <button className="btn on-color" style={{ alignSelf: "flex-start" }} onClick={() => onGo("run")}>Go to the queue</button>
            )}
          </section>
          {failed && <div className="notice"><strong>Export failed.</strong> {job.error}</div>}
          {lastExport && !exporting && (
            <section className="card">
              <h2 className="title" style={{ marginBottom: 14 }}>Last export</h2>
              <dl className="facts num">
                <dt>Pairs</dt><dd>{lastExport.kept_after_ranking.toLocaleString()} of {lastExport.total_source_pairs.toLocaleString()}</dd>
                <dt>For training</dt><dd>{lastExport.train_pairs.toLocaleString()}</dd>
                <dt>For validation</dt><dd>{lastExport.val_pairs.toLocaleString()}</dd>
                <dt>Tiles</dt><dd>{lastExport.tiles_created.toLocaleString()}</dd>
                <dt>Scale</dt><dd>{lastExport.scale}×</dd>
                {lastExport.cross_video_dupes_removed > 0 && <><dt>Cross-episode dupes</dt><dd>{plural(lastExport.cross_video_dupes_removed, "repeat")} skipped (sharpest kept)</dd></>}
                {lastExport.skipped > 0 && <><dt>Skipped</dt><dd style={{ color: "var(--orange-ink)" }}>{plural(lastExport.skipped, "frame")} with sizes that don't match</dd></>}
                <dt>Image sets</dt><dd>{lastExport.variants.join(", ")}</dd>
                <dt>Folder</dt><dd>{lastExport.export_dir}</dd>
              </dl>
              <button className="btn" style={{ marginTop: 16 }} onClick={() => openFolder(lastExport.export_dir).catch((e) => notify(e.message, { error: true }))}>
                <FolderOpen size={16} /> Open folder
              </button>
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
