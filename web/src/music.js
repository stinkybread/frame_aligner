/**
 * Elevator music for long runs: a small bossa nova band, played note by note in the browser.
 * The tune is FrameAligner's own, so there is no audio file and nothing to download.
 */

const EIGHTH = 60 / 124 / 2;
const BAR = EIGHTH * 8;
const hz = (midi) => 440 * 2 ** ((midi - 69) / 12);

// name: [bass note, the fifth it walks to, electric piano voicing]
const CHORDS = {
  Fmaj9: [41, 48, [57, 60, 64, 67]],
  Dm9: [38, 45, [53, 57, 60, 64]],
  Gm9: [43, 38, [53, 57, 58, 62]],
  C13: [36, 43, [52, 57, 58, 62]],
  Am7: [45, 40, [55, 57, 60, 64]],
  D7b9: [38, 45, [54, 57, 60, 63]],
  Bbmaj9: [46, 41, [57, 60, 62, 65]],
  Bbm9: [46, 41, [56, 60, 61, 65]],
  D9: [38, 45, [54, 57, 60, 64]],
  G13: [43, 38, [53, 57, 59, 64]],
};

// Each bar: chord, then melody notes as [eighth it starts on, length in eighths, note]
const A = [
  ["Fmaj9", [[0, 3, 76], [3, 1, 72], [4, 2, 74], [6, 2, 76]]],
  ["Dm9", [[0, 3, 77], [3, 5, 76]]],
  ["Gm9", [[0, 3, 74], [3, 1, 70], [4, 2, 72], [6, 2, 74]]],
  ["C13", [[0, 3, 76], [3, 5, 74]]],
  ["Am7", [[1, 1, 72], [2, 1, 74], [3, 1, 76], [4, 2, 79], [6, 2, 76]]],
  ["D7b9", [[0, 3, 78], [3, 3, 75], [6, 2, 72]]],
  ["Gm9", [[0, 3, 74], [3, 1, 70], [4, 2, 69], [6, 2, 70]]],
  ["C13", [[0, 5, 69]]],
];
const B = [
  ["Bbmaj9", [[0, 3, 77], [3, 1, 74], [4, 2, 77], [6, 2, 81]]],
  ["Bbm9", [[0, 5, 80], [5, 1, 77], [6, 2, 73]]],
  ["Am7", [[0, 3, 76], [3, 1, 72], [4, 2, 76], [6, 2, 79]]],
  ["D9", [[0, 5, 78], [5, 1, 76], [6, 2, 72]]],
  ["G13", [[0, 3, 76], [3, 1, 71], [4, 2, 74], [6, 2, 76]]],
  ["G13", [[0, 6, 77]]],
  ["Gm9", [[0, 3, 74], [3, 1, 72], [4, 2, 70], [6, 2, 69]]],
  ["C13", [[0, 3, 67], [3, 1, 70], [4, 3, 74]]],
];
const TUNE = [...A, ...A, ...B, ...A];
const CLAVE = [[0, 3, 6], [2, 5]]; // the two-bar bossa nova pattern

function noise(ctx, seconds) {
  const buf = ctx.createBuffer(1, Math.ceil(ctx.sampleRate * seconds), ctx.sampleRate);
  const d = buf.getChannelData(0);
  for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
  return buf;
}

/** The instruments. Exported so a test can render them to a file. */
export function makeBand(ctx, out) {
  const warm = new BiquadFilterNode(ctx, { type: "lowpass", frequency: 6500, Q: 0.3 });
  const rumble = new BiquadFilterNode(ctx, { type: "highpass", frequency: 48 });
  warm.connect(rumble).connect(out);

  // A small carpeted lobby
  const room = ctx.createBuffer(2, ctx.sampleRate * 1.6, ctx.sampleRate);
  for (let c = 0; c < 2; c++) {
    const d = room.getChannelData(c);
    for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / d.length) ** 3.2;
  }
  const hall = new ConvolverNode(ctx, { buffer: room });
  const dull = new BiquadFilterNode(ctx, { type: "lowpass", frequency: 3200 });
  hall.connect(dull).connect(new GainNode(ctx, { gain: 0.5 })).connect(warm);

  const hiss = noise(ctx, 1);
  const bus = (pan, send) => {
    const p = new StereoPannerNode(ctx, { pan });
    p.connect(warm);
    p.connect(new GainNode(ctx, { gain: send })).connect(hall);
    return p;
  };
  const keys = bus(-0.25, 0.22);
  const lead = bus(0.18, 0.38);
  const low = bus(0, 0.03);
  const perc = bus(0.3, 0.12);

  /** A gain that rises to `peak`, then dies away over `decay` seconds. */
  const env = (t, peak, attack, decay, to) => {
    const g = new GainNode(ctx, { gain: 0 });
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(peak, t + attack);
    g.gain.setTargetAtTime(0, t + attack, decay / 4);
    g.connect(to);
    return g;
  };
  const osc = (t, end, type, frequency, to) => {
    const o = new OscillatorNode(ctx, { type, frequency });
    o.connect(to);
    o.start(t);
    o.stop(end);
    return o;
  };
  const tap = (t, peak, decay, filter, to) => {
    const s = new AudioBufferSourceNode(ctx, { buffer: hiss });
    s.connect(new BiquadFilterNode(ctx, filter)).connect(env(t, peak, 0.002, decay, to));
    s.start(t, Math.random() * 0.8);
    s.stop(t + decay + 0.1);
  };

  const piano = (t, note, vel, len) => {
    const f = hz(note);
    const end = t + len + 0.9;
    const g = env(t, vel, 0.006, 1.5, keys);
    g.gain.setTargetAtTime(0, t + len, 0.07);
    const body = osc(t, end, "sine", f, g);
    osc(t, end, "sine", f, env(t, f * 1.1, 0.002, 0.9, body.frequency)); // softly struck tine
    osc(t, t + 0.3, "sine", f * 4, env(t, vel * 0.1, 0.002, 0.25, g));
  };
  const vibes = (t, note, vel, len) => {
    const f = hz(note);
    const end = t + len + 1.6;
    const wave = new GainNode(ctx, { gain: 1 });
    wave.connect(lead);
    const g = env(t, vel, 0.004, 2.4, wave);
    g.gain.setTargetAtTime(0, t + len + 0.25, 0.2);
    osc(t, end, "sine", f, g);
    osc(t, t + 0.6, "sine", f * 4, env(t, vel * 0.16, 0.002, 0.45, g));
    const motor = new GainNode(ctx, { gain: 0.14 });
    motor.connect(wave.gain);
    osc(t, end, "sine", 5.2, motor);
  };
  const flute = (t, note, vel, len) => {
    const f = hz(note);
    const end = t + len + 0.35;
    const g = new GainNode(ctx, { gain: 0 });
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(vel, t + 0.07);
    g.gain.setTargetAtTime(vel * 0.75, t + 0.07, 0.25);
    g.gain.setTargetAtTime(0, t + len * 0.92, 0.06);
    g.connect(lead);
    const soft = new BiquadFilterNode(ctx, { type: "lowpass", frequency: f * 2.2 });
    soft.connect(g);
    const tone = osc(t, end, "triangle", f, soft);
    const vib = new GainNode(ctx, { gain: 0 });
    vib.gain.setValueAtTime(0, t + 0.15);
    vib.gain.linearRampToValueAtTime(f * 0.006, t + 0.5);
    osc(t, end, "sine", 4.8, vib);
    vib.connect(tone.frequency);
  };
  const bass = (t, note, vel, len) => {
    const f = hz(note);
    const g = env(t, vel, 0.012, 1.3, low);
    g.gain.setTargetAtTime(0, t + len * 0.9, 0.04);
    osc(t, t + len + 0.4, "sine", f, g);
    const t2 = new BiquadFilterNode(ctx, { type: "lowpass", frequency: 700 });
    t2.connect(g);
    osc(t, t + len + 0.4, "triangle", f, t2);
  };

  // People are never exactly on time
  const human = (x) => x + (Math.random() - 0.4) * 0.012;
  const loud = (v) => v * (0.88 + Math.random() * 0.24);

  const playBar = (n, t0) => {
    const at = (eighth) => human(t0 + eighth * EIGHTH);
    const bar = n % TUNE.length;
    const chorus = Math.floor(n / TUNE.length);
    const [name, melody] = TUNE[bar];
    const [root, fifth, voicing] = CHORDS[name];

    bass(at(0), root, loud(0.11), EIGHTH * 2.8);
    bass(at(3), fifth, loud(0.075), EIGHTH * 0.9);
    bass(at(4), fifth, loud(0.1), EIGHTH * 2.8);
    if (Math.random() < 0.6) bass(at(7), root, loud(0.07), EIGHTH * 0.8);

    CLAVE[n % 2].forEach((e, i) => {
      const t = at(e);
      voicing.forEach((note, k) => piano(t + k * 0.004, note, loud(0.075), EIGHTH * (i % 2 ? 1 : 1.9)));
    });

    for (let e = 0; e < 8; e++) tap(at(e), loud(e % 2 ? 0.07 : 0.12), 0.07, { type: "highpass", frequency: 6000 }, perc);
    CLAVE[(n + 1) % 2].forEach((e) => tap(at(e), loud(0.45), 0.05, { type: "bandpass", frequency: 1900, Q: 5 }, perc));

    // First time through the tune is on vibraphone, then flute, then the vibraphone rests and improvises
    const voice = chorus % 3 === 1 ? flute : vibes;
    const level = voice === flute ? 0.15 : 0.2;
    if (chorus % 3 === 2) {
      const tones = [...voicing.map((x) => x + 12), voicing[1] + 24].filter((x) => x >= 69 && x <= 84);
      let k = Math.floor(Math.random() * tones.length);
      [0, 3, 4, 6].forEach((e) => {
        if (Math.random() < 0.38) return;
        k = Math.max(0, Math.min(tones.length - 1, k + (Math.random() < 0.5 ? -1 : 1)));
        voice(at(e), tones[k], loud(level * 0.85), EIGHTH * 1.6);
      });
    } else {
      melody.forEach(([e, len, note]) => voice(at(e), note, loud(level), EIGHTH * len * 0.95));
    }
  };

  /** Ding dong: the doors are opening. */
  const ding = (t) => [[0, 88], [0.42, 84]].forEach(([dt, note]) => {
    const f = hz(note);
    [[1, 0.2, 2.6], [2.76, 0.05, 1.1], [5.4, 0.02, 0.4]].forEach(([r, v, d]) => osc(t + dt, t + dt + d + 0.2, "sine", f * r, env(t + dt, v, 0.003, d, lead)));
  });

  return { playBar, ding };
}

const PIECE = 2; // bars
const LEAD = 0.05; // room for a note played slightly early
const TAIL = 2.4; // room for the last notes to ring out
const RATE = 32000;

/**
 * Two bars as a finished clip. Playing clips costs next to nothing, while a live band of this size
 * would take a fifth of a processor core away from the job it's meant to accompany.
 */
export function record(bar) {
  const ctx = new OfflineAudioContext(2, Math.ceil((LEAD + PIECE * BAR + TAIL) * RATE), RATE);
  const band = makeBand(ctx, ctx.destination);
  for (let i = 0; i < PIECE; i++) band.playBar(bar + i, LEAD + i * BAR);
  return ctx.startRendering();
}

/** Start playing. Returns `stop(withDing)`, which fades out. */
export function playLounge(volume) {
  const ctx = new AudioContext({ latencyHint: "playback" });
  const loudness = (v) => v * v * 1.6; // even steps to the ear
  const master = new GainNode(ctx, { gain: loudness(volume) });
  const fade = new GainNode(ctx, { gain: 1 });
  fade.connect(master).connect(ctx.destination);
  const glue = new DynamicsCompressorNode(ctx, { threshold: -18, ratio: 3, attack: 0.01, release: 0.2 });
  glue.connect(fade);

  // After a refresh the browser stays silent until the page is clicked
  const wake = () => ctx.resume();
  const events = ["pointerdown", "keydown"];
  events.forEach((e) => window.addEventListener(e, wake));

  let bar = 0;
  let next = 0;
  let busy = false;
  const ahead = async () => {
    if (busy || next > ctx.currentTime + 6) return; // far enough ahead for a tab in the background
    busy = true;
    const buffer = await record(bar);
    busy = false;
    if (ctx.state === "closed") return;
    next = Math.max(next, ctx.currentTime + 0.1); // also after the computer has been asleep
    const clip = new AudioBufferSourceNode(ctx, { buffer });
    clip.connect(glue);
    clip.start(next);
    bar += PIECE;
    next += PIECE * BAR;
    ahead();
  };
  ahead();
  const timer = setInterval(ahead, 1000);

  return {
    stop: (withDing = false) => {
      clearInterval(timer);
      events.forEach((e) => window.removeEventListener(e, wake));
      const t = ctx.currentTime;
      fade.gain.setTargetAtTime(0, t, withDing ? 0.5 : 0.15);
      if (withDing) makeBand(ctx, master).ding(t + 0.9);
      setTimeout(() => ctx.close(), withDing ? 5000 : 1000);
    },
  };
}

/** The two-note ding on its own, for alerts. Silent until the page has been clicked once since it opened. */
export function chime(volume = 0.5) {
  try {
    const ctx = new AudioContext();
    const master = new GainNode(ctx, { gain: volume * volume * 1.6 });
    master.connect(ctx.destination);
    makeBand(ctx, master).ding(ctx.currentTime + 0.05);
    setTimeout(() => ctx.close(), 4000);
  } catch {}
}
