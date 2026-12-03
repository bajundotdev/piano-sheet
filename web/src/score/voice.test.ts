import { describe, expect, it } from "vitest";

import { VoiceEar, detectPitch, offBy } from "./voice";

const hz = (p: number) => 440 * 2 ** ((p - 69) / 12);

/** Readings every 40 ms of a voice singing these pitches (null is silence), with what is asked for. */
function sing(ear: VoiceEar, pitches: (number | null)[], expected: number[], holding: number[] = [], from = 0) {
  return pitches.map((p, i) => ear.hear(p === null ? -1 : hz(p), 0.5, expected, holding, from + i * 40));
}

describe("hearing a voice", () => {
  it("finds the pitch of a sung tone", () => {
    const rate = 44100;
    const buf = Float32Array.from({ length: 2048 }, (_, i) => 0.3 * Math.sin((2 * Math.PI * 220 * i) / rate) + 0.1 * Math.sin((2 * Math.PI * 440 * i) / rate));
    expect(detectPitch(buf, rate)).toBeCloseTo(220, 0);
    expect(detectPitch(new Float32Array(2048), rate)).toBe(-1);
  });
  it("measures in the nearest octave", () => {
    expect([offBy(60, 60), offBy(48.2, 60), offBy(73, 60), offBy(65.9, 60)]).toEqual([0, expect.closeTo(0.2), 1, expect.closeTo(5.9)]);
  });
  it("takes a note sung steadily, in any octave, once", () => {
    const ear = new VoiceEar();
    const r = sing(ear, [null, 57.2, 57.1, 56.9, 57], [69]);
    expect(r.map((x) => x.right)).toEqual([[], [], [69], [], []]);
    expect(r[3]!.pitch).toBeCloseTo(57.1, 1);
  });
  it("doesn't take a note half a semitone off", () => {
    expect(sing(new VoiceEar(), [60.7, 60.7, 60.7], [60]).flatMap((x) => x.right)).toEqual([]);
  });
  it("hears a held note through vibrato and a short gap, not through a longer one", () => {
    const ear = new VoiceEar();
    const wobble = [60.6, 59.4, 60.6, 59.4, null, null, null, 60.2];
    expect(sing(ear, wobble, [], [60]).map((x) => x.sounding.length)).toEqual([1, 1, 1, 1, 1, 1, 1, 1]);
    expect(sing(ear, [null, null, null, null, null, null, null, null, null], [], [60], 1000).at(-1)!.sounding).toEqual([]);
  });
  it("says a note is wrong only when it is sung steadily", () => {
    const ear = new VoiceEar();
    expect(sing(ear, [63, 63, 63, 63, 63, 63, 63, 63, 63, 63, 63, 63, 63, 63, 63, 63, 63, 63], [60]).map((x) => x.wrong).filter((x) => x !== null)).toEqual([63]);
    expect(sing(new VoiceEar(), [61, 61, 61, 61, 61, 61, 61, 61, 61, 61, 61, 61, 61, 61, 61, 61], [60]).every((x) => x.wrong === null)).toBe(true); // sliding to it
  });
});
