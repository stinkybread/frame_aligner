import React from "react";
import { fmtTime } from "../api";

/**
 * Interactive SVG Sync Timeline Chart plotting Offset (HR - LR seconds)
 * across the LR timeline, showing piecewise segments, discontinuities,
 * and clickable anchor points.
 */
export default function SyncTimeline({ timeMap, duration, selectedTime, onSelectTime }) {
  const anchors = timeMap?.anchors || [];
  const segments = timeMap?.segments || [];

  if (!anchors.length) {
    return (
      <div style={{ padding: 28, textAlign: "center", color: "var(--text-dim)", background: "var(--bg)", borderRadius: 8, border: "1px solid var(--border)" }}>
        No sync anchors computed yet. Click <strong>Analyze Sync</strong> to map this pair.
      </div>
    );
  }

  const W = 820;
  const H = 220;
  const padL = 62;
  const padR = 20;
  const padT = 18;
  const padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const maxT = Math.max(duration || 1, ...anchors.map((a) => a.t_lr), 1);
  const offsets = anchors.map((a) => a.offset);
  const rawMinY = Math.min(...offsets);
  const rawMaxY = Math.max(...offsets);
  const ySpan = Math.max(1.5, rawMaxY - rawMinY);
  const minY = rawMinY - ySpan * 0.22;
  const maxY = rawMaxY + ySpan * 0.22;

  const xOf = (t) => padL + (t / maxT) * plotW;
  const yOf = (off) => padT + plotH - ((off - minY) / (maxY - minY)) * plotH;

  const yTicks = 4;
  const xTicks = 6;

  return (
    <div style={{ background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8, padding: "10px 8px 4px" }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto", display: "block" }}>
        {/* Horizontal grid lines */}
        {Array.from({ length: yTicks + 1 }).map((_, i) => {
          const v = minY + (i / yTicks) * (maxY - minY);
          const y = yOf(v);
          return (
            <g key={`yg-${i}`}>
              <line x1={padL} y1={y} x2={W - padR} y2={y} stroke="#1d273b" strokeWidth="1" />
              <text x={padL - 8} y={y + 4} textAnchor="end" fill="#7c8ba8" fontSize="10" fontFamily="monospace">
                {v >= 0 ? `+${v.toFixed(1)}s` : `${v.toFixed(1)}s`}
              </text>
            </g>
          );
        })}

        {/* Vertical time ticks */}
        {Array.from({ length: xTicks + 1 }).map((_, i) => {
          const t = (i / xTicks) * maxT;
          const x = xOf(t);
          return (
            <g key={`xg-${i}`}>
              <line x1={x} y1={padT} x2={x} y2={H - padB} stroke="#192234" strokeWidth="1" />
              <text x={x} y={H - 12} textAnchor="middle" fill="#7c8ba8" fontSize="10" fontFamily="monospace">
                {fmtTime(t)}
              </text>
            </g>
          );
        })}

        {/* Segment piecewise lines */}
        {segments.map((seg, idx) => {
          const off1 = seg.a * seg.lr_start + seg.b - seg.lr_start;
          const off2 = seg.a * seg.lr_end + seg.b - seg.lr_end;
          const x1 = xOf(seg.lr_start);
          const x2 = xOf(seg.lr_end);
          return (
            <g key={`seg-${idx}`}>
              {idx > 0 && (
                <line x1={x1} y1={padT} x2={x1} y2={H - padB} stroke="#fbbf24" strokeDasharray="4 4" strokeWidth="1.2" opacity="0.65" />
              )}
              <line x1={x1} y1={yOf(off1)} x2={x2} y2={yOf(off2)} stroke="#38bdf8" strokeWidth="2.5" strokeLinecap="round" />
            </g>
          );
        })}

        {/* Active scrub cursor */}
        {selectedTime != null && (
          <line x1={xOf(selectedTime)} y1={padT} x2={xOf(selectedTime)} y2={H - padB} stroke="#a78bfa" strokeWidth="1.5" />
        )}

        {/* Clickable anchor dots */}
        {anchors.map((a, idx) => {
          const cx = xOf(a.t_lr);
          const cy = yOf(a.offset);
          const isSel = selectedTime != null && Math.abs(selectedTime - a.t_lr) < 1.0;
          const fill = a.method === "bisect" ? "#fbbf24" : a.method === "blind" ? "#a78bfa" : "#34d399";
          return (
            <circle
              key={`anc-${idx}`}
              cx={cx}
              cy={cy}
              r={isSel ? 6 : 4}
              fill={fill}
              stroke="#080c14"
              strokeWidth="1.5"
              style={{ cursor: "pointer" }}
              onClick={() => onSelectTime && onSelectTime(a.t_lr)}
            >
              <title>{`LR ${fmtTime(a.t_lr)} → HR ${fmtTime(a.t_hr)} | offset ${a.offset >= 0 ? "+" : ""}${a.offset.toFixed(2)}s | NCC ${a.score.toFixed(3)} (${a.method})`}</title>
            </circle>
          );
        })}
      </svg>

      <div style={{ display: "flex", gap: 16, padding: "4px 10px 6px", fontSize: 11, color: "var(--text-dim)", flexWrap: "wrap" }}>
        <span><strong style={{ color: "#38bdf8" }}>━━</strong> Piecewise Fit ({segments.length} seg)</span>
        <span><strong style={{ color: "#34d399" }}>●</strong> Fast Anchor</span>
        <span><strong style={{ color: "#fbbf24" }}>●</strong> Discontinuity Bisect</span>
        <span><strong style={{ color: "#a78bfa" }}>●</strong> Blind Burst Anchor</span>
        <span style={{ marginLeft: "auto" }}>Click any dot to inspect synced frame</span>
      </div>
    </div>
  );
}
