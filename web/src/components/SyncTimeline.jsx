import React from "react";
import { fmtTime } from "../api";

const KINDS = {
  fast: ["#1f8f2c", "Matched point"],
  bisect: ["#f36a1d", "Around an edit"],
  blind: ["#7a3fd0", "Blind match"],
};

/** HR minus LR offset across the LR timeline. Dots are matched points and can be clicked. */
export default function SyncTimeline({ timeMap, duration, selectedTime, onSelectTime }) {
  const anchors = timeMap?.anchors || [];
  const segments = timeMap?.segments || [];
  if (!anchors.length) return null;

  const W = 900, H = 236, L = 60, R = 18, T = 14, B = 30;
  const plotW = W - L - R;
  const plotH = H - T - B;
  const maxT = Math.max(duration || 1, ...anchors.map((a) => a.t_lr), 1);
  const offsets = anchors.map((a) => a.offset);
  const span = Math.max(1.5, Math.max(...offsets) - Math.min(...offsets));
  const minY = Math.min(...offsets) - span * 0.22;
  const maxY = Math.max(...offsets) + span * 0.22;
  const x = (t) => L + (t / maxT) * plotW;
  const y = (o) => T + plotH - ((o - minY) / (maxY - minY)) * plotH;
  const used = Object.keys(KINDS).filter((k) => anchors.some((a) => (KINDS[a.method] ? a.method : "fast") === k));

  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto", display: "block" }} role="img" aria-label="Offset between HR and LR over time">
        {Array.from({ length: 5 }, (_, i) => {
          const v = minY + (i / 4) * (maxY - minY);
          return (
            <g key={i}>
              <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="#e4e4e1" />
              <text x={L - 10} y={y(v) + 4} textAnchor="end" fill="#6d5862" fontSize="12" className="num">{`${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)}s`}</text>
            </g>
          );
        })}
        {Array.from({ length: 7 }, (_, i) => (
          <text key={i} x={x((i / 6) * maxT)} y={H - 6} textAnchor={i === 6 ? "end" : "middle"} fill="#6d5862" fontSize="12" className="num">{fmtTime((i / 6) * maxT)}</text>
        ))}
        {segments.map((s, i) => (
          <g key={i}>
            {i > 0 && <line x1={x(s.lr_start)} x2={x(s.lr_start)} y1={T} y2={H - B} stroke="#f36a1d" strokeDasharray="3 5" />}
            <line x1={x(s.lr_start)} x2={x(s.lr_end)} y1={y((s.a - 1) * s.lr_start + s.b)} y2={y((s.a - 1) * s.lr_end + s.b)} stroke="#2a0a18" strokeWidth="2" strokeLinecap="round" />
          </g>
        ))}
        {selectedTime != null && <line x1={x(selectedTime)} x2={x(selectedTime)} y1={T} y2={H - B} stroke="#e0176b" strokeWidth="1.5" />}
        {anchors.map((a, i) => (
          <circle
            key={i}
            cx={x(a.t_lr)}
            cy={y(a.offset)}
            r={selectedTime != null && Math.abs(selectedTime - a.t_lr) < 1 ? 7.5 : 5}
            fill={(KINDS[a.method] || KINDS.fast)[0]}
            stroke="#fff"
            strokeWidth="2"
            style={{ cursor: "pointer" }}
            onClick={() => onSelectTime(a.t_lr)}
          >
            <title>{`LR ${fmtTime(a.t_lr)}, HR ${fmtTime(a.t_hr)}, offset ${a.offset.toFixed(2)}s, match ${a.score.toFixed(3)}`}</title>
          </circle>
        ))}
      </svg>
      <div className="row wrap dim small" style={{ gap: 18, marginTop: 10 }}>
        {used.map((k) => (
          <span key={k} className="row" style={{ gap: 7 }}>
            <i style={{ width: 9, height: 9, borderRadius: 9, background: KINDS[k][0] }} /> {KINDS[k][1]}
          </span>
        ))}
        <span>Click a point to see its frames below.</span>
      </div>
    </div>
  );
}
