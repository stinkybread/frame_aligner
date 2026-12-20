import React, { useEffect, useRef, useState } from "react";
import { apiJson, plural } from "../api";
import { Check } from "./fields";

const size = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b >= 1e6 ? `${Math.round(b / 1e6)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);

/** Asks before a project goes. Its files stay unless the box is ticked. */
export default function DeleteProject({ project, onClose, onDeleted, notify }) {
  const [files, setFiles] = useState(null); // what ticking the box would delete
  const [also, setAlso] = useState(false);
  const [busy, setBusy] = useState(false);
  const box = useRef(null);

  useEffect(() => {
    const before = document.activeElement;
    box.current.focus();
    apiJson(`/api/projects/files?${new URLSearchParams({ path: project.path })}`).then(setFiles).catch(() => setFiles({ missing: true }));
    return () => before?.focus?.();
  }, []);

  const keys = (e) => {
    if (e.key === "Escape" && !busy) onClose();
    if (e.key !== "Tab") return;
    const stops = [...box.current.querySelectorAll("button, input")].filter((x) => !x.disabled);
    const [first, last] = [stops[0], stops[stops.length - 1]];
    if (e.shiftKey && (document.activeElement === first || document.activeElement === box.current)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await apiJson("/api/projects/delete", { method: "POST", body: JSON.stringify({ path: project.path, delete_files: also }) });
      notify(also ? `Deleted ${project.name} and its files.` : `Removed ${project.name}. Its files are still in ${project.path}.`);
      onDeleted(project);
    } catch (e) {
      notify(e.message, { error: true });
      setBusy(false);
    }
  };

  const k = files?.kinds;
  const parts = k ? [
    k.frames.files > 0 && "every aligned and quarantined frame",
    k.dataset.files > 0 && "the exported dataset inside this project",
    "the settings and syncs",
  ].filter(Boolean) : [];
  const total = k ? Object.values(k).reduce((n, x) => ({ files: n.files + x.files, bytes: n.bytes + x.bytes }), { files: 0, bytes: 0 }) : null;

  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="del-title" tabIndex={-1} ref={box} onKeyDown={keys}>
        <div>
          <h2 className="title" id="del-title">Delete {project.name}?</h2>
          <p className="path" style={{ marginTop: 4 }}>{project.path}</p>
        </div>
        <p>It leaves your list of projects. Unless you tick the box, everything stays on disk and opening the folder brings it back.</p>
        {!files?.missing && (
          <label className={`choice ${also ? "on" : ""}`}>
            <Check checked={also} disabled={!files || busy} onChange={(e) => setAlso(e.target.checked)} />
            <span>
              <b>Delete its files too</b>
              <span className="small" style={{ display: "block", marginTop: 3 }}>
                {!files ? "Looking at what's there" : `${parts.join(", ").replace(/, ([^,]*)$/, " and $1").replace(/^./, (c) => c.toUpperCase())}: ${plural(total.files, "file")}, ${size(total.bytes)}. This can't be undone.`}
              </span>
            </span>
          </label>
        )}
        <p className="dim small">Your LR and HR videos are never deleted{files?.other?.length ? `, and neither is anything else in the folder (${files.other.slice(0, 3).join(", ")}${files.other.length > 3 ? " and more" : ""})` : ""}.</p>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn danger" disabled={busy} onClick={remove}>{busy ? "Deleting" : also ? "Delete project and files" : "Delete project"}</button>
        </div>
      </div>
    </div>
  );
}
