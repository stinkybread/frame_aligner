import { useEffect, useRef, useState } from "react";
import { playLounge } from "./music";

const KEY = "framealigner.music.2"; // a new name, because the first version started switched off
const VOLUME = 0.5;

const remembered = () => {
  try {
    return JSON.parse(localStorage.getItem(KEY))?.on ?? true;
  } catch {
    return true;
  }
};

/** Elevator music while anything is being worked on, whichever page you are on, with a ding when it finishes. */
export function useMusic(job) {
  const [on, setOn] = useState(remembered);
  const latest = useRef(job);
  latest.current = job;
  const wasRunning = useRef(false);

  const running = job.running;
  const playing = on && running;

  useEffect(() => {
    try {
      localStorage.setItem(KEY, JSON.stringify({ on }));
    } catch {}
  }, [on]);

  useEffect(() => {
    if (!playing) return;
    const p = playLounge(VOLUME);
    return () => {
      // Only a job that got to the end earns the ding, not a stop or the off switch
      const { running: still, message, error } = latest.current;
      p.stop(wasRunning.current && !still && !error && message !== "Cancelled");
    };
  }, [playing]);
  useEffect(() => {
    wasRunning.current = running;
  }, [running]);

  return { on, toggle: () => setOn(!on) };
}
