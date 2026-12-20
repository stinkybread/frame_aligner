export async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      msg = data.detail || JSON.stringify(data);
    } catch {
      msg = await res.text();
    }
    throw new Error(msg);
  }
  return res.json();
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

export function syncPreviewUrl(outputDir, pairId, tLr, mode = "lr", exactMatch = true, applyAlign = false) {
  const q = new URLSearchParams({
    output_dir: outputDir,
    pair_id: pairId,
    t_lr: String(tLr.toFixed(3)),
    mode,
    exact_match: String(exactMatch),
    apply_align: String(applyAlign),
  });
  return `/api/preview/sync?${q.toString()}`;
}

export function alignedPreviewUrl(outputDir, pairName, filename, view = "lr") {
  const q = new URLSearchParams({
    output_dir: outputDir,
    pair_name: pairName,
    filename,
    view,
  });
  return `/api/preview/aligned?${q.toString()}`;
}
