import React, { useEffect, useId, useState } from "react";

/** Number box that only commits a valid, in-range value when you leave it or press Enter. */
export function NumberInput({ id, value, onCommit, min, max, step, className = "input", ...rest }) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  const commit = () => {
    const n = Number(draft);
    if (draft.trim() === "" || Number.isNaN(n)) return setDraft(String(value));
    const v = Math.min(max ?? Infinity, Math.max(min ?? -Infinity, n));
    setDraft(String(v));
    if (v !== value) onCommit(v);
  };
  return (
    <input
      id={id}
      type="number"
      className={`${className} num`}
      min={min}
      max={max}
      step={step}
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => e.key === "Enter" && commit()}
      {...rest}
    />
  );
}

export function Field({ label, children, className = "" }) {
  const id = useId();
  return (
    <div className={`field ${className}`}>
      <label htmlFor={id}>{label}</label>
      {React.cloneElement(children, { id })}
    </div>
  );
}

export function Select({ options, value, onChange, className = "select", ...rest }) {
  return (
    <select className={className} value={value} onChange={(e) => onChange(e.target.value)} {...rest}>
      {options.map(([v, label]) => (
        <option key={v} value={v}>{label}</option>
      ))}
    </select>
  );
}

export function Check({ some = false, ...props }) {
  return (
    <input
      type="checkbox"
      className="check"
      ref={(el) => { if (el) el.indeterminate = some && !props.checked; }}
      {...props}
    />
  );
}

export function Segmented({ label, options, value, onChange }) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map(([v, text, Icon]) => (
        <button key={v} type="button" aria-pressed={value === v} onClick={() => onChange(v)}>
          {Icon && <Icon size={14} />} {text}
        </button>
      ))}
    </div>
  );
}
