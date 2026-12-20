/**
 * Elevator music for long runs: a few small bands, played note by note in the browser.
 * The tunes are FrameAligner's own, so there are no audio files and nothing to download.
 */

const EIGHTH = 60 / 124 / 2;
const hz = (midi) => 440 * 2 ** ((midi - 69) / 12);

// People are never exactly on time
const human = (x) => x + (Math.random() - 0.4) * 0.012;
const loud = (v) => v * (0.88 + Math.random() * 0.24);

// ---------------------------------------------------------------- The lounge: a bossa nova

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

/** The instruments. */
function makeBand(ctx, out) {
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
  const stringsOn = bus(-0.2, 0.3);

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

  /** A plucked string: bright at first, then quickly softer. `slide` starts it that many semitones off. */
  const pluck = (t, note, vel, len, { ring = 1.1, bright = 9, buzz = 0, slide = 0, to = lead } = {}) => {
    const f = hz(note);
    const end = t + Math.max(len, 0.1) + ring * 0.6;
    const g = env(t, vel, 0.003, ring, to);
    g.gain.setTargetAtTime(0, t + len + ring * 0.2, 0.09);
    const body = new BiquadFilterNode(ctx, { type: "lowpass", frequency: f * 2, Q: 0.6 + buzz * 3 });
    body.frequency.setValueAtTime(Math.min(11000, f * bright), t);
    body.frequency.setTargetAtTime(f * (1.6 + buzz * 3), t, 0.05 + buzz * 0.16);
    body.connect(g);
    const strings = [osc(t, end, "triangle", f, body)];
    const edge = new GainNode(ctx, { gain: 0.3 + buzz * 0.35 });
    edge.connect(body);
    strings.push(osc(t, end, "sawtooth", f * 1.0015, edge));
    if (slide) {
      strings.forEach((o) => {
        o.detune.setValueAtTime(slide * 100, t);
        o.detune.setTargetAtTime(0, t + 0.04, 0.045);
      });
    }
  };
  const trumpet = (t, note, vel, len, pan = lead) => {
    const f = hz(note);
    const end = t + len + 0.25;
    const g = new GainNode(ctx, { gain: 0 });
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(vel, t + 0.035);
    g.gain.setTargetAtTime(vel * 0.7, t + 0.04, 0.08);
    g.gain.setTargetAtTime(0, t + len * 0.88, 0.035);
    g.connect(pan);
    const bell = new BiquadFilterNode(ctx, { type: "lowpass", frequency: f * 1.5, Q: 0.8 });
    bell.frequency.setValueAtTime(f * 1.3, t);
    bell.frequency.linearRampToValueAtTime(f * 4.2, t + 0.06);
    bell.frequency.setTargetAtTime(f * 2.6, t + 0.07, 0.12);
    bell.connect(g);
    const tone = osc(t, end, "sawtooth", f, bell);
    const vib = new GainNode(ctx, { gain: 0 });
    vib.gain.setValueAtTime(0, t + 0.18);
    vib.gain.linearRampToValueAtTime(f * 0.007, t + 0.45);
    osc(t, end, "sine", 5.6, vib);
    vib.connect(tone.frequency);
  };
  /** Bamboo flute: breathy, slides into the note, and the vibrato comes late. */
  const bamboo = (t, note, vel, len, { scoop = 1, breath = 0.1 } = {}) => {
    const f = hz(note);
    const end = t + len + 0.5;
    const g = new GainNode(ctx, { gain: 0 });
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(vel, t + 0.09);
    g.gain.setTargetAtTime(vel * 0.8, t + 0.1, 0.3);
    g.gain.setTargetAtTime(0, t + len * 0.9, 0.1);
    g.connect(lead);
    const tone = osc(t, end, "sine", f, g);
    const second = new GainNode(ctx, { gain: 0.16 });
    second.connect(g);
    const over = osc(t, end, "sine", f * 2, second);
    [tone, over].forEach((o) => {
      o.detune.setValueAtTime(-100 * scoop, t);
      o.detune.setTargetAtTime(0, t + 0.02, 0.06);
    });
    const vib = new GainNode(ctx, { gain: 0 });
    vib.gain.setValueAtTime(0, t + 0.35);
    vib.gain.linearRampToValueAtTime(22, t + 0.9);
    osc(t, end, "sine", 4.6, vib);
    vib.connect(tone.detune);
    vib.connect(over.detune);
    const air = new AudioBufferSourceNode(ctx, { buffer: hiss, loop: true });
    const mouth = new BiquadFilterNode(ctx, { type: "bandpass", frequency: f * 2, Q: 2 });
    air.connect(mouth).connect(new GainNode(ctx, { gain: breath })).connect(g);
    air.start(t, Math.random() * 0.5);
    air.stop(end);
  };
  /** A struck skin. `bend` is how many times higher it starts or ends. */
  const drum = (t, frequency, vel, decay, { from = 1.5, to = 1, time = 0.05 } = {}) => {
    const g = env(t, vel, 0.003, decay, low);
    const o = osc(t, t + decay + 0.2, "sine", frequency, g);
    o.frequency.setValueAtTime(frequency * from, t);
    o.frequency.setTargetAtTime(frequency * to, t, time);
  };

  /** Ding dong: the doors are opening. */
  const ding = (t) => [[0, 88], [0.42, 84]].forEach(([dt, note]) => {
    const f = hz(note);
    [[1, 0.2, 2.6], [2.76, 0.05, 1.1], [5.4, 0.02, 0.4]].forEach(([r, v, d]) => osc(t + dt, t + dt + d + 0.2, "sine", f * r, env(t + dt, v, 0.003, d, lead)));
  });

  return { out, keys, lead, low, perc, stringsOn, env, osc, tap, piano, vibes, flute, bass, pluck, trumpet, bamboo, drum, ding };
}

const LOUNGE = {
  name: "Bossa nova",
  beat: EIGHTH,
  beats: 8,
  bars: TUNE.length * 2,
  play: ({ bass, piano, vibes, flute, tap, perc }, n, at) => {
    const chorus = Math.floor(n / TUNE.length);
    const [name, melody] = TUNE[n % TUNE.length];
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
  },
};

// ---------------------------------------------------------------- Mexico: a ranchera waltz

const MX_CHORDS = {
  G: [43, 38, [59, 62, 67]],
  G7: [43, 38, [59, 62, 65]],
  C: [48, 43, [60, 64, 67]],
  D7: [38, 45, [60, 62, 66]],
};
const MX_A = [
  ["G", [[0, 3, 74], [3, 1, 71], [4, 2, 74]]], ["G", [[0, 4, 79], [4, 2, 78]]],
  ["D7", [[0, 2, 76], [2, 2, 74], [4, 2, 72]]], ["D7", [[0, 5, 69]]],
  ["D7", [[0, 3, 72], [3, 1, 69], [4, 2, 72]]], ["D7", [[0, 4, 78], [4, 2, 76]]],
  ["G", [[0, 2, 74], [2, 2, 72], [4, 2, 71]]], ["G", [[0, 5, 74]]],
  ["G", [[0, 3, 74], [3, 1, 71], [4, 2, 74]]], ["G7", [[0, 4, 77], [4, 2, 76]]],
  ["C", [[0, 2, 72], [2, 2, 76], [4, 2, 79]]], ["C", [[0, 5, 76]]],
  ["G", [[0, 3, 74], [3, 1, 76], [4, 2, 74]]], ["D7", [[0, 2, 72], [2, 2, 71], [4, 2, 69]]],
  ["G", [[0, 3, 67], [3, 1, 71], [4, 2, 74]]], ["G", [[0, 1, 79], [4, 1, 79]]],
];
const MX_B = [
  ["C", [[0, 2, 76], [2, 2, 79], [4, 2, 76]]], ["C", [[0, 4, 72], [4, 2, 74]]],
  ["G", [[0, 2, 74], [2, 2, 71], [4, 2, 67]]], ["G", [[0, 5, 71]]],
  ["D7", [[0, 2, 69], [2, 2, 72], [4, 2, 78]]], ["D7", [[0, 4, 76], [4, 2, 74]]],
  ["G", [[0, 2, 71], [2, 2, 74], [4, 2, 79]]], ["G7", [[0, 5, 77]]],
  ["C", [[0, 3, 76], [3, 1, 77], [4, 2, 79]]], ["C", [[0, 4, 84], [4, 2, 79]]],
  ["G", [[0, 3, 79], [3, 1, 78], [4, 2, 76]]], ["G", [[0, 5, 74]]],
  ["D7", [[0, 2, 72], [2, 2, 76], [4, 2, 74]]], ["D7", [[0, 2, 72], [2, 2, 69], [4, 2, 66]]],
  ["G", [[0, 5, 67]]], ["G", [[0, 1, 79], [4, 1, 79]]],
];
const MX = [...MX_A, ...MX_B, ...MX_A];
const G_MAJOR = [0, 2, 4, 6, 7, 9, 11];
/** The note two steps down the scale: how the second trumpet follows the first. */
const thirdBelow = (note, chord) => {
  let left = 2;
  let x = note;
  while (left) if (G_MAJOR.includes(--x % 12) || (chord === "G7" && x % 12 === 5)) left--;
  return x;
};
const RANCHERA = {
  name: "Mexican waltz",
  beat: 60 / 152 / 2,
  beats: 6,
  bars: MX.length,
  play: ({ bass, pluck, trumpet, tap, perc, keys, lead, stringsOn }, n, at, E) => {
    const [name, melody] = MX[n];
    const [root, fifth, voicing] = MX_CHORDS[name];
    const last = n % 16 === 15;
    bass(at(0), n % 2 ? fifth : root, loud(0.115), E * 1.9);
    // Vihuela: short strums on two and three, the hand going down, then up
    (last ? [4] : [2, 4]).forEach((e, k) => {
      const notes = k ? [...voicing].reverse() : voicing;
      notes.forEach((x, i) => pluck(at(e) + i * 0.011, x, loud(0.07), E * 0.7, { ring: 0.35, bright: 12, to: keys }));
    });
    if (!last && n % 4 === 3) voicing.forEach((x, i) => pluck(at(5) + i * 0.009, x, loud(0.045), E * 0.5, { ring: 0.3, bright: 12, to: keys }));
    [2, 4].forEach((e) => tap(at(e), loud(0.06), 0.05, { type: "highpass", frequency: 5000 }, perc));

    const guitars = n >= MX_A.length && n < MX_A.length + MX_B.length;
    melody.forEach(([e, len, note]) => {
      const second = thirdBelow(note, name);
      if (guitars) {
        pluck(at(e), note, loud(0.2), E * len, { ring: 1.4, bright: 8 });
        pluck(at(e), second, loud(0.12), E * len, { ring: 1.2, bright: 7, to: keys });
      } else {
        trumpet(at(e), note, loud(0.115), E * len * 0.92, lead);
        trumpet(at(e), second, loud(0.08), E * len * 0.92, stringsOn);
      }
    });
  },
};

// ---------------------------------------------------------------- Japan: koto and bamboo flute

const JP_CHORDS = { Gm: [43, [62, 67, 70, 74]], Eb: [39, [63, 67, 70, 74]], Dsus: [38, [62, 67, 69, 74]] };
const JP_A = [
  ["Gm", [[0, 3, 74], [3, 1, 75], [4, 4, 74]]], ["Gm", [[0, 2, 70], [2, 2, 69], [4, 4, 67]]],
  ["Eb", [[0, 3, 70], [3, 1, 69], [4, 2, 70], [6, 2, 74]]], ["Dsus", [[0, 7, 69]]],
  ["Gm", [[0, 3, 79], [3, 1, 75], [4, 4, 74]]], ["Eb", [[0, 2, 75], [2, 2, 74], [4, 4, 70]]],
  ["Dsus", [[0, 3, 69], [3, 1, 70], [4, 2, 69], [6, 2, 67]]], ["Gm", [[0, 7, 67]]],
];
const JP_B = [
  ["Eb", [[0, 4, 79], [4, 2, 82], [6, 2, 81]]], ["Eb", [[0, 6, 79]]],
  ["Gm", [[0, 3, 81], [3, 1, 82], [4, 4, 86]]], ["Gm", [[0, 2, 82], [2, 2, 81], [4, 4, 79]]],
  ["Eb", [[0, 3, 79], [3, 1, 75], [4, 4, 74]]], ["Eb", [[0, 2, 70], [2, 2, 74], [4, 4, 75]]],
  ["Dsus", [[0, 3, 74], [3, 1, 70], [4, 2, 69], [6, 2, 70]]], ["Dsus", [[0, 7, 74]]],
];
const JP = [...JP_A, ...JP_A, ...JP_B, ...JP_A];
const KOTO = {
  name: "Japanese koto",
  beat: 60 / 104 / 2,
  beats: 8,
  bars: JP.length,
  play: ({ bass, pluck, bamboo, drum, tap, perc, keys }, n, at, E) => {
    const [name, melody] = JP[n];
    const [root, voicing] = JP_CHORDS[name];
    bass(at(0), root, loud(0.1), E * 6);
    // The second koto ripples up and back
    [0, 1, 2, 3, 2, 1].forEach((k, i) => pluck(at(i + 1), voicing[k], loud(0.055), E * 1.5, { ring: 1.1, bright: 7, to: keys }));
    if (n % 2 === 0) drum(at(0), 74, loud(0.2), 0.7);
    if (n % 4 === 3) [6, 7].forEach((e, i) => drum(at(e), 92, loud(0.07 + i * 0.04), 0.4));
    if (n % 4 === 1) tap(at(6), loud(0.5), 0.05, { type: "bandpass", frequency: 1150, Q: 9 }, perc);

    const part = Math.floor(n / 8); // koto, flute, flute, both
    melody.forEach(([e, len, note], i) => {
      if (part === 0 || part === 3) {
        pluck(at(e), note, loud(0.19), E * len, { ring: 1.7, bright: 10, slide: i === 0 && len > 2 ? -1 : 0 });
        if (len >= 4) pluck(at(e + 2), note, loud(0.07), E, { ring: 0.9, bright: 8 }); // an echo of long notes
      }
      if (part > 0) bamboo(at(e), part === 3 ? note - 12 : note, loud(part === 3 ? 0.07 : 0.12), E * len * 0.95, { scoop: len > 2 ? 1 : 0.4 });
    });
  },
};

// ---------------------------------------------------------------- India: sitar, bansuri and tabla

const IN_A = [
  [[0, 2, 61], [2, 2, 64], [4, 4, 66]], [[0, 2, 68], [2, 2, 66], [4, 4, 64]],
  [[0, 2, 66], [2, 2, 68], [4, 2, 71], [6, 2, 69]], [[0, 7, 69]],
  [[0, 2, 68], [2, 2, 71], [4, 2, 73], [6, 2, 71]], [[0, 3, 69], [3, 1, 68], [4, 4, 66]],
  [[0, 2, 64], [2, 2, 66], [4, 1, 68], [5, 1, 66], [6, 2, 64]], [[0, 7, 62]],
];
const IN_B = [
  [[0, 2, 68], [2, 2, 71], [4, 4, 74]], [[0, 2, 73], [2, 2, 76], [4, 4, 74]],
  [[0, 2, 73], [2, 1, 76], [3, 1, 78], [4, 2, 76], [6, 2, 74]], [[0, 7, 73]],
  [[0, 2, 71], [2, 2, 73], [4, 2, 71], [6, 2, 69]], [[0, 2, 68], [2, 2, 69], [4, 4, 66]],
  [[0, 1, 66], [1, 1, 68], [2, 1, 69], [3, 1, 68], [4, 2, 66], [6, 2, 64]], [[0, 7, 62]],
];
const IN = [...IN_A, ...IN_A, ...IN_B, ...IN_A];
// Keherwa, the everyday eight-beat cycle. Deep hand, ringing hand, or both
const KEHERWA = ["dha", "ge", "na", "ti", "na", "ke", "dhi", "na"];
const SITAR = {
  name: "Indian sitar",
  beat: 60 / 126 / 2,
  beats: 8,
  bars: IN.length,
  play: ({ pluck, bamboo, drum, tap, env, osc, perc, low, keys }, n, at, E) => {
    const melody = IN[n];
    // Tanpura: the drone under everything
    (n % 2 ? [[0, 62], [4, 50]] : [[0, 57], [4, 62]]).forEach(([e, x]) => pluck(at(e), x, loud(0.07), E * 7, { ring: 3.2, bright: 12, buzz: 0.8, to: keys }));
    const ring = (t, v) => [[1, 1, 0.34], [2.01, 0.4, 0.2], [3.02, 0.2, 0.12]].forEach(([k, a, d]) => osc(t, t + d + 0.1, "sine", hz(74) * k, env(t, v * a, 0.002, d, perc)));
    KEHERWA.forEach((b, e) => {
      const t = at(e);
      if (["dha", "ge", "dhi"].includes(b)) drum(t, 82, loud(b === "ge" ? 0.12 : 0.17), 0.42, { from: 0.8, to: 1.25, time: 0.09 });
      if (["dha", "na", "dhi"].includes(b)) ring(t, loud(e % 4 ? 0.08 : 0.11));
      if (b === "ti" || b === "ke") tap(t, loud(0.3), 0.035, { type: "bandpass", frequency: b === "ti" ? 2400 : 900, Q: 2.5 }, perc);
    });
    if (n % 8 === 7) [6.5, 7, 7.5].forEach((e, i) => ring(at(e), 0.06 + i * 0.02)); // a little roll into the next round

    const part = Math.floor(n / 8); // sitar, flute, sitar, both
    melody.forEach(([e, len, note], i) => {
      if (part !== 1) pluck(at(e), note, loud(0.17), E * len, { ring: 1.9, bright: 13, buzz: 0.7, slide: len >= 3 && i > 0 ? Math.sign(melody[i - 1][2] - note) * 2 : 0 });
      if (part === 1 || part === 3) bamboo(at(e), note + 12 * (part === 1), loud(part === 3 ? 0.06 : 0.11), E * len * 0.97, { scoop: len > 2 ? 2 : 0.5, breath: 0.06 });
    });
  },
};

export const TUNES = [LOUNGE, RANCHERA, KOTO, SITAR];

const PIECE = 2; // bars
const LEAD = 0.05; // room for a note played slightly early
const TAIL = 2.4; // room for the last notes to ring out
const RATE = 32000;
const PAUSE = 1.2; // between tunes
const LEVEL = new Map([[LOUNGE, 1], [RANCHERA, 1.1], [KOTO, 1.38], [SITAR, 1.23]]); // so that all sound equally loud

/**
 * Two bars as a finished clip. Playing clips costs next to nothing, while a live band of this size
 * would take a fifth of a processor core away from the job it's meant to accompany.
 */
export function record(tune, bar) {
  const length = tune.beat * tune.beats;
  const ctx = new OfflineAudioContext(2, Math.ceil((LEAD + PIECE * length + TAIL) * RATE), RATE);
  const band = makeBand(ctx, new GainNode(ctx, { gain: LEVEL.get(tune) }));
  band.out.connect(ctx.destination);
  for (let i = 0; i < PIECE && bar + i < tune.bars; i++) {
    const t0 = LEAD + i * length;
    tune.play(band, bar + i, (beat) => human(t0 + beat * tune.beat), tune.beat);
  }
  return ctx.startRendering();
}

/** Every tune once in a random order, then again in another, never the same one twice in a row. */
export function shuffled(random = Math.random) {
  let bag = [];
  let last = null;
  return () => {
    if (!bag.length) {
      bag = [...TUNES];
      for (let i = bag.length - 1; i > 0; i--) {
        const k = Math.floor(random() * (i + 1));
        [bag[i], bag[k]] = [bag[k], bag[i]];
      }
      if (bag[0] === last) bag.push(bag.shift());
    }
    last = bag.shift();
    return last;
  };
}

/** Start playing. Returns `stop(withDing)`, which fades out, and `setVolume(0..1)`. `onTune(name)` hears what comes on. */
export function playMusic(volume, onTune = () => {}) {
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

  const pickTune = shuffled();
  let tune = pickTune();
  let bar = 0;
  let next = 0;
  let busy = false;
  const ahead = async () => {
    if (busy || next > ctx.currentTime + 6) return; // far enough ahead for a tab in the background
    busy = true;
    const buffer = await record(tune, bar);
    busy = false;
    if (ctx.state === "closed") return;
    next = Math.max(next, ctx.currentTime + 0.1); // also after the computer has been asleep
    const clip = new AudioBufferSourceNode(ctx, { buffer });
    clip.connect(glue);
    clip.start(next);
    if (bar === 0) onTune(tune.name);
    bar += PIECE;
    next += PIECE * tune.beat * tune.beats;
    if (bar >= tune.bars) {
      tune = pickTune();
      bar = 0;
      next += PAUSE;
    }
    ahead();
  };
  ahead();
  const timer = setInterval(ahead, 1000);

  return {
    setVolume: (v) => master.gain.setTargetAtTime(loudness(v), ctx.currentTime, 0.05),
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
