import { describe, expect, it } from "vitest";

import { Detector, FRAME } from "./detector";

const RATE = 44100;
const hz = (p: number) => 440 * 2 ** ((p - 69) / 12);
let seed = 7;
const random = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;

/** Something like a piano: partials that fade, the higher the sooner. */
function piano(notes: [at: number, pitch: number, damped?: number][], seconds: number, noise = 0.0005): Float32Array {
  const out = new Float32Array(Math.round(seconds * RATE));
  for (const [at, p, damped = Infinity] of notes) {
    const start = Math.round(at * RATE);
    for (let n = 1; n <= 10; n++) {
      const f = n * hz(p) * Math.sqrt(1 + 0.00035 * n * n);
      if (f > 8000) break;
      const phase = random() * 6.28;
      for (let i = start; i < out.length; i++) {
        const t = (i - start) / RATE;
        out[i]! += (0.12 / n ** 1.2) * Math.min(1, t / 0.004) * Math.exp(-t * (1.2 + 0.5 * n)) * Math.sin(2 * Math.PI * f * t + phase) * (t > damped - at ? Math.exp(-(t - (damped - at)) * 45) : 1);
      }
    }
  }
  for (let i = 0; i < out.length; i++) out[i]! += (random() - 0.5) * noise;
  return out;
}

/** The steps that are heard, and when; and wrong notes. */
function listen(sound: Float32Array, steps: number[][]) {
  const d = new Detector(RATE);
  const buf = new Float32Array(FRAME);
  const heard: number[] = [];
  const wrong: number[] = [];
  let got = new Set<number>();
  for (let t = 0; t * RATE < sound.length; t += 0.025) {
    const end = Math.round(t * RATE);
    for (let i = 0; i < FRAME; i++) buf[i] = sound[end - FRAME + i] ?? 0;
    const want = steps[heard.length]?.filter((p) => !got.has(p)) ?? [];
    const r = d.hear(buf, want, t * 1000);
    r.right.forEach((p) => got.add(p));
    if (r.wrong !== null) wrong.push(r.wrong);
    if (steps[heard.length]?.every((p) => got.has(p))) {
      heard.push(t);
      got = new Set();
    }
  }
  return { heard, wrong };
}

describe("hearing a piano", () => {
  it.each([40, 48, 55, 60, 64, 69, 76, 84, 91])("hears key %i, soon", (p) => {
    const { heard } = listen(piano([[0.5, p]], 1.3), [[p]]);
    expect(heard).toHaveLength(1);
    expect(heard[0]! - 0.5).toBeLessThan(0.3);
  });
  it.each([[60, 61], [60, 59], [60, 62], [60, 72], [72, 60], [60, 67], [67, 60], [60, 79], [64, 60], [48, 60], [60, 48]])("played %i isn't taken for %i", (played, wanted) => {
    expect(listen(piano([[0.5, played]], 1.4), [[wanted]]).heard).toEqual([]);
  });
  it("hears a chord", () => expect(listen(piano([[0.5, 60], [0.5, 64], [0.51, 67]], 1.4), [[60, 64, 67]]).heard).toHaveLength(1));
  it("hears a note struck again, and one stroke only once", () => {
    expect(listen(piano([[0.5, 60]], 3), [[60], [60]]).heard).toHaveLength(1);
    expect(listen(piano([[0.5, 60], [1.1, 60], [1.7, 60]], 2.4), [[60], [60], [60]]).heard).toHaveLength(3);
  });
  it("says which wrong note it was", () => expect(listen(piano([[0.5, 66]], 1.5), [[60]]).wrong).toEqual([66]));
  it("hears nothing in silence", () => expect(listen(piano([], 2), [[60], [62]])).toEqual({ heard: [], wrong: [] }));
});

/** When a struck note was last heard to sound, asked about from when it is struck. */
function rings(sound: Float32Array, p: number): number {
  const d = new Detector(RATE);
  const buf = new Float32Array(FRAME);
  let struck = false;
  let last = -1;
  for (let t = 0; t * RATE < sound.length; t += 0.025) {
    const end = Math.round(t * RATE);
    for (let i = 0; i < FRAME; i++) buf[i] = sound[end - FRAME + i] ?? 0;
    const r = d.hear(buf, struck ? [] : [p], t * 1000, struck ? [p] : []);
    if (r.right.includes(p)) struck = true;
    else if (struck && r.sounding.includes(p)) last = t;
  }
  return last;
}

describe("hearing a note held", () => {
  it.each([48, 60, 72])("hears key %i ring on while it is held", (p) => expect(rings(piano([[0.5, p]], 3.5), p)).toBeGreaterThan(3.3));
  it.each([48, 60, 72])("hears key %i stop when it is let go", (p) => {
    const last = rings(piano([[0.5, p, 1.6]], 3), p);
    expect(last).toBeGreaterThan(1.4);
    expect(last).toBeLessThan(1.95);
  });
});
