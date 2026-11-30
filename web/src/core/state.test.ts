import { beforeEach, expect, it } from "vitest";

import { initials, isPianoLabel, labelFor, state } from "./state";

beforeEach(() => {
  state.staves = [
    { n: 1, label: "Voice", clef: "treble" }, { n: 2, label: "Voice", name: "Alto 2", clef: "treble" },
    { n: 3, label: "Piano", name: "Right hand", clef: "treble" }, { n: 4, label: "Piano", clef: "bass" },
  ];
});

it("uses a name of one's own, else the one that was read", () => {
  expect([1, 2, 3, 4, 5].map((n) => labelFor(n))).toEqual(["Voice", "Alto 2", "Right hand", "Piano", ""]);
  expect([1, 2, 3].map((n) => labelFor(n, true))).toEqual(["Voice ", "A2 ", "RH "]);
});
it("still knows a renamed piano staff for a piano", () => expect(state.staves.map(isPianoLabel)).toEqual([false, false, true, true]));
it("shortens names", () => expect(["Tenor 1", "Soprano", "Right hand", "Žofie", "–"].map(initials)).toEqual(["T1", "S", "RH", "Ž", ""]));
it("names the hands of a piano alone, unless they were renamed", () => {
  state.staves = [{ n: 1, label: "Piano", clef: "treble" }, { n: 2, label: "Piano", name: "Bass line", clef: "bass" }];
  expect([1, 2].map((n) => labelFor(n))).toEqual(["Right hand", "Bass line"]);
});
