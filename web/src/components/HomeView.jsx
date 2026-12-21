import React, { useEffect, useState } from "react";
import { FolderOpen, Trash2 } from "lucide-react";
import { apiJson, browseNative, coverUrl, joinPath, plural, samePath } from "../api";
import { Field, Select } from "./fields";

export default function HomeView({ currentDir, presets, jobDir, onOpened, onContinue, onDelete, notify }) {
  const [projects, setProjects] = useState(null);
  const [baseDir, setBaseDir] = useState("");
  const [name, setName] = useState("");
  const [preset, setPreset] = useState("anime_ld_bd");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    apiJson("/api/projects")
      .then((d) => {
        setProjects(d.projects || []);
        setBaseDir(d.base_dir || "");
      })
      .catch((e) => {
        setProjects([]);
        notify(`Could not load projects: ${e.message}`, { error: true });
      });
  }, []);

  const request = async (url, body) => {
    setBusy(true);
    try {
      onOpened(await apiJson(url, { method: "POST", body: JSON.stringify(body) }));
    } catch (e) {
      notify(e.message, { error: true });
      setBusy(false);
    }
  };
  const open = (path) => (samePath(path, currentDir) ? onContinue() : request("/api/project/load", { path }));
  const create = (e) => {
    e.preventDefault();
    request("/api/projects/create", { name: name.trim(), base_dir: baseDir.trim(), preset });
  };
  const browse = async (title, then) => {
    try {
      const p = await browseNative("folder", title, baseDir);
      if (p) then(p);
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const folder = name.replace(/[^a-zA-Z0-9 ._-]+/g, "_").trim();

  return (
    <div className="page-in">
      <div className="split home-grid">
        <form className="glow pink stack" onSubmit={create} style={{ padding: 28 }}>
          <div>
            <h1 className="title" style={{ fontSize: 34, fontWeight: 300, letterSpacing: "-0.035em" }}>New project</h1>
            <p className="on-pink" style={{ marginTop: 6 }}>One per movie or show.</p>
          </div>
          <Field label="Name">
            <input className="input" autoFocus placeholder="Movie or show" value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Source type">
            <Select value={preset} onChange={setPreset} options={Object.entries(presets).map(([k, p]) => [k, p.label])} />
          </Field>
          <div className="field">
            <label htmlFor="base">Save in</label>
            <div className="row">
              <input id="base" className="input grow" value={baseDir} onChange={(e) => setBaseDir(e.target.value)} />
              <button type="button" className="btn on-color icon" aria-label="Choose where to save" onClick={() => browse("Choose where to keep projects", setBaseDir)}>
                <FolderOpen size={17} />
              </button>
            </div>
            {folder && baseDir && <span className="path on-pink">{joinPath(baseDir, folder)}</span>}
          </div>
          <button className="btn primary" disabled={busy || !folder || !baseDir.trim()}>Create project</button>
        </form>

        <section className="card">
          <div className="card-head">
            <h2 className="title">Projects</h2>
            <button className="btn" disabled={busy} onClick={() => browse("Open a project folder", open)}>
              <FolderOpen size={16} /> Open a folder
            </button>
          </div>
          {projects === null ? (
            <p className="dim">Loading projects</p>
          ) : projects.length === 0 ? (
            <div className="empty">No projects yet. Name one on the left to start.</div>
          ) : (
            <div className="proj">
              {projects.map((p) => {
                const isOpen = samePath(p.path, currentDir);
                return (
                  <div key={p.path} className="proj-card">
                  <button disabled={busy} className={`proj-open ${isOpen ? "current" : ""} ${p.has_cover ? "with-cover" : ""}`} title={p.path} onClick={() => open(p.path)}>
                    {p.has_cover && (
                      <div className="proj-cover">
                        <img src={coverUrl(p.path, p.cover_mtime)} alt="" loading="lazy" />
                      </div>
                    )}
                    <div className="proj-body">
                    <h3>{p.name}</h3>
                    {p.error ? (
                      <span className="small" style={{ color: "var(--red-ink)", overflowWrap: "anywhere" }}>{p.error}</span>
                    ) : (
                      <span className="dim small ellipsis" style={{ width: "100%" }}>
                        {p.pair_names.length ? p.pair_names.join(", ") : "No videos yet"}
                      </span>
                    )}
                    <span className="row wrap" style={{ gap: 6, marginTop: "auto", paddingTop: 12 }}>
                      {samePath(p.path, jobDir) && <span className="tag warn">Running</span>}
                      {isOpen && <span className="tag">Open now</span>}
                      {!p.error && <span className="tag" style={{ background: "var(--surface)" }}>{plural(p.pair_count, "video")}</span>}
                      {p.kept_count > 0 && <span className="tag ok">{plural(p.kept_count, "frame")} kept</span>}
                    </span>
                    </div>
                  </button>
                  <button className="btn bare sm icon" disabled={busy || samePath(p.path, jobDir)} aria-label={`Delete ${p.name}`} title={samePath(p.path, jobDir) ? "Can't be deleted while it runs" : "Delete project"} onClick={() => onDelete(p)}><Trash2 size={15} /></button>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
