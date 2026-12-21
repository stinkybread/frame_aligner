/**
 * The themes. Colours live in themes.css; `paper`, `card` and `accent` here only paint the
 * swatches in the picker, the tab icon and the browser's own frame.
 */
export const THEMES = [
  { id: "rose", name: "Rose", paper: "#f4f4f3", card: "#ffffff", accent: "#e0176b", glow: "#f39abf" },
  { id: "sky", name: "Sky", paper: "#eaf3fa", card: "#ffffff", accent: "#0a6fc2", glow: "#7fc4f5" },
  { id: "dusk", name: "Dusk", paper: "#181530", card: "#231f42", accent: "#ff8a70", glow: "#a4508f" },
  { id: "black", name: "Pitch black", paper: "#000000", card: "#141414", accent: "#ff4f97", glow: "#8f1048" },
];
export const DEFAULT_THEME = "black";
const KEY = "framealigner.theme"; // index.html reads it too, before the first paint

export const currentTheme = () => {
  const id = document.documentElement.dataset.theme;
  return THEMES.some((t) => t.id === id) ? id : DEFAULT_THEME;
};

export function applyTheme(id) {
  const t = THEMES.find((x) => x.id === id) || THEMES.find((x) => x.id === DEFAULT_THEME) || THEMES[0];
  document.documentElement.dataset.theme = t.id;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", t.paper);
  const mark = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="17" fill="${t.accent}"/><path d="M17 47V21a4 4 0 0 1 4-4h26M31 47V35a4 4 0 0 1 4-4h12" fill="none" stroke="${t.id === "dusk" ? "#2b0d1c" : "#fff"}" stroke-width="6" stroke-linecap="round"/></svg>`;
  document.querySelector('link[rel="icon"]')?.setAttribute("href", `data:image/svg+xml,${encodeURIComponent(mark)}`);
  try {
    localStorage.setItem(KEY, t.id);
  } catch {}
}
