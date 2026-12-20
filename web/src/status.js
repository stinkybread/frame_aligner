/** One place that decides what a video's status reads as, on every screen. */
export function syncStatus(pair, job, syncMap) {
  const live = job.pairs?.[pair.id];
  if (job.running && live?.state === "syncing") return { tone: "warn", text: "Syncing" };
  const sol = syncMap[pair.id]?.solution;
  if (sol?.ok) return { tone: "ok", text: `Synced, ${Math.round((sol.time_map?.confidence || 0) * 100)}%`, ok: true };
  if (live?.state === "failed") return { tone: "err", text: "Failed", error: live.error };
  if (sol) return { tone: "err", text: "Failed", error: sol.messages?.[sol.messages.length - 1] };
  return { tone: "", text: "Not synced" };
}

export function runStatus(pair, job, inRun) {
  const live = inRun ? job.pairs?.[pair.id] : null;
  switch (live?.state) {
    case "syncing": return { tone: "warn", text: "Syncing", now: true };
    case "aligning": return job.running ? { tone: "warn", text: "Aligning", now: true } : { tone: "", text: "Stopped" };
    case "synced": return { tone: "", text: job.running ? "Synced, waiting" : "Synced" };
    case "failed": return { tone: "err", text: "Failed", error: live.error };
    case "done": return { tone: "ok", text: "Done", done: true };
    default: return { tone: "", text: job.running && inRun ? "Waiting" : "Ready" };
  }
}

/** What the running job is doing, without repeating counts shown elsewhere. */
export function runMessage(job) {
  const full = job.job_type === "pipeline";
  const step = (n) => (full ? `Step ${n} of 3: ` : "");
  const say = (n, text) => `${step(n)}${text}`.replace(/^./, (c) => c.toUpperCase());
  if (job.stage === "sync") return say(1, "matching the LR and HR timelines");
  if (job.stage === "measure") return say(2, "checking whether LR is stretched anywhere");
  if (job.stage === "process") return say(2, "aligning frames and checking each one");
  if (job.stage === "export") return say(3, job.message.replace(/^Step 3\/3 - /, "").replace(/^./, (c) => c.toLowerCase()));
  return job.message;
}

export function totals(job) {
  const sum = { kept: 0, quarantined: 0, align_failed: 0, dropped: 0 };
  Object.values(job.pairs || {}).forEach(({ counts = {}, sampling = {} }) => {
    sum.kept += counts.kept || 0;
    sum.quarantined += counts.quarantined || 0;
    sum.align_failed += counts.align_failed || 0;
    sum.dropped += (sampling.live_blend_rejected || 0) + (sampling.dropped_duplicate || 0) + (sampling.dropped_low_info || 0);
  });
  return sum;
}
