import React, { useEffect, useRef, useState } from "react";
import { Columns, Eye, Flame, Ghost, Layers, Sparkles } from "lucide-react";

/**
 * Pro-grade interactive frame comparison viewer:
 *   - wipe    : Draggable split-screen curtain (LR left / HR right)
 *   - flicker : Auto-alternating LR <-> HR every 450ms (best way to spot 0.5px drift!)
 *   - overlay : 50/50 blend
 *   - diff    : 4x Inferno residual heatmap
 *   - ghost   : Ghost diagnostic map (shifted vectors + magenta foreign edges)
 */
export default function WipeCompare({
  lrUrl,
  hrUrl,
  overlayUrl,
  diffUrl,
  ghostUrl,
  leftLabel = "LR",
  rightLabel = "HR",
  initialMode = "wipe",
  allowDiagnostics = true,
}) {
  const [mode, setMode] = useState(initialMode);
  const [split, setSplit] = useState(50);
  const [flickerSide, setFlickerSide] = useState("hr");
  const [pixelated, setPixelated] = useState(false);
  const stageRef = useRef(null);
  const dragging = useRef(false);

  useEffect(() => {
    if (mode !== "flicker") return;
    const id = setInterval(() => {
      setFlickerSide((s) => (s === "hr" ? "lr" : "hr"));
    }, 450);
    return () => clearInterval(id);
  }, [mode]);

  useEffect(() => {
    const onKey = (e) => {
      if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
      if (e.key.toLowerCase() === "f") {
        setMode((m) => (m === "flicker" ? "wipe" : "flicker"));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const updateSplit = (clientX) => {
    if (!stageRef.current) return;
    const rect = stageRef.current.getBoundingClientRect();
    const pct = Math.max(0, Math.min(100, ((clientX - rect.left) / rect.width) * 100));
    setSplit(pct);
  };

  const onPointerDown = (e) => {
    if (mode !== "wipe") return;
    dragging.current = true;
    e.currentTarget.setPointerCapture(e.pointerId);
    updateSplit(e.clientX);
  };

  const onPointerMove = (e) => {
    if (!dragging.current || mode !== "wipe") return;
    updateSplit(e.clientX);
  };

  const onPointerUp = () => {
    dragging.current = false;
  };

  return (
    <div>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <button className={`btn btn-sm ${mode === "wipe" ? "btn-primary" : ""}`} onClick={() => setMode("wipe")}>
            <Columns size={13} /> Wipe
          </button>
          <button className={`btn btn-sm ${mode === "flicker" ? "btn-primary" : ""}`} onClick={() => setMode("flicker")} title="Shortcut: F">
            <Sparkles size={13} /> Flicker (F)
          </button>
          {overlayUrl && (
            <button className={`btn btn-sm ${mode === "overlay" ? "btn-primary" : ""}`} onClick={() => setMode("overlay")}>
              <Layers size={13} /> 50/50 Overlay
            </button>
          )}
          {allowDiagnostics && diffUrl && (
            <button className={`btn btn-sm ${mode === "diff" ? "btn-primary" : ""}`} onClick={() => setMode("diff")}>
              <Flame size={13} /> Diff Heatmap
            </button>
          )}
          {allowDiagnostics && ghostUrl && (
            <button className={`btn btn-sm ${mode === "ghost" ? "btn-primary" : ""}`} onClick={() => setMode("ghost")}>
              <Ghost size={13} /> Ghost Map
            </button>
          )}
        </div>
        <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11.5, color: "var(--text-dim)", cursor: "pointer" }}>
          <input type="checkbox" checked={pixelated} onChange={(e) => setPixelated(e.target.checked)} />
          <Eye size={13} /> Nearest-Neighbor (Pixel Sharp)
        </label>
      </div>

      <div
        ref={stageRef}
        className={`wipe-stage ${pixelated ? "pixelated" : ""}`}
        style={{ cursor: mode === "wipe" ? "ew-resize" : "default" }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
      >
        {mode === "wipe" && (
          <>
            <img src={hrUrl} alt={rightLabel} />
            <div className="wipe-overlay-layer" style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }}>
              <img src={lrUrl} alt={leftLabel} />
            </div>
            <div className="wipe-divider" style={{ left: `${split}%` }} />
            <div className="wipe-handle" style={{ left: `${split}%` }}>⇄</div>
            <span className="wipe-tag" style={{ left: 10 }}>{leftLabel}</span>
            <span className="wipe-tag" style={{ right: 10 }}>{rightLabel}</span>
          </>
        )}

        {mode === "flicker" && (
          <>
            <img src={flickerSide === "lr" ? lrUrl : hrUrl} alt={flickerSide} />
            <span className="wipe-tag" style={{ left: 10, borderColor: flickerSide === "lr" ? "var(--amber)" : "var(--accent)" }}>
              FLICKER: {flickerSide === "lr" ? leftLabel : rightLabel}
            </span>
          </>
        )}

        {mode === "overlay" && overlayUrl && (
          <>
            <img src={overlayUrl} alt="Overlay" />
            <span className="wipe-tag" style={{ left: 10 }}>50/50 OVERLAY</span>
          </>
        )}

        {mode === "diff" && diffUrl && (
          <>
            <img src={diffUrl} alt="Diff Heatmap" />
            <span className="wipe-tag" style={{ left: 10 }}>4× RESIDUAL HEATMAP</span>
          </>
        )}

        {mode === "ghost" && ghostUrl && (
          <>
            <img src={ghostUrl} alt="Ghost Diagnostic" />
            <span className="wipe-tag" style={{ left: 10 }}>GHOST MAP (YELLOW/RED = SHIFTED, MAGENTA = FOREIGN)</span>
          </>
        )}
      </div>
    </div>
  );
}
