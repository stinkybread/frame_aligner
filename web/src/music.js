/**
 * Elevator & ambient lounge music for long runs: eight soothing original lounge pieces
 * played note by note in the browser via Web Audio API + OfflineAudioContext.
 * Zero audio files, zero downloads, negligible CPU during alignment.
 */

const hz = (midi) => 440 * 2 ** ((midi - 69) / 12);

// Shared warm jazz/lounge chord dictionary: [bass root, fifth, 4-note Rhodes voicing]
const CHORDS = {
  // F major (Lobby Bossa)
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

  // Eb major / Bb major
  Ebmaj9: [39, 46, [55, 58, 62, 65]],
  Cm9: [36, 43, [55, 58, 62, 63]],
  Fm9: [41, 48, [56, 60, 63, 67]],
  Bb13: [46, 41, [56, 60, 62, 67]],
  Gm7: [43, 38, [53, 58, 62, 65]],
  C9: [36, 43, [52, 58, 62, 67]],
  Abmaj9: [44, 39, [55, 58, 60, 63]],
  Abm9: [44, 39, [54, 58, 59, 63]],
  F13: [41, 48, [57, 62, 63, 67]],
  Dm7: [38, 45, [53, 57, 60, 65]],

  // C major / A minor
  Cmaj9: [36, 43, [52, 55, 59, 62]],
  Am9: [45, 40, [55, 59, 60, 64]],
  Em7: [40, 47, [55, 59, 62, 64]],
  A9: [45, 40, [55, 59, 61, 64]],

  // D major / G major
  Dmaj9: [38, 45, [54, 57, 61, 64]],
  Bm9: [47, 42, [54, 57, 61, 62]],
  Em9: [40, 47, [55, 59, 62, 66]],
  A13: [45, 40, [55, 59, 61, 66]],
  Fsm7: [42, 37, [52, 57, 61, 64]],
  B9: [47, 42, [57, 61, 63, 66]],
  Gmaj9: [43, 38, [54, 57, 59, 62]],
  E9: [40, 47, [56, 59, 62, 66]],
  D13: [38, 45, [54, 59, 60, 64]],
  Bm7: [47, 42, [54, 57, 62, 66]],

  // Db major (Tokyo Hotel Lobby)
  Dbmaj9: [37, 44, [53, 56, 60, 63]],
  Ebm9: [39, 46, [54, 58, 61, 65]],
  Ab13: [44, 39, [54, 58, 60, 65]],
  Fm7: [41, 48, [56, 60, 63, 68]],
  Bb9: [46, 41, [56, 60, 62, 65]],
  Gbmaj9: [42, 37, [53, 56, 58, 61]],
  Gbm9: [42, 37, [52, 56, 57, 61]],
};

// ----------------------------------------------------------------------------
// EIGHT SOOTHING LOUNGE COMPOSITIONS (all AABA or 16/32-bar diatonic/jazz forms)
// ----------------------------------------------------------------------------

// 1. Original Lobby Bossa (F major, 124 BPM, 4/4)
const BOSSA_A = [
  ["Fmaj9", [[0, 3, 76], [3, 1, 72], [4, 2, 74], [6, 2, 76]]],
  ["Dm9", [[0, 3, 77], [3, 5, 76]]],
  ["Gm9", [[0, 3, 74], [3, 1, 70], [4, 2, 72], [6, 2, 74]]],
  ["C13", [[0, 3, 76], [3, 5, 74]]],
  ["Am7", [[1, 1, 72], [2, 1, 74], [3, 1, 76], [4, 2, 79], [6, 2, 76]]],
  ["D7b9", [[0, 3, 78], [3, 3, 75], [6, 2, 72]]],
  ["Gm9", [[0, 3, 74], [3, 1, 70], [4, 2, 69], [6, 2, 70]]],
  ["C13", [[0, 5, 69]]],
];
const BOSSA_B = [
  ["Bbmaj9", [[0, 3, 77], [3, 1, 74], [4, 2, 77], [6, 2, 81]]],
  ["Bbm9", [[0, 5, 80], [5, 1, 77], [6, 2, 73]]],
  ["Am7", [[0, 3, 76], [3, 1, 72], [4, 2, 76], [6, 2, 79]]],
  ["D9", [[0, 5, 78], [5, 1, 76], [6, 2, 72]]],
  ["G13", [[0, 3, 76], [3, 1, 71], [4, 2, 74], [6, 2, 76]]],
  ["G13", [[0, 6, 77]]],
  ["Gm9", [[0, 3, 74], [3, 1, 72], [4, 2, 70], [6, 2, 69]]],
  ["C13", [[0, 3, 67], [3, 1, 70], [4, 3, 74]]],
];

// 2. Midnight Rhodes (Eb major, 86 BPM, slow dreamy ballad)
const MIDNIGHT_A = [
  ["Ebmaj9", [[0, 4, 74], [4, 2, 70], [6, 2, 72]]],
  ["Cm9", [[0, 5, 75], [6, 2, 74]]],
  ["Fm9", [[0, 4, 72], [4, 2, 75], [6, 2, 79]]],
  ["Bb13", [[0, 6, 77]]],
  ["Gm7", [[0, 3, 74], [4, 2, 77], [6, 2, 74]]],
  ["C9", [[0, 5, 76], [6, 2, 74]]],
  ["Fm9", [[0, 4, 72], [4, 2, 70], [6, 2, 68]]],
  ["Bb13", [[0, 6, 70]]],
];
const MIDNIGHT_B = [
  ["Abmaj9", [[0, 4, 75], [4, 2, 79], [6, 2, 77]]],
  ["Abm9", [[0, 6, 75]]],
  ["Gm7", [[0, 4, 74], [4, 2, 77], [6, 2, 74]]],
  ["C9", [[0, 6, 72]]],
  ["Fm9", [[0, 3, 72], [4, 2, 75], [6, 2, 77]]],
  ["Bb13", [[0, 4, 74], [4, 4, 70]]],
  ["Ebmaj9", [[0, 6, 74]]],
  ["Bb13", [[0, 5, 72]]],
];

// 3. Skyline Jazz Waltz (C major, 108 BPM, 3/4 = 6 eighths per bar)
const WALTZ_A = [
  ["Cmaj9", [[0, 3, 76], [3, 1, 74], [4, 2, 72]]],
  ["Am9", [[0, 4, 71], [4, 2, 72]]],
  ["Dm9", [[0, 3, 74], [3, 1, 72], [4, 2, 76]]],
  ["G13", [[0, 5, 74]]],
  ["Em7", [[0, 3, 76], [3, 1, 79], [4, 2, 76]]],
  ["A9", [[0, 4, 73], [4, 2, 76]]],
  ["Dm9", [[0, 3, 74], [3, 1, 72], [4, 2, 69]]],
  ["G13", [[0, 5, 71]]],
];
const WALTZ_B = [
  ["Fmaj9", [[0, 3, 76], [3, 1, 79], [4, 2, 81]]],
  ["Fm9", [[0, 4, 79], [4, 2, 75]]],
  ["Em7", [[0, 3, 76], [3, 1, 74], [4, 2, 71]]],
  ["A9", [[0, 5, 73]]],
  ["Dm9", [[0, 3, 74], [3, 1, 76], [4, 2, 77]]],
  ["G13", [[0, 4, 76], [4, 2, 74]]],
  ["Cmaj9", [[0, 5, 72]]],
  ["G13", [[0, 4, 71]]],
];

// 4. Sunset Ipanema (D major, 114 BPM, warm nylon bossa)
const SUNSET_A = [
  ["Dmaj9", [[0, 3, 78], [3, 1, 76], [4, 2, 73], [6, 2, 74]]],
  ["Bm9", [[0, 5, 76], [6, 2, 73]]],
  ["Em9", [[0, 3, 74], [3, 1, 71], [4, 2, 74], [6, 2, 78]]],
  ["A13", [[0, 6, 76]]],
  ["Fsm7", [[0, 3, 73], [3, 1, 76], [4, 2, 78], [6, 2, 76]]],
  ["B9", [[0, 5, 75], [6, 2, 73]]],
  ["Em9", [[0, 3, 74], [3, 1, 71], [4, 2, 73], [6, 2, 74]]],
  ["A13", [[0, 5, 73]]],
];
const SUNSET_B = [
  ["Gmaj9", [[0, 3, 78], [3, 1, 76], [4, 2, 74], [6, 2, 78]]],
  ["Gm9", [[0, 5, 77], [6, 2, 74]]],
  ["Fsm7", [[0, 3, 76], [3, 1, 73], [4, 2, 76], [6, 2, 78]]],
  ["B9", [[0, 6, 75]]],
  ["E9", [[0, 3, 76], [3, 1, 74], [4, 2, 71], [6, 2, 74]]],
  ["A13", [[0, 5, 73]]],
  ["Dmaj9", [[0, 6, 74]]],
  ["A13", [[0, 4, 76]]],
];

// 5. Rainy Window (A minor / Dorian chill lounge, 82 BPM)
const RAINY_A = [
  ["Am9", [[0, 4, 76], [4, 2, 74], [6, 2, 72]]],
  ["Dm9", [[0, 5, 74], [6, 2, 72]]],
  ["G13", [[0, 4, 71], [4, 2, 74], [6, 2, 76]]],
  ["Cmaj9", [[0, 6, 74]]],
  ["Fmaj9", [[0, 4, 76], [4, 2, 72], [6, 2, 74]]],
  ["Dm9", [[0, 5, 72], [6, 2, 69]]],
  ["Em7", [[0, 4, 71], [4, 4, 74]]],
  ["Am9", [[0, 6, 72]]],
];
const RAINY_B = [
  ["Dm9", [[0, 4, 77], [4, 2, 76], [6, 2, 74]]],
  ["G13", [[0, 5, 76], [6, 2, 74]]],
  ["Cmaj9", [[0, 4, 72], [4, 2, 74], [6, 2, 76]]],
  ["Fmaj9", [[0, 6, 76]]],
  ["Dm9", [[0, 4, 74], [4, 2, 72], [6, 2, 69]]],
  ["Em7", [[0, 5, 71], [6, 2, 74]]],
  ["Am9", [[0, 6, 72]]],
  ["Em7", [[0, 5, 71]]],
];

// 6. Cloud Drift (Bb major, 78 BPM, minimalist ambient pad & arpeggios)
const CLOUD_A = [
  ["Bbmaj9", [[0, 4, 74], [5, 3, 77]]],
  ["Gm9", [[0, 4, 74], [5, 3, 72]]],
  ["Ebmaj9", [[0, 5, 74], [6, 2, 70]]],
  ["F13", [[0, 6, 72]]],
  ["Dm7", [[0, 4, 77], [5, 3, 74]]],
  ["Gm9", [[0, 5, 72], [6, 2, 74]]],
  ["Cm9", [[0, 4, 75], [5, 3, 74]]],
  ["F13", [[0, 6, 72]]],
];
const CLOUD_B = [
  ["Ebmaj9", [[0, 4, 79], [5, 3, 77]]],
  ["F13", [[0, 5, 74], [6, 2, 72]]],
  ["Dm7", [[0, 4, 77], [5, 3, 74]]],
  ["Gm9", [[0, 6, 72]]],
  ["Cm9", [[0, 4, 74], [5, 3, 75]]],
  ["F13", [[0, 5, 72], [6, 2, 74]]],
  ["Bbmaj9", [[0, 7, 74]]],
  ["F13", [[0, 5, 72]]],
];

// 7. Velvet Cocktail (G major, 102 BPM, smooth cocktail-bar lounge)
const VELVET_A = [
  ["Gmaj9", [[0, 3, 74], [3, 1, 71], [4, 2, 74], [6, 2, 78]]],
  ["Em9", [[0, 5, 76], [6, 2, 74]]],
  ["Am9", [[0, 3, 72], [3, 1, 71], [4, 2, 72], [6, 2, 76]]],
  ["D13", [[0, 6, 74]]],
  ["Bm7", [[0, 3, 74], [3, 1, 78], [4, 2, 76], [6, 2, 74]]],
  ["E9", [[0, 5, 76], [6, 2, 74]]],
  ["Am9", [[0, 3, 72], [3, 1, 69], [4, 2, 71], [6, 2, 72]]],
  ["D13", [[0, 5, 71]]],
];
const VELVET_B = [
  ["Cmaj9", [[0, 3, 76], [3, 1, 74], [4, 2, 76], [6, 2, 79]]],
  ["Cm9", [[0, 5, 75], [6, 2, 74]]],
  ["Bm7", [[0, 3, 74], [3, 1, 71], [4, 2, 74], [6, 2, 78]]],
  ["E9", [[0, 6, 76]]],
  ["Am9", [[0, 3, 72], [3, 1, 74], [4, 2, 76], [6, 2, 74]]],
  ["D13", [[0, 5, 72]]],
  ["Gmaj9", [[0, 6, 71]]],
  ["D13", [[0, 4, 74]]],
];

// 8. Tokyo Hotel Lobby (Db major, 92 BPM, dreamy 80s lounge Rhodes & flute)
const TOKYO_A = [
  ["Dbmaj9", [[0, 3, 77], [3, 1, 75], [4, 2, 72], [6, 2, 73]]],
  ["Bbm9", [[0, 5, 75], [6, 2, 72]]],
  ["Ebm9", [[0, 3, 73], [3, 1, 70], [4, 2, 73], [6, 2, 77]]],
  ["Ab13", [[0, 6, 75]]],
  ["Fm7", [[0, 3, 75], [3, 1, 77], [4, 2, 80], [6, 2, 77]]],
  ["Bb9", [[0, 5, 74], [6, 2, 72]]],
  ["Ebm9", [[0, 3, 73], [3, 1, 70], [4, 2, 72], [6, 2, 73]]],
  ["Ab13", [[0, 5, 72]]],
];
const TOKYO_B = [
  ["Gbmaj9", [[0, 3, 77], [3, 1, 75], [4, 2, 73], [6, 2, 77]]],
  ["Gbm9", [[0, 5, 76], [6, 2, 73]]],
  ["Fm7", [[0, 3, 75], [3, 1, 72], [4, 2, 75], [6, 2, 77]]],
  ["Bb9", [[0, 6, 74]]],
  ["Ebm9", [[0, 3, 73], [3, 1, 75], [4, 2, 77], [6, 2, 75]]],
  ["Ab13", [[0, 5, 73]]],
  ["Dbmaj9", [[0, 6, 72]]],
  ["Ab13", [[0, 4, 75]]],
];

export const TRACKS = [
  { id: "lobby_bossa", name: "Lobby Bossa", bpm: 124, steps: 8, style: "bossa", tune: [...BOSSA_A, ...BOSSA_A, ...BOSSA_B, ...BOSSA_A] },
  { id: "midnight_rhodes", name: "Midnight Rhodes", bpm: 86, steps: 8, style: "ballad", tune: [...MIDNIGHT_A, ...MIDNIGHT_A, ...MIDNIGHT_B, ...MIDNIGHT_A] },
  { id: "skyline_waltz", name: "Skyline Jazz Waltz", bpm: 108, steps: 6, style: "waltz", tune: [...WALTZ_A, ...WALTZ_A, ...WALTZ_B, ...WALTZ_A] },
  { id: "sunset_bossa", name: "Sunset Ipanema", bpm: 114, steps: 8, style: "nylon_bossa", tune: [...SUNSET_A, ...SUNSET_A, ...SUNSET_B, ...SUNSET_A] },
  { id: "rainy_lounge", name: "Rainy Window", bpm: 82, steps: 8, style: "chill", tune: [...RAINY_A, ...RAINY_A, ...RAINY_B, ...RAINY_A] },
  { id: "cloud_drift", name: "Cloud Drift", bpm: 78, steps: 8, style: "ambient", tune: [...CLOUD_A, ...CLOUD_A, ...CLOUD_B, ...CLOUD_A] },
  { id: "velvet_swing", name: "Velvet Cocktail", bpm: 102, steps: 8, style: "cocktail", tune: [...VELVET_A, ...VELVET_A, ...VELVET_B, ...VELVET_A] },
  { id: "tokyo_night", name: "Tokyo Hotel Lobby", bpm: 92, steps: 8, style: "ballad", tune: [...TOKYO_A, ...TOKYO_A, ...TOKYO_B, ...TOKYO_A] },
];

const CLAVE = [[0, 3, 6], [2, 5]];

function noise(ctx, seconds) {
  const buf = ctx.createBuffer(1, Math.ceil(ctx.sampleRate * seconds), ctx.sampleRate);
  const d = buf.getChannelData(0);
  for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
  return buf;
}

/** The instruments for one track. Exported so tests can render them to a buffer. */
export function makeBand(ctx, out, track = TRACKS[0]) {
  const EIGHTH = 60 / track.bpm / 2;
  const warm = new BiquadFilterNode(ctx, { type: "lowpass", frequency: 6200, Q: 0.3 });
  const rumble = new BiquadFilterNode(ctx, { type: "highpass", frequency: 48 });
  warm.connect(rumble).connect(out);

  // A small carpeted lobby
  const room = ctx.createBuffer(2, ctx.sampleRate * 1.6, ctx.sampleRate);
  for (let c = 0; c < 2; c++) {
    const d = room.getChannelData(c);
    for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / d.length) ** 3.2;
  }
  const hall = new ConvolverNode(ctx, { buffer: room });
  const dull = new BiquadFilterNode(ctx, { type: "lowpass", frequency: 3000 });
  hall.connect(dull).connect(new GainNode(ctx, { gain: 0.52 })).connect(warm);

  const hiss = noise(ctx, 1);
  const bus = (pan, send) => {
    const p = new StereoPannerNode(ctx, { pan });
    p.connect(warm);
    p.connect(new GainNode(ctx, { gain: send })).connect(hall);
    return p;
  };
  const keys = bus(-0.24, 0.25);
  const lead = bus(0.18, 0.42);
  const padBus = bus(0, 0.55);
  const low = bus(0, 0.03);
  const perc = bus(0.28, 0.12);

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

  // Rhodes electric piano
  const piano = (t, note, vel, len) => {
    const f = hz(note);
    const end = t + len + 0.9;
    const g = env(t, vel, 0.006, 1.5, keys);
    g.gain.setTargetAtTime(0, t + len, 0.08);
    const body = osc(t, end, "sine", f, g);
    osc(t, end, "sine", f, env(t, f * 1.05, 0.002, 0.85, body.frequency));
    osc(t, t + 0.3, "sine", f * 4, env(t, vel * 0.09, 0.002, 0.24, g));
  };

  // Warm muted nylon-string pluck (gentle, woody)
  const nylon = (t, note, vel, len) => {
    const f = hz(note);
    const end = t + len + 0.6;
    const lp = new BiquadFilterNode(ctx, { type: "lowpass", frequency: Math.min(2600, f * 4.5) });
    const g = env(t, vel, 0.005, 0.95, keys);
    g.gain.setTargetAtTime(0, t + len, 0.09);
    lp.connect(g);
    osc(t, end, "triangle", f, lp);
    osc(t, t + 0.18, "sine", f * 2, env(t, vel * 0.18, 0.002, 0.12, lp));
  };

  // Silky warm ambient pad
  const pad = (t, voicing, vel, len) => {
    const end = t + len + 1.2;
    const lp = new BiquadFilterNode(ctx, { type: "lowpass", frequency: 1400 });
    const g = new GainNode(ctx, { gain: 0 });
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(vel, t + 0.45);
    g.gain.setTargetAtTime(0, t + len * 0.85, 0.35);
    lp.connect(g).connect(padBus);
    voicing.forEach((n) => {
      const f = hz(n);
      osc(t, end, "sine", f * 0.9985, lp);
      osc(t, end, "triangle", f * 1.0015, lp);
    });
  };

  // Vibraphone with slow motor tremolo
  const vibes = (t, note, vel, len) => {
    const f = hz(note);
    const end = t + len + 1.6;
    const wave = new GainNode(ctx, { gain: 1 });
    wave.connect(lead);
    const g = env(t, vel, 0.004, 2.4, wave);
    g.gain.setTargetAtTime(0, t + len + 0.25, 0.2);
    osc(t, end, "sine", f, g);
    osc(t, t + 0.6, "sine", f * 4, env(t, vel * 0.14, 0.002, 0.42, g));
    const motor = new GainNode(ctx, { gain: 0.14 });
    motor.connect(wave.gain);
    osc(t, end, "sine", 5.0, motor);
  };

  // Breathy soft flute
  const flute = (t, note, vel, len) => {
    const f = hz(note);
    const end = t + len + 0.35;
    const g = new GainNode(ctx, { gain: 0 });
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(vel, t + 0.07);
    g.gain.setTargetAtTime(vel * 0.75, t + 0.07, 0.25);
    g.gain.setTargetAtTime(0, t + len * 0.92, 0.06);
    g.connect(lead);
    const soft = new BiquadFilterNode(ctx, { type: "lowpass", frequency: f * 2.1 });
    soft.connect(g);
    const tone = osc(t, end, "triangle", f, soft);
    const vib = new GainNode(ctx, { gain: 0 });
    vib.gain.setValueAtTime(0, t + 0.15);
    vib.gain.linearRampToValueAtTime(f * 0.0055, t + 0.5);
    osc(t, end, "sine", 4.6, vib);
    vib.connect(tone.frequency);
  };

  // Warm upright bass
  const bass = (t, note, vel, len) => {
    const f = hz(note);
    const g = env(t, vel, 0.012, 1.3, low);
    g.gain.setTargetAtTime(0, t + len * 0.9, 0.04);
    osc(t, t + len + 0.4, "sine", f, g);
    const t2 = new BiquadFilterNode(ctx, { type: "lowpass", frequency: 680 });
    t2.connect(g);
    osc(t, t + len + 0.4, "triangle", f, t2);
  };

  const human = (x) => x + (Math.random() - 0.4) * 0.012;
  const loud = (v) => v * (0.88 + Math.random() * 0.24);

  const playBar = (n, t0) => {
    const at = (eighth) => human(t0 + eighth * EIGHTH);
    const bar = n % track.tune.length;
    const chorus = Math.floor(n / track.tune.length);
    const [name, melody] = track.tune[bar];
    const [root, fifth, voicing] = CHORDS[name];
    const st = track.style;

    // 1. Rhythm & harmony per style (all gentle, warm, unhurried)
    if (st === "bossa") {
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
    } else if (st === "nylon_bossa") {
      bass(at(0), root, loud(0.11), EIGHTH * 2.8);
      bass(at(3), fifth, loud(0.07), EIGHTH * 0.9);
      bass(at(4), fifth, loud(0.1), EIGHTH * 2.8);
      CLAVE[n % 2].forEach((e, i) => {
        const t = at(e);
        voicing.forEach((note, k) => nylon(t + k * 0.007, note, loud(0.072), EIGHTH * (i % 2 ? 1.1 : 1.9)));
      });
      if (n % 2 === 0) pad(at(0), voicing, 0.016, EIGHTH * 7.5);
      for (let e = 0; e < 8; e++) tap(at(e), loud(e % 2 ? 0.055 : 0.095), 0.07, { type: "highpass", frequency: 6200 }, perc);
      CLAVE[(n + 1) % 2].forEach((e) => tap(at(e), loud(0.32), 0.045, { type: "bandpass", frequency: 1800, Q: 5 }, perc));
    } else if (st === "waltz") {
      bass(at(0), root, loud(0.11), EIGHTH * 4.5);
      if (Math.random() < 0.5) bass(at(4), fifth, loud(0.07), EIGHTH * 1.6);
      [0, 2, 4].forEach((e, idx) => {
        if (idx === 0 || idx === 1 || Math.random() < 0.55) {
          const t = at(e);
          voicing.forEach((note, k) => piano(t + k * 0.005, note, loud(idx === 0 ? 0.072 : 0.055), EIGHTH * 1.9));
        }
      });
      [0, 2, 4].forEach((e, idx) => tap(at(e), loud(idx === 0 ? 0.09 : 0.065), 0.09, { type: "highpass", frequency: 5800 }, perc));
    } else if (st === "ballad" || st === "chill") {
      bass(at(0), root, loud(0.11), EIGHTH * 4.2);
      bass(at(4), fifth, loud(0.085), EIGHTH * 3.4);
      pad(at(0), voicing, st === "chill" ? 0.024 : 0.02, EIGHTH * 7.6);
      [0, 5].forEach((e, idx) => {
        const t = at(e);
        voicing.forEach((note, k) => piano(t + k * 0.01, note, loud(idx === 0 ? 0.068 : 0.048), EIGHTH * 3.2));
      });
      if (st === "chill") {
        // Gentle nylon arpeggio notes
        voicing.slice(0, 3).forEach((note, k) => nylon(at(2 + k * 2), note + 12, loud(0.036), EIGHTH * 1.6));
      }
      for (let e = 0; e < 8; e += 2) tap(at(e), loud(e === 0 || e === 4 ? 0.075 : 0.045), 0.09, { type: "highpass", frequency: 6000 }, perc);
    } else if (st === "ambient") {
      bass(at(0), root, loud(0.09), EIGHTH * 6.5);
      pad(at(0), voicing, 0.028, EIGHTH * 7.8);
      // Soft rolling chord tones on Rhodes
      voicing.forEach((note, k) => piano(at(k * 2), note, loud(0.052), EIGHTH * 3.6));
      tap(at(0), loud(0.04), 0.11, { type: "highpass", frequency: 6500 }, perc);
      tap(at(4), loud(0.035), 0.11, { type: "highpass", frequency: 6500 }, perc);
    } else {
      // cocktail
      bass(at(0), root, loud(0.11), EIGHTH * 3.2);
      bass(at(4), fifth, loud(0.095), EIGHTH * 3.2);
      [0, 3, 6].forEach((e, i) => {
        const t = at(e);
        voicing.forEach((note, k) => piano(t + k * 0.005, note, loud(0.068), EIGHTH * (i === 1 ? 1.5 : 2.2)));
      });
      for (let e = 0; e < 8; e++) tap(at(e), loud(e % 2 ? 0.05 : 0.09), 0.08, { type: "highpass", frequency: 5800 }, perc);
      tap(at(2), loud(0.22), 0.05, { type: "bandpass", frequency: 1900, Q: 4 }, perc);
      tap(at(6), loud(0.22), 0.05, { type: "bandpass", frequency: 1900, Q: 4 }, perc);
    }

    // 2. Lead voice: vibraphone -> flute -> gentle chord-tone improvisation
    const voice = chorus % 3 === 1 ? flute : vibes;
    const baseLevel = st === "ambient" ? 0.12 : 0.18;
    const level = voice === flute ? baseLevel * 0.78 : baseLevel;
    if (chorus % 3 === 2) {
      const tones = [...voicing.map((x) => x + 12), voicing[1] + 24].filter((x) => x >= 68 && x <= 84);
      let k = Math.floor(Math.random() * tones.length);
      const slots = track.steps === 6 ? [0, 2, 4] : st === "ambient" ? [0, 4] : [0, 3, 4, 6];
      slots.forEach((e) => {
        if (Math.random() < 0.36) return;
        k = Math.max(0, Math.min(tones.length - 1, k + (Math.random() < 0.5 ? -1 : 1)));
        voice(at(e), tones[k], loud(level * 0.85), EIGHTH * 1.8);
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

const PIECE = 2; // bars per buffered clip
const LEAD = 0.05;
const TAIL = 2.6;
const RATE = 32000;

let lastTrackId = "";

/** Pick a soothing lounge track at random, avoiding playing the exact same one twice in a row. */
export function pickRandomTrack() {
  const pool = TRACKS.filter((t) => t.id !== lastTrackId);
  const chosen = pool[Math.floor(Math.random() * pool.length)] || TRACKS[0];
  lastTrackId = chosen.id;
  return chosen;
}

/** Two bars as a finished AudioBuffer clip (keeps CPU overhead near zero while aligning). */
export function record(bar, track = TRACKS[0]) {
  const barSec = (60 / track.bpm / 2) * track.steps;
  const ctx = new OfflineAudioContext(2, Math.ceil((LEAD + PIECE * barSec + TAIL) * RATE), RATE);
  const band = makeBand(ctx, ctx.destination, track);
  for (let i = 0; i < PIECE; i++) band.playBar(bar + i, LEAD + i * barSec);
  return ctx.startRendering();
}

/** Start playing a randomly selected lounge track (or a specific `track`). Returns `{ track, stop }`. */
export function playLounge(volume, track = pickRandomTrack()) {
  const barSec = (60 / track.bpm / 2) * track.steps;
  const ctx = new AudioContext({ latencyHint: "playback" });
  const loudness = (v) => v * v * 1.6;
  const master = new GainNode(ctx, { gain: loudness(volume) });
  const fade = new GainNode(ctx, { gain: 1 });
  fade.connect(master).connect(ctx.destination);
  const glue = new DynamicsCompressorNode(ctx, { threshold: -18, ratio: 3, attack: 0.01, release: 0.2 });
  glue.connect(fade);

  const wake = () => ctx.resume();
  const events = ["pointerdown", "keydown"];
  events.forEach((e) => window.addEventListener(e, wake));

  let bar = 0;
  let next = 0;
  let busy = false;
  const ahead = async () => {
    if (busy || next > ctx.currentTime + 6) return;
    busy = true;
    const buffer = await record(bar, track);
    busy = false;
    if (ctx.state === "closed") return;
    next = Math.max(next, ctx.currentTime + 0.1);
    const clip = new AudioBufferSourceNode(ctx, { buffer });
    clip.connect(glue);
    clip.start(next);
    bar += PIECE;
    next += PIECE * barSec;
    ahead();
  };
  ahead();
  const timer = setInterval(ahead, 1000);

  return {
    track,
    stop: (withDing = false) => {
      clearInterval(timer);
      events.forEach((e) => window.removeEventListener(e, wake));
      const t = ctx.currentTime;
      fade.gain.setTargetAtTime(0, t, withDing ? 0.5 : 0.15);
      if (withDing) makeBand(ctx, master, track).ding(t + 0.9);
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
