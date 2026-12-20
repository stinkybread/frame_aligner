import React, { useLayoutEffect, useRef } from "react";

const CX = 450;
const CY = 190;
const HALF_W = 178;
const HALF_H = 133;
const TAU = Math.PI * 2;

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

// How a frame can arrive: each one is bent, turned and shifted a little differently
const ARRIVALS = [
  { bulge: 0.2, angle: -0.13, dx: -26, dy: 14 },
  { bulge: -0.13, angle: 0.11, dx: 30, dy: 10 },
  { bulge: 0.16, angle: 0.15, dx: -20, dy: -18 },
  { bulge: -0.1, angle: -0.16, dx: 24, dy: -14 },
];
const FLAT = { bulge: 0, angle: 0, dx: 0, dy: 0 };
const SECONDS_PER_FRAME = 4.4;

const clamp = (x) => Math.min(1, Math.max(0, x));
const smooth = (x) => { const c = clamp(x); return c * c * (3 - 2 * c); };
const mix = (a, b, k) => a + (b - a) * k;
const blend = (a, b, k) => Object.fromEntries(Object.keys(FLAT).map((key) => [key, mix(a[key], b[key], k)]));

/** Where both frames are at time `t`: `hr` is the target, `lr` the one being pulled straight. */
function poseAt(mode, t) {
  if (mode === "running") {
    const turn = t / SECONDS_PER_FRAME;
    const u = turn % 1;
    const from = ARRIVALS[Math.floor(turn) % ARRIVALS.length];
    // Arrive, settle with a small overshoot, lock, leave
    const settle = smooth((u - 0.08) / 0.5);
    const wobble = Math.sin(clamp((u - 0.34) / 0.3) * TAU) * 0.07 * (1 - smooth((u - 0.34) / 0.3));
    const left = 1 - settle + wobble;
    return {
      hr: FLAT,
      lr: blend(FLAT, from, left),
      alpha: smooth(u / 0.14) * (1 - smooth((u - 0.88) / 0.12)),
      flash: u < 0.6 ? 0 : Math.exp(-(u - 0.6) * 14),
    };
  }
  if (mode === "done") return { hr: FLAT, lr: FLAT, alpha: 1, flash: 0.3 + 0.3 * Math.sin((t / 4) * TAU) };
  // Waiting: the bent frame drifts slowly around
  const a = (t / 11) * TAU;
  return {
    hr: { bulge: 0, angle: 0.05 + 0.012 * Math.sin(a * 0.7), dx: 22 + 4 * Math.cos(a), dy: -12 },
    lr: { bulge: 0.2 + 0.05 * Math.sin(a * 1.3), angle: -0.13 + 0.035 * Math.sin(a), dx: -26 + 9 * Math.cos(a), dy: 14 + 6 * Math.sin(a * 0.8) },
    alpha: 1,
    flash: 0,
  };
}

const SPOTS = [
  { box: [14, 42], line: "M204 78H236V96H272", hop: "M272 96H236V78H204" },
  { box: [14, 262], line: "M204 298H236V284H272", hop: "M272 284H236V298H204" },
  { box: [696, 42], line: "M696 78H664V96H628", hop: "M628 96H664V78H696" },
  { box: [696, 262], line: "M696 298H664V284H628", hop: "M628 284H664V298H696" },
];

/** A dot travels out to a counter each time it goes up. */
function Hop({ path, value }) {
  const first = useRef(value);
  if (value < first.current) first.current = value; // a new run counts from zero
  return value > first.current ? <circle key={value} r="5" fill="#fff" className="hop" style={{ offsetPath: `path("${path}")` }} /> : null;
}

/**
 * The job, drawn. Running: one bent LR frame after another is pulled straight onto the HR frame.
 * Waiting: the two drift apart. Done: they sit exactly on top of each other.
 */
export default function AlignVisual({ mode, text, callouts = [] }) {
  const hr = useRef(null);
  const lr = useRef(null);
  const glow = useRef(null);

  useLayoutEffect(() => {
    const draw = ({ hr: h, lr: l, alpha, flash }) => {
      const d = framePath(l);
      hr.current.setAttribute("d", framePath(h));
      lr.current.setAttribute("d", d);
      lr.current.setAttribute("opacity", alpha.toFixed(3));
      glow.current.setAttribute("d", d);
      glow.current.setAttribute("opacity", (0.5 * flash * alpha).toFixed(3));
    };
    const still = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (still.matches) {
      draw(mode === "running" ? { ...poseAt(mode, SECONDS_PER_FRAME * 0.25), flash: 0 } : poseAt(mode, 0));
      return;
    }
    let id;
    let last = 0;
    const t0 = performance.now();
    const tick = (now) => {
      id = requestAnimationFrame(tick);
      if (now - last < 30) return; // about 30 a second is smooth enough and leaves the computer to the job
      last = now;
      draw(poseAt(mode, Math.max(0, now - t0) / 1000));
    };
    draw(poseAt(mode, 0));
    id = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(id);
  }, [mode]);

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
        <path ref={hr} strokeWidth="1.2" opacity="0.6" />
        <path ref={glow} strokeWidth="6" />
        <path ref={lr} strokeWidth="1.7" />
      </g>
      <text x={CX} y={CY + 33} textAnchor="middle" fill="#fff" fontSize={text.length > 3 ? 92 : 108} className="dots">{text}</text>
      {callouts.slice(0, 4).map((c, i) => {
        const { box: [x, y], line, hop } = SPOTS[i];
        const [ex, ey] = [i < 2 ? 272 : 628, i % 2 ? 284 : 96];
        return (
          <g key={c.label}>
            <path d={line} fill="none" stroke="#fff" strokeWidth="1.5" strokeLinejoin="round" />
            <circle cx={ex} cy={ey} r="4.5" fill="#fff" />
            <Hop path={hop} value={c.value} />
            <rect x={x} y={y} width="190" height="72" rx="17" fill="var(--note)" />
            <text x={x + 18} y={y + 27} fontSize="14.5" fill="var(--note-label)">{c.label}</text>
            <text x={x + 18} y={y + 55} fontSize="25" fontWeight="500" fill="var(--note-value)" className="num">{c.value.toLocaleString()}</text>
          </g>
        );
      })}
    </svg>
  );
}
