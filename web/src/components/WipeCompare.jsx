import React, { useEffect, useRef, useState } from "react";
import { ChevronsLeftRight, Columns2, Flame, Ghost, Layers, Repeat2 } from "lucide-react";
import { Check, Segmented } from "./fields";

/** Frame comparison: drag to wipe, flicker to spot sub-pixel drift, or view a diagnostic map. */
export default function WipeCompare({ lrUrl, hrUrl, overlayUrl, diffUrl, ghostUrl, leftLabel = "LR", rightLabel = "HR", extra }) {
  const [mode, setMode] = useState("wipe");
  const [split, setSplit] = useState(50);
  const [side, setSide] = useState("hr");
  const [pixelated, setPixelated] = useState(false);
  const stage = useRef(null);
  const dragging = useRef(false);

  useEffect(() => {
    if (mode !== "flicker") return;
    const id = setInterval(() => setSide((s) => (s === "hr" ? "lr" : "hr")), 450);
    return () => clearInterval(id);
  }, [mode]);

  useEffect(() => {
    const onKey = (e) => {
      if (/INPUT|SELECT/.test(e.target.tagName) || e.ctrlKey || e.metaKey) return;
      if (e.key.toLowerCase() === "f") setMode((m) => (m === "flicker" ? "wipe" : "flicker"));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const drag = (e) => {
    const r = stage.current.getBoundingClientRect();
    setSplit(Math.max(0, Math.min(100, ((e.clientX - r.left) / r.width) * 100)));
  };

  const modes = [["wipe", "Wipe", Columns2], ["flicker", "Flicker", Repeat2], ["overlay", "Overlay", Layers]];
  if (diffUrl) modes.push(["diff", "Difference", Flame]);
  if (ghostUrl) modes.push(["ghost", "Ghosts", Ghost]);
  const single = { overlay: [overlayUrl, "Both at 50%"], diff: [diffUrl, "Difference, 4× stronger"], ghost: [ghostUrl, "Yellow and red: shifted. Magenta: foreign edge"] }[mode];

  return (
    <div>
      <div className="row between wrap" style={{ marginBottom: 12 }}>
        <div className="row wrap">
          <Segmented label="Comparison" options={modes} value={mode} onChange={setMode} />
          {extra}
        </div>
        <label className="row small" style={{ gap: 8, cursor: "pointer" }}>
          <Check checked={pixelated} onChange={(e) => setPixelated(e.target.checked)} /> Sharp pixels
        </label>
      </div>
      <div
        ref={stage}
        className={`wipe-stage ${pixelated ? "pixelated" : ""}`}
        style={{ cursor: mode === "wipe" ? "ew-resize" : "default" }}
        onPointerDown={(e) => {
          if (mode !== "wipe") return;
          dragging.current = true;
          e.currentTarget.setPointerCapture(e.pointerId);
          drag(e);
        }}
        onPointerMove={(e) => dragging.current && drag(e)}
        onPointerUp={() => { dragging.current = false; }}
        onPointerCancel={() => { dragging.current = false; }}
      >
        {mode === "wipe" && (
          <>
            <img src={hrUrl} alt={rightLabel} />
            <div className="wipe-overlay-layer" style={{ clipPath: `inset(0 ${100 - split}% 0 0)`, background: "#2b2b2b" }}>
              <img src={lrUrl} alt={leftLabel} />
            </div>
            <div className="wipe-divider" style={{ left: `${split}%` }} />
            <div className="wipe-handle" style={{ left: `${split}%` }}><ChevronsLeftRight size={17} /></div>
            <span className="wipe-tag num" style={{ left: 12 }}>{leftLabel}</span>
            <span className="wipe-tag num" style={{ right: 12 }}>{rightLabel}</span>
          </>
        )}
        {mode === "flicker" && (
          <>
            {/* Both stay mounted so the swap is instant */}
            <img src={hrUrl} alt={rightLabel} />
            <img src={lrUrl} alt={leftLabel} style={{ visibility: side === "lr" ? "visible" : "hidden" }} />
            <span className="wipe-tag num" style={{ left: 12 }}>{side === "lr" ? leftLabel : rightLabel}</span>
          </>
        )}
        {single && (
          <>
            <img src={single[0]} alt={single[1]} />
            <span className="wipe-tag" style={{ left: 12 }}>{single[1]}</span>
          </>
        )}
      </div>
    </div>
  );
}
