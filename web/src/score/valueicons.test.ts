import { describe, expect, it } from "vitest";
import { noteIcon, restIcon } from "./valueicons";

describe("length icons", () => {
  it("draws a rest for every value from whole to 32nd, each its own", () => {
    const rests = [0, 1, 2, 3, 4, 5].map(restIcon);
    expect(new Set(rests).size).toBe(6);
    for (const svg of rests) expect(svg).toMatch(/^<svg viewBox="0 0 18 24" aria-hidden="true">.+<\/svg>$/);
  });

  it("gives eighth, 16th and 32nd rests one, two and three flags", () => {
    const dots = (svg: string) => svg.match(/<circle/g)?.length ?? 0;
    expect([3, 4, 5].map((k) => dots(restIcon(k)))).toEqual([1, 2, 3]);
  });

  it("draws rests unlike the notes of the same value", () => {
    for (let k = 0; k < 6; k++) expect(restIcon(k)).not.toBe(noteIcon(k));
  });
});
