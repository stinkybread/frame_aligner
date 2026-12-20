import { useEffect, useRef, useState } from "react";
import { playMusic } from "./music";

const KEY = "framealigner.music.2"; // a new name, because the first version started switched off
const SAMPLE_MS = 12000;

const remembered = () => {
  try {
    return { on: true, volume: 0.4, ...JSON.parse(localStorage.getItem(KEY)) };
  } catch {
    return { on: true, volume: 0.4 };
  }
};

/**
 * Elevator music while anything is being worked on, whichever page you are on, with a ding when
 * it finishes. Switching it on or moving the volume while nothing runs plays a short sample.
 */
export function useMusic(job) {
  const [music, setMusic] = useState(remembered);
  const [sample, setSample] = useState(0); // goes up to start or extend a sample; 0 is none
  const [tune, setTune] = useState("");
  const player = useRef(null);
  const latest = useRef(job);
  latest.current = job;
  const wasRunning = useRef(false);

  const running = job.running;
  const playing = music.on && (running || sample > 0);

  useEffect(() => {
    try {
      localStorage.setItem(KEY, JSON.stringify(music));
    } catch {}
    player.current?.setVolume(music.volume);
  }, [music]);

  useEffect(() => {
    if (!sample) return;
    const id = setTimeout(() => setSample(0), SAMPLE_MS);
    return () => clearTimeout(id);
  }, [sample]);

  useEffect(() => {
    if (!playing) return;
    const p = playMusic(music.volume, setTune);
    player.current = p;
    return () => {
      player.current = null;
      setTune("");
      // Only a job that got to the end earns the ding: not a sample, a stop or the off switch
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
    tune,
    toggle: () => {
      setSample(!music.on && !running ? Date.now() : 0);
      setMusic((m) => ({ ...m, on: !m.on }));
    },
    setVolume: (volume) => {
      if (!running) setSample(Date.now());
      setMusic({ on: true, volume });
    },
  };
}
