import React, { useEffect, useState } from "react";
import { FolderOpen, FolderPlus, Layers, X } from "lucide-react";
import { apiJson, browseNative } from "../api";

export default function ProjectModal({
  open,
  canClose,
  currentOutputDir,
  presets,
  onClose,
  onProjectLoaded,
  notify,
}) {
  const [projects, setProjects] = useState([]);
  const [baseDir, setBaseDir] = useState("D:\\FrameAligner_Projects");
  const [newName, setNewName] = useState("");
  const [newPreset, setNewPreset] = useState("anime_ld_bd");
  const [busy, setBusy] = useState(false);

  const refresh = async () => {
    try {
      const data = await apiJson("/api/projects");
      setProjects(data.projects || []);
      if (data.base_dir) setBaseDir(data.base_dir);
    } catch {}
  };

  useEffect(() => {
    if (open) refresh();
  }, [open]);

  if (!open) return null;

  const cleanPreviewName = newName.replace(/[^a-zA-Z0-9 ._-]+/g, "_").trim();
  const previewPath = cleanPreviewName
    ? `${baseDir.replace(/[\\/]+$/, "")}\\${cleanPreviewName}`
    : `${baseDir.replace(/[\\/]+$/, "")}\\<project-name>`;

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!newName.trim()) {
      notify("Enter a name for your new project (e.g. Roujin Z).", true);
      return;
    }
    setBusy(true);
    try {
      const data = await apiJson("/api/projects/create", {
        method: "POST",
        body: JSON.stringify({
          name: newName.trim(),
          base_dir: baseDir.trim(),
          preset: newPreset,
        }),
      });
      setNewName("");
      onProjectLoaded(data, newPreset);
      onClose();
      notify(`Created & opened project "${data.config.project_name}".`);
    } catch (err) {
      notify(err.message, true);
    } finally {
      setBusy(false);
    }
  };

  const handleOpenPath = async (dirPath) => {
    if (!dirPath) return;
    setBusy(true);
    try {
      const data = await apiJson("/api/project/load", {
        method: "POST",
        body: JSON.stringify({ path: dirPath }),
      });
      onProjectLoaded(data);
      onClose();
      notify(`Opened project "${data.config.project_name}".`);
    } catch (err) {
      notify(err.message, true);
    } finally {
      setBusy(false);
    }
  };

  const norm = (s) => (s || "").replace(/[\\/]+$/, "").toLowerCase();

  return (
    <div className="modal-backdrop" onClick={() => canClose && onClose()}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div className="brand-dot"><Layers size={15} /></div>
            <div>
              <div style={{ fontSize: 16, fontWeight: 700 }}>Projects & Workspaces</div>
              <div style={{ fontSize: 12, color: "var(--text-dim)" }}>
                Each movie or show gets its own clean project folder for sync cache, aligned pairs, and exports.
              </div>
            </div>
          </div>
          {canClose && (
            <button className="btn btn-sm" onClick={onClose} title="Close">
              <X size={14} />
            </button>
          )}
        </div>

        <div className="grid-2" style={{ alignItems: "start", gap: 18 }}>
          {/* Left: Create New Project */}
          <form onSubmit={handleCreate} className="card" style={{ marginBottom: 0 }}>
            <div className="card-title" style={{ marginBottom: 12 }}>
              <FolderPlus size={15} color="var(--accent)" /> Create New Project
            </div>

            <div className="field" style={{ marginBottom: 10 }}>
              <label>Project Name</label>
              <input
                type="text"
                autoFocus
                placeholder="e.g. Roujin Z, Akira LD, Sherlock Hound"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
              />
            </div>

            <div className="field" style={{ marginBottom: 10 }}>
              <label>Projects Location (Parent Folder)</label>
              <div className="field-row">
                <input
                  type="text"
                  style={{ flex: 1 }}
                  value={baseDir}
                  onChange={(e) => setBaseDir(e.target.value)}
                />
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={async () => {
                    const p = await browseNative("folder", "Select Projects Parent Folder", baseDir);
                    if (p) setBaseDir(p);
                  }}
                >
                  <FolderOpen size={13} /> Browse
                </button>
              </div>
            </div>

            <div className="field" style={{ marginBottom: 12 }}>
              <label>Starting Workflow Preset</label>
              <select value={newPreset} onChange={(e) => setNewPreset(e.target.value)}>
                {Object.entries(presets || {}).map(([k, p]) => (
                  <option key={k} value={k}>{p.label}</option>
                ))}
              </select>
            </div>

            <div
              className="mono"
              style={{
                fontSize: 11,
                color: "var(--text-dim)",
                background: "var(--bg)",
                border: "1px solid var(--border)",
                borderRadius: 6,
                padding: "7px 9px",
                marginBottom: 12,
                wordBreak: "break-all",
              }}
            >
              Folder: <span style={{ color: "var(--accent)" }}>{previewPath}</span>
            </div>

            <button type="submit" className="btn btn-primary" style={{ width: "100%" }} disabled={busy}>
              <FolderPlus size={14} /> Create & Open Project
            </button>
          </form>

          {/* Right: Open Existing / Recent */}
          <div className="card" style={{ marginBottom: 0 }}>
            <div className="card-header" style={{ marginBottom: 10 }}>
              <div className="card-title"><FolderOpen size={15} color="var(--accent)" /> Open Project</div>
              <button
                type="button"
                className="btn btn-sm"
                disabled={busy}
                onClick={async () => {
                  const p = await browseNative("folder", "Open Existing Project Folder", baseDir);
                  if (p) handleOpenPath(p);
                }}
              >
                <FolderOpen size={13} /> Browse Folder...
              </button>
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: 330, overflowY: "auto" }}>
              {projects.length === 0 ? (
                <div style={{ padding: 24, textAlign: "center", color: "var(--text-dim)", fontSize: 12 }}>
                  No existing projects found yet. Create your first project on the left!
                </div>
              ) : (
                projects.map((proj) => {
                  const isCurrent = norm(proj.path) === norm(currentOutputDir);
                  return (
                    <button
                      key={proj.path}
                      type="button"
                      disabled={busy}
                      className={`project-list-card ${isCurrent ? "current" : ""}`}
                      onClick={() => handleOpenPath(proj.path)}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                        <strong style={{ fontSize: 13 }}>{proj.name}</strong>
                        <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                          {isCurrent && <span className="badge badge-info">OPEN</span>}
                          {proj.kept_count > 0 && <span className="badge badge-ok">{proj.kept_count} kept</span>}
                          <span className="badge badge-dim">{proj.pair_count} pair{proj.pair_count === 1 ? "" : "s"}</span>
                        </div>
                      </div>
                      <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)", wordBreak: "break-all" }}>
                        {proj.path}
                      </div>
                      {proj.pair_names?.length > 0 && (
                        <div style={{ fontSize: 11, color: "var(--text-dim)" }}>
                          Videos: {proj.pair_names.slice(0, 4).join(", ")}{proj.pair_names.length > 4 ? ` +${proj.pair_names.length - 4}` : ""}
                        </div>
                      )}
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
