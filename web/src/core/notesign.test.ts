import { expect, it } from "vitest";

import { noteMarkup, noteWords } from "./notesign";

const count = (svg: string, tag: string) => svg.split(`<${tag}`).length - 1;

it("draws a quarter as a filled head on a stem, with no font", () => {
  const svg = noteMarkup("quarter");
  expect(svg).toMatch(/^<svg [^>]*aria-hidden="true"/);
  expect(svg).toContain('fill="currentColor"/>');
  expect(count(svg, "path")).toBe(1);
  expect(svg).not.toMatch(/[♩♪\u{1d15f}]/u);
});

it("draws a dotted quarter with its dot, and a wider box", () => {
  const svg = noteMarkup("quarter", 1);
  expect(count(svg, "circle")).toBe(1);
  expect(svg).toContain('viewBox="0 0 15 18"');
});

it("gives an eighth one flag and a sixteenth two", () => {
  expect(count(noteMarkup("eighth"), "path")).toBe(2);
  expect(count(noteMarkup("16th"), "path")).toBe(3);
});

it("leaves half and whole notes hollow, and the whole without a stem", () => {
  expect(noteMarkup("half")).toContain('fill="none"');
  expect(count(noteMarkup("whole"), "path")).toBe(0);
});

it("reads it out", () => expect(noteWords("quarter", 1)).toBe("dotted quarter note"));
