import React, { useEffect, useRef, useState } from "react";

const CX = 450;
const CY = 190;
const HALF_W = 178;
const HALF_H = 133;

function useEased(target) {
  const [value, setValue] = useState(target);
  const ref = useRef(target);
  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      ref.current = target;
      setValue(target);
      return;
    }
    let id;
    const tick = () => {
      const d = target - ref.current;
      ref.current = Math.abs(d) < 0.002 ? target : ref.current + d * 0.08;
      setValue(ref.current);
      if (ref.current !== target) id = requestAnimationFrame(tick);
    };
    id = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(id);
  }, [target]);
  return value;
}

/** Grid lines of one 4:3 frame, bulged like a CRT, rotated and shifted. */
function framePath({ bulge, angle, dx, dy }) {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  const at = (u, v) => {
    const k = 1 + bulge * (1 - (u * u + v * v) / 2);
    const x = u * HALF_W * k;
    const y = v * HALF_H * k;
    return `${(CX + dx + x * cos - y * sin).toFixed(1)} ${(CY + dy + x * sin + y * cos).toFixed(1)}`;
  };
  const line = (fn) => `M${Array.from({ length: 17 }, (_, i) => fn(-1 + i / 8)).join("L")}`;
  const out = [];
  for (let i = 0; i <= 8; i++) out.push(line((t) => at(-1 + i / 4, t)));
  for (let i = 0; i <= 6; i++) out.push(line((t) => at(t, -1 + i / 3)));
  return out.join("");
}

const SPOTS = [
  { box: [14, 42], line: "M204 78H236V96H272" },
  { box: [14, 262], line: "M204 298H236V284H272" },
  { box: [696, 42], line: "M696 78H664V96H628" },
  { box: [696, 262], line: "M696 298H664V284H628" },
];

/** The job, drawn: a warped LR frame settles onto the HR frame as progress reaches 100%. */
export default function AlignVisual({ progress, text, callouts = [] }) {
  const p = useEased(progress);
  const m = 1 - p;
  return (
    <svg viewBox="0 0 900 384" role="img" aria-label={`${text}. ${callouts.map((c) => `${c.label} ${c.value}`).join(", ")}`}>
      <defs>
        <radialGradient id="av-fade" gradientUnits="userSpaceOnUse" cx={CX} cy={CY} r="210">
          <stop offset="0.3" stopColor="#fff" stopOpacity="0.12" />
          <stop offset="0.62" stopColor="#fff" />
        </radialGradient>
        <mask id="av-mask"><rect width="900" height="384" fill="url(#av-fade)" /></mask>
      </defs>
      <g mask="url(#av-mask)" fill="none" stroke="#fff" strokeLinejoin="round">
        <path d={framePath({ bulge: 0, angle: 0.05 * m, dx: 22 * m, dy: -12 * m })} strokeWidth="1.2" opacity="0.6" />
        <path d={framePath({ bulge: 0.2 * m, angle: -0.13 * m, dx: -26 * m, dy: 14 * m })} strokeWidth="1.7" />
      </g>
      <text x={CX} y={CY + 33} textAnchor="middle" fill="#fff" fontSize={text.length > 3 ? 92 : 108} className="dots">{text}</text>
      {callouts.slice(0, 4).map((c, i) => {
        const { box: [x, y], line } = SPOTS[i];
        const [ex, ey] = [i < 2 ? 272 : 628, i % 2 ? 284 : 96];
        return (
          <g key={c.label}>
            <path d={line} fill="none" stroke="#fff" strokeWidth="1.5" strokeLinejoin="round" />
            <circle cx={ex} cy={ey} r="4.5" fill="#fff" />
            <rect x={x} y={y} width="190" height="72" rx="17" fill="#fff" fillOpacity="0.93" />
            <text x={x + 18} y={y + 27} fontSize="14.5" fill="#6d5862">{c.label}</text>
            <text x={x + 18} y={y + 55} fontSize="25" fontWeight="500" fill="#2a0a18" className="num">{c.value.toLocaleString()}</text>
          </g>
        );
      })}
    </svg>
  );
}
