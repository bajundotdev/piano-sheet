import { beforeEach, expect, it, vi } from "vitest";

vi.mock("../core/dom", () => ({ el: { audio: { src: "" } } }));
vi.mock("./audition", () => ({ audioCtx: () => null }));

const { pairGains, silentThroughWebAudio } = await import("./stems");
const { state } = await import("../core/state");

/** What each staff sounds at, from the gains of the pairs: the whole less the others for the first, its own for the rest. */
const heard = (g: number[]): number[] => g.map((x, i) => (i === 0 ? g[0]! : g[0]! + x));

beforeEach(() => {
  state.staves = [1, 2, 3, 4, 5, 6].map((n) => ({ n, label: n > 4 ? "Piano" : "Voice", clef: "treble" }));
  state.muted = new Set();
  state.solo = null;
  state.levels = {};
});

it("plays every staff in full as the whole", () => expect(pairGains()).toEqual([1, 0, 0, 0, 0, 0]));

it("mutes a staff, the first one too", () => {
  state.muted = new Set([1, 5]);
  expect(heard(pairGains())).toEqual([0, 1, 1, 1, 0, 1]);
});

it("solos a staff", () => {
  state.solo = 3;
  state.muted = new Set([3]); // a solo wins over a mute
  expect(heard(pairGains())).toEqual([0, 0, 1, 0, 0, 0]);
});

it("makes a staff quieter as FluidSynth does: (percent/100)²", () => {
  state.levels = { 1: 50, 4: 20 };
  const g = heard(pairGains());
  expect(g[0]).toBeCloseTo(0.25);
  expect(g[3]).toBeCloseTo(0.04);
  expect(g[1]).toBeCloseTo(1);
});

it("silences a staff at 0%", () => {
  state.levels = { 2: 0 };
  expect(heard(pairGains())[1]).toBe(0);
});

it("keeps Safari and iOS off Web Audio, where the element is heard only by itself", () => {
  expect(silentThroughWebAudio("Apple Computer, Inc.")).toBe(true);
  expect(silentThroughWebAudio("Google Inc.")).toBe(false); // Chrome, Edge
  expect(silentThroughWebAudio("")).toBe(false); // Firefox
});
