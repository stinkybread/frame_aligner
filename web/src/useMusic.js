import { useEffect, useRef, useState } from "react";
import { playLounge } from "./music";

const KEY = "framealigner.music";
const SAMPLE_MS = 12000;

const remembered = () => {
  try {
    return { on: false, volume: 0.5, ...JSON.parse(localStorage.getItem(KEY)) };
  } catch {
    return { on: false, volume: 0.5 };
  }
};

/**
 * Elevator music while the queue runs, on whichever page you are, with a ding when it finishes.
 * Switching it on while nothing runs plays a short sample.
 */
export function useMusic(job) {
  const [music, setMusic] = useState(remembered);
  const [sampling, setSampling] = useState(false);
  const player = useRef(null);
  const latest = useRef(job);
  latest.current = job;
  const wasRunning = useRef(false);

  const running = job.running && ["pipeline", "align"].includes(job.job_type);
  const playing = music.on && (running || sampling);

  useEffect(() => {
    try {
      localStorage.setItem(KEY, JSON.stringify(music));
    } catch {}
    player.current?.setVolume(music.volume);
  }, [music]);

  useEffect(() => {
    if (!sampling) return;
    const id = setTimeout(() => setSampling(false), SAMPLE_MS);
    return () => clearTimeout(id);
  }, [sampling]);

  useEffect(() => {
    if (!playing) return;
    const p = playLounge(music.volume);
    player.current = p;
    return () => {
      player.current = null;
      // Only a run that got to the end earns the ding: not a sample, a stop or the off switch
      const { running: still, message, error } = latest.current;
      p.stop(wasRunning.current && !still && !error && message !== "Cancelled");
    };
  }, [playing]);
  useEffect(() => {
    wasRunning.current = running;
  }, [running]);

  return {
    ...music,
    playing,
    toggle: () => {
      setSampling(!music.on && !running);
      setMusic((m) => ({ ...m, on: !m.on }));
    },
    setVolume: (volume) => setMusic((m) => ({ ...m, volume })),
  };
}
