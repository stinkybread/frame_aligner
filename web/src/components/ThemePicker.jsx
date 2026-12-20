import React, { useEffect, useRef, useState } from "react";
import { Palette } from "lucide-react";
import { THEMES, applyTheme, currentTheme } from "../themes";

/** A small drawing of the app in the theme's own colours. */
function Swatch({ paper, card, accent, glow }) {
  return (
    <svg viewBox="0 0 120 68" aria-hidden="true">
      <rect width="120" height="68" fill={paper} />
      <rect x="8" y="8" width="11" height="11" rx="3.5" fill={accent} />
      <rect x="8" y="25" width="62" height="35" rx="7" fill={glow} />
      <rect x="75" y="25" width="37" height="35" rx="7" fill={card} />
      <rect x="81" y="32" width="20" height="4" rx="2" fill={accent} />
      <rect x="81" y="41" width="25" height="4" rx="2" fill={glow} opacity="0.6" />
    </svg>
  );
}

export default function ThemePicker() {
  const [open, setOpen] = useState(false);
  const [theme, setTheme] = useState(currentTheme);
  const box = useRef(null);

  useEffect(() => {
    if (!open) return;
    box.current.querySelector('[aria-checked="true"]')?.focus();
    const away = (e) => !box.current.contains(e.target) && setOpen(false);
    const key = (e) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      box.current.querySelector("button")?.focus();
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", key);
    };
  }, [open]);

  const choose = (id) => {
    applyTheme(id);
    setTheme(id);
  };
  const arrows = (e) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    e.stopPropagation();
    const i = (THEMES.findIndex((t) => t.id === theme) + step + THEMES.length) % THEMES.length;
    choose(THEMES[i].id);
    e.currentTarget.children[i].focus();
  };

  return (
    <div className="pop-wrap" ref={box}>
      <button className="btn icon" aria-label="Theme" title="Theme" aria-expanded={open} onClick={() => setOpen(!open)}><Palette size={17} /></button>
      {open && (
        <div className="pop" role="radiogroup" aria-label="Theme" onKeyDown={arrows}>
          {THEMES.map((t) => (
            <button key={t.id} className="theme" role="radio" aria-checked={t.id === theme} tabIndex={t.id === theme ? 0 : -1} onClick={() => choose(t.id)}>
              <Swatch {...t} />
              <span>{t.name}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
