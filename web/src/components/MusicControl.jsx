import React from "react";
import { Music } from "lucide-react";

/** One icon that switches the elevator music on or off, and a volume that is always there. */
export default function MusicControl({ on, playing, tune, volume, toggle, setVolume }) {
  const now = playing && tune ? `Playing: ${tune}` : on ? "Elevator music is on. It plays while something runs" : "Elevator music is off";
  return (
    <div className={`music ${on ? "" : "off"} ${playing ? "playing" : ""}`} title={now}>
      <button className="btn icon" role="switch" aria-checked={on} aria-label="Elevator music" onClick={toggle}>
        <span className="note"><Music size={17} />{!on && <i />}</span>
      </button>
      <input type="range" aria-label="Music volume" min={0.05} max={1} step={0.05} value={volume} onChange={(e) => setVolume(Number(e.target.value))} />
    </div>
  );
}
