import { apiJson } from "./api";

/** "1 h 40 min", "12 min", "less than a minute" */
export function fmtLeft(sec) {
  if (sec == null) return "";
  const m = Math.round(sec / 60);
  if (m < 1) return "less than a minute";
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
}

export const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

/** Seconds since the server sent `snap`, by this device's own clock, so a phone with a wrong clock still counts right. */
export const since = (snap, now = Date.now() / 1000) => Math.max(0, now - (snap.received ?? snap.now));

/** Seconds left from the server's estimate, counted down between its updates. */
export function secondsLeft(value, snap) {
  if (value == null || !snap) return null;
  return Math.max(0, value - since(snap));
}

/** "About 1 h 40 min left, done around 3:25 pm" */
export function leftText(sec, { partial = false } = {}) {
  if (sec == null) return "";
  const done = clock(Date.now() / 1000 + sec);
  return sec < 45 ? "Almost done" : `${partial ? "At least" : "About"} ${fmtLeft(sec)} left, done around ${done}`;
}

export const queueApi = {
  remove: (id) => apiJson("/api/queue/remove", { method: "POST", body: JSON.stringify({ id }) }),
  move: (id, to) => apiJson("/api/queue/move", { method: "POST", body: JSON.stringify({ id, to }) }),
  start: () => apiJson("/api/queue/start", { method: "POST" }),
  clearFinished: () => apiJson("/api/queue/clear-finished", { method: "POST" }),
  carryOn: () => apiJson("/api/queue/carry-on", { method: "POST" }),
  dropInterrupted: () => apiJson("/api/queue/drop-interrupted", { method: "POST" }),
  alerts: (on) => apiJson("/api/queue/alerts", { method: "POST", body: JSON.stringify({ on }) }),
  testAlert: () => apiJson("/api/queue/test-alert", { method: "POST" }),
  shutdown: (on) => apiJson("/api/queue/shutdown", { method: "POST", body: JSON.stringify({ on }) }),
  cancelShutdown: () => apiJson("/api/shutdown/cancel", { method: "POST" }),
  pause: () => apiJson("/api/jobs/pause", { method: "POST" }),
  resume: () => apiJson("/api/jobs/resume", { method: "POST" }),
};
