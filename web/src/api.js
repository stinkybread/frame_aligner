export async function apiJson(url, options = {}) {
  let res;
  try {
    res = await fetch(url, { headers: { "Content-Type": "application/json" }, ...options });
  } catch {
    throw new Error("FrameAligner isn't answering. Check that its window is still open.");
  }
  if (res.ok) return res.json();
  const text = await res.text(); // a body can only be read once
  let msg = text;
  try {
    const { detail } = JSON.parse(text);
    // Validation errors come as a list
    msg = Array.isArray(detail) ? detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ") : detail;
  } catch {}
  throw Object.assign(new Error(msg || `The server answered with error ${res.status}.`), { status: res.status });
}

export async function browseNative(mode = "folder", title = "Select Folder", initialDir = "") {
  const data = await apiJson("/api/browse", {
    method: "POST",
    body: JSON.stringify({ mode, title, initial_dir: initialDir || null }),
  });
  return data.path || "";
}

export function fmtTime(sec) {
  if (sec == null || Number.isNaN(Number(sec))) return "--:--:--";
  const s = Math.max(0, Number(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = Math.floor(s % 60);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

export function fmtTimeMs(sec) {
  if (sec == null || Number.isNaN(Number(sec))) return "--:--:--.---";
  const s = Math.max(0, Number(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = (s % 60).toFixed(2).padStart(5, "0");
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${r}`;
}

export function parseTimeInput(str) {
  if (str == null) return null;
  const s = String(str).trim();
  if (!s) return null;
  const parts = s.split(":").map(Number);
  if (parts.some((x) => Number.isNaN(x))) return null;
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  return Number(s);
}

export function syncPreviewUrl(outputDir, pairId, tLr, mode = "lr", exactMatch = true, applyAlign = false, version = 0) {
  const q = new URLSearchParams({
    output_dir: outputDir,
    pair_id: pairId,
    t_lr: String(tLr.toFixed(3)),
    mode,
    exact_match: String(exactMatch),
    apply_align: String(applyAlign),
    v: String(version),
  });
  return `/api/preview/sync?${q.toString()}`;
}

/** `version` changes after each run so the browser never shows a frame from an earlier one. */
export function alignedPreviewUrl(outputDir, pairName, filename, view = "lr", { width = 0, version = 0 } = {}) {
  const q = new URLSearchParams({
    output_dir: outputDir,
    pair_name: pairName,
    filename,
    view,
    v: String(version),
  });
  if (width) q.set("w", String(width));
  return `/api/preview/aligned?${q.toString()}`;
}

export function thumbUrl(outputDir, pairName, filename, version = 0) {
  const q = new URLSearchParams({ output_dir: outputDir, pair_name: pairName, filename, v: String(version) });
  return `/api/preview/thumb?${q.toString()}`;
}

export function coverUrl(projectPath, mtime = 0) {
  const q = new URLSearchParams({ path: projectPath, v: String(Math.round(mtime || 0)) });
  return `/api/projects/cover?${q.toString()}`;
}

export function summaryImageUrl(outputDir, file = "", version = 0) {
  const q = new URLSearchParams({ output_dir: outputDir, v: String(version) });
  if (file) q.set("file", file);
  return `/api/projects/summary/image?${q.toString()}`;
}

export const samePath = (a, b) => {
  const norm = (p) => (p || "").trim().replace(/[\\/]+$/, "").toLowerCase();
  return norm(a) === norm(b);
};

export const joinPath = (dir, name) => {
  const sep = dir.includes("\\") || !dir.includes("/") ? "\\" : "/";
  return `${dir.replace(/[\\/]+$/, "")}${sep}${name}`;
};

export const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

export function openFolder(path) {
  return apiJson("/api/open-folder", { method: "POST", body: JSON.stringify({ path }) });
}

/** A sentence naming the files a folder scan could not pair up, or "". */
export function leftOver({ lr = [], hr = [] } = {}) {
  const side = (files, has, lacks) => files.length > 0 &&
    `${files.length === 1 ? `1 ${has} video has` : `${files.length} ${has} videos have`} no ${lacks} with the same name: ${files.slice(0, 3).join(", ")}${files.length > 3 ? ` and ${files.length - 3} more` : ""}.`;
  return [side(lr, "LR", "HR"), side(hr, "HR", "LR")].filter(Boolean).join(" ");
}
