import React from "react";

/** Two frame corners sharing one registration point: small LR inside large HR. */
export default function Logo() {
  return (
    <svg viewBox="0 0 64 64" aria-hidden="true">
      <rect width="64" height="64" rx="17" fill="var(--accent)" />
      <path
        d="M17 47V21a4 4 0 0 1 4-4h26M31 47V35a4 4 0 0 1 4-4h12"
        fill="none"
        stroke="var(--mark)"
        strokeWidth="6"
        strokeLinecap="round"
      />
    </svg>
  );
}
