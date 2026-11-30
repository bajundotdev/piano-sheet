import { describe, expect, it } from "vitest";

import { Game, accuracy, enough, stars, stepsOf, times } from "./game-engine";

const step = (time: number, ...pitches: number[]) => ({ time, pitches, ids: pitches.map(String) });

describe("the steps of some staves", () => {
  const timemap = [
    { tstamp: 0, on: ["a", "x"] }, { tstamp: 500, on: ["b", "c"] }, { tstamp: 700 }, { tstamp: 1000, on: ["x2"] },
    { tstamp: 1500, on: ["tied"] }, { tstamp: 2000, on: ["a-rend2", "u1", "u2"] },
  ];
  const pitch: Record<string, number> = { a: 60, x: 40, b: 67, c: 64, x2: 41, tied: 64, "a-rend2": 60, u1: 62, u2: 62 };
  const staff = (id: string) => (id.startsWith("x") ? 2 : 1);
  const steps = (staves: number[], held: string[] = []) => stepsOf(timemap, (id) => pitch[id], staff, new Set(staves), new Set(held));

  it("takes only the chosen staves, what starts together as one", () => {
    expect(steps([1]).map((s) => [s.time, s.pitches])).toEqual([[0, [60]], [500, [64, 67]], [1500, [64]], [2000, [60, 62]]]);
    expect(steps([2]).map((s) => s.pitches)).toEqual([[40], [41]]);
    expect(steps([1, 2])[0]!.pitches).toEqual([40, 60]);
  });
  it("doesn't ask for a note that is held on, also when it is repeated", () => {
    expect(steps([1], ["tied", "a"]).map((s) => s.time)).toEqual([500, 2000]);
    expect(steps([1], ["tied", "a"])[1]!.pitches).toEqual([62]);
  });
});

describe("playing", () => {
  it("waits for every note of a chord, in any order, and moves on", () => {
    const g = new Game([step(0, 60, 64), step(500, 67)]);
    expect(g.play(64, 0)).toBe("part");
    expect(g.waiting).toEqual([60]);
    expect(g.play(64, 1)).toBe("ignored");
    expect(g.play(60, 2)).toBe("right");
    expect(g.play(67, 3)).toBe("finished");
    expect(g.play(67, 4)).toBe("ignored");
    expect(g.score).toMatchObject({ right: 2, wrong: 0, streak: 2 });
  });
  it("stays where it is after a wrong note, and the streak ends", () => {
    const g = new Game([step(0, 60), step(500, 62)]);
    g.play(60, 0);
    expect(g.play(61, 100)).toBe("wrong");
    expect(g.at).toBe(1);
    expect(g.score).toMatchObject({ wrong: 1, streak: 0, best: 1 });
    expect(accuracy(g.score)).toBe(0.5);
  });
  it("gives more for a streak and for being quick", () => {
    const g = new Game(Array.from({ length: 12 }, (_, i) => step(i * 1000, 60)));
    g.play(60, 1000); // nothing to be quick after
    expect(g.score.points).toBe(100);
    g.play(60, 1500);
    expect(g.score.points).toBe(250);
    g.play(60, 9000);
    expect(g.score.points).toBe(350);
    for (let i = 3; i < 10; i++) g.play(60, 20000 + i * 5000);
    expect(g.score.streak).toBe(10);
    expect(g.score.points).toBe(350 + 600 + 200);
    expect([0, 9, 10, 35, 99].map(times)).toEqual([1, 1, 2, 4, 4]);
  });
  it("lets a microphone miss one note of a chord of three or more, but not of two", () => {
    expect([1, 2, 3, 4, 5, 6].map((n) => enough(n, true))).toEqual([1, 2, 2, 3, 4, 4]);
    const g = new Game([step(0, 60, 64, 67), step(1, 60, 64)]);
    g.play(60, 0, true);
    expect(g.play(67, 0, true)).toBe("right");
    expect(g.play(60, 0, true)).toBe("part");
  });
  it("skips, which costs, and goes elsewhere, which doesn't", () => {
    const g = new Game([step(0, 60), step(500, 62), step(1000, 64)]);
    expect(g.skip(0)).toBe("right");
    expect(g.score).toMatchObject({ skipped: 1, right: 0 });
    g.goTo(g.indexAt(1000), 0);
    expect(g.step!.pitches).toEqual([64]);
    expect(g.play(64, 0)).toBe("finished");
    expect(g.skip(0)).toBe("ignored");
    expect(g.indexAt(1e9)).toBe(2);
  });
  it("has nothing to do without notes", () => {
    const g = new Game([]);
    expect(g.finished).toBe(true);
    expect([g.play(60, 0), g.skip(0)]).toEqual(["ignored", "ignored"]);
  });
  it("gives stars by accuracy", () => {
    const s = (right: number, wrong: number) => stars({ points: 0, streak: 0, best: 0, right, wrong, skipped: 0, quick: 0 });
    expect([s(100, 5), s(80, 20), s(50, 50), s(1, 9), s(0, 0)]).toEqual([3, 2, 1, 0, 3]);
  });
});
