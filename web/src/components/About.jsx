import React, { useEffect, useRef, useState } from "react";
import { apiJson } from "../api";

const GITHUB = "https://github.com/stinkybread";

/** Who made FrameAligner, and which version this is. */
export default function About() {
  const [open, setOpen] = useState(false);
  const [version, setVersion] = useState("");
  const box = useRef(null);

  useEffect(() => {
    if (!open) return;
    if (!version) apiJson("/api/health").then((h) => setVersion(h.version || "")).catch(() => {});
    box.current.querySelector("a")?.focus();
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

  return (
    <div className="pop-wrap" ref={box}>
      <button className="btn" aria-expanded={open} onClick={() => setOpen(!open)}>About</button>
      {open && (
        <div className="pop about" role="dialog" aria-label="About FrameAligner">
          <p className="about-name">FrameAligner{version && <span className="dim"> {version}</span>}</p>
          <p>Turns pairs of low and high resolution videos into super-resolution datasets.</p>
          <p>
            By Vaibhav Bhat
            <br />
            <a href={GITHUB} target="_blank" rel="noopener noreferrer">github.com/stinkybread</a>
          </p>
        </div>
      )}
    </div>
  );
}
