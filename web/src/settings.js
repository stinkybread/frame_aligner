const clean = (cfg) => {
  const { project_name, output_dir, export_dir, pairs, ...rest } = cfg;
  return rest;
};
const stable = (v) => {
  if (Array.isArray(v)) return `[${[...v].map(stable).sort().join(",")}]`;
  if (v && typeof v === "object") return `{${Object.keys(v).sort().map((k) => `${k}:${stable(v[k])}`).join(",")}}`;
  return JSON.stringify(v);
};

/** The preset these settings match exactly, or "" when they've been customised. */
export function matchPreset(config, presets) {
  const mine = stable(clean(config));
  return Object.keys(presets || {}).find((k) => stable(clean(presets[k].config)) === mine) || "";
}

export const hasRegrade = (config) =>
  config.color.enable_variants && (config.color.variants || []).includes("LR_HRColor");

export function setVariant(config, name, on) {
  const order = ["HR", "LR_HRColor", "HR_LRColor"];
  // "enable_variants: false" means none are produced, whatever the list says
  const cur = new Set(config.color.enable_variants ? config.color.variants : ["HR"]);
  if (on) cur.add(name);
  else cur.delete(name);
  cur.add("HR");
  const variants = order.filter((v) => cur.has(v));
  return { ...config, color: { ...config.color, variants, enable_variants: variants.length > 1 } };
}

export const patchSection = (section, patch) => (prev) => ({
  ...prev,
  [section]: { ...prev[section], ...patch },
});
