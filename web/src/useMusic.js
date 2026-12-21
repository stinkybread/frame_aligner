import { useEffect, useState } from "react";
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

/**
 * Elevator & ambient lounge music while anything is being worked on, whichever page you are on.
 * Picks a random track per run and keeps playing through handovers between queued jobs.
 * The ding at the end is the alert's (see App), so it also sounds when the music is off.
 */
export function useMusic(job) {
  const [on, setOn] = useState(remembered);
  const [playing, setPlaying] = useState(false);
  const [trackName, setTrackName] = useState("");
  const running = job.running;

  useEffect(() => {
    if (on && running) return setPlaying(true);
    if (!on) return setPlaying(false);
    const id = setTimeout(() => setPlaying(false), 2000); // the next job in the queue starts within this
    return () => clearTimeout(id);
  }, [on, running]);

  useEffect(() => {
    if (!playing) {
      setTrackName("");
      return;
    }
    const p = playLounge(VOLUME);
    setTrackName(p.track?.name || "");
    return () => p.stop(false);
  }, [playing]);

  useEffect(() => {
    try {
      localStorage.setItem(KEY, JSON.stringify({ on }));
    } catch {}
  }, [on]);

  return { on, trackName, toggle: () => setOn((v) => !v) };
}
