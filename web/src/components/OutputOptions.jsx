import React from "react";
import { hasRegrade, patchSection, setVariant } from "../settings";
import { Field, NumberInput, Select } from "./fields";

function Option({ tone, title, detail, on, onToggle, children }) {
  return (
    <div className={`opt ${tone} ${on ? "on" : ""}`}>
      <label className="opt-head">
        <span>
          <b>{title}</b>
          <span className="dim small">{on ? detail : "Off"}</span>
        </span>
        <input type="checkbox" role="switch" className="switch" checked={on} onChange={(e) => onToggle(e.target.checked)} />
      </label>
      {on && children && <div className="opt-body">{children}</div>}
    </div>
  );
}

/** What ends up in the dataset. Shown compact on Videos, with full controls on Export. */
export default function OutputOptions({ config, setConfig, detailed = false }) {
  const c = config.curation;
  const set = (patch) => setConfig(patchSection("curation", patch));
  const keep = Math.round(c.keep_fraction * 100);

  return (
    <div className="opts">
      {!detailed && (
        <Option
          tone="o1"
          title="Regrade LR to HR"
          detail="Adds an LR set matched to the HR colours"
          on={hasRegrade(config)}
          onToggle={(on) => setConfig((prev) => setVariant(prev, "LR_HRColor", on))}
        />
      )}
      <Option
        tone="o2"
        title="Pareto ranking"
        detail={`Keeps the sharpest, cleanest ${keep}%`}
        on={c.enable_quality_ranking}
        onToggle={(on) => set({ enable_quality_ranking: on })}
      >
        {detailed && (
          <>
            <Field label={`Keep the top ${keep}%`}>
              <input type="range" min={0.1} max={1} step={0.05} value={c.keep_fraction} onChange={(e) => set({ keep_fraction: Number(e.target.value) })} />
            </Field>
            <Field label="Ranking method">
              <Select
                value={c.ranking_method}
                onChange={(v) => set({ ranking_method: v })}
                options={[["soft_pareto", "Soft Pareto (recommended)"], ["pareto", "Strict Pareto"], ["mean", "Weighted mean"]]}
              />
            </Field>
          </>
        )}
      </Option>
      <Option
        tone="o3"
        title="Tiling"
        detail={c.tile_mode === "grid" ? `${c.hr_tile_size} px grid` : `${c.hr_tile_size} px, up to ${c.tile_max_per_image} per frame`}
        on={c.enable_tiling}
        onToggle={(on) => set({ enable_tiling: on })}
      >
        {detailed && (
          <>
            <Field label="Tile selection">
              <Select
                value={c.tile_mode}
                onChange={(v) => set({ tile_mode: v })}
                options={[["sharpness_nms", "Sharpest areas"], ["grid", "Uniform grid"]]}
              />
            </Field>
            <div className="two">
              <Field label="HR tile size (px)">
                <NumberInput value={c.hr_tile_size} min={128} max={4096} step={64} onCommit={(v) => set({ hr_tile_size: Math.round(v) })} />
              </Field>
              {c.tile_mode !== "grid" && (
                <Field label="Most tiles per frame">
                  <NumberInput value={c.tile_max_per_image} min={1} max={32} step={1} onCommit={(v) => set({ tile_max_per_image: Math.round(v) })} />
                </Field>
              )}
            </div>
          </>
        )}
      </Option>
      <Option
        tone="o4"
        title="Validation set"
        detail={`${c.val_size} varied pairs copied to VAL`}
        on={c.create_validation_set}
        onToggle={(on) => set({ create_validation_set: on })}
      >
        {detailed && (
          <div className="two">
            <Field label="Pairs">
              <NumberInput value={c.val_size} min={1} max={100} step={1} onCommit={(v) => set({ val_size: Math.round(v) })} />
            </Field>
            <Field label="Pick by">
              <Select
                value={c.val_method}
                onChange={(v) => set({ val_method: v })}
                options={[["diversity", "Most varied"], ["uniform", "Evenly spaced"], ["random", "Random"]]}
              />
            </Field>
          </div>
        )}
      </Option>
    </div>
  );
}
