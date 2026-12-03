import { describe, expect, it } from "vitest";

import { Game, accuracy, chainOf, enough, leeway, stars, stepsOf, times, type Step } from "./game-engine";

/** A short step: struck is enough. */
const step = (time: number, ...pitches: number[]): Step => ({
  time, pitches, ids: pitches.map(String), until: time + 100,
  notes: pitches.map((pitch) => ({ id: String(pitch), pitch, on: time, end: time + 100, chain: [String(pitch)] })),
});
/** A step whose notes sound for so long, then the next. */
const long = (time: number, length: number, ...pitches: number[]): Step => ({
  ...step(time, ...pitches), until: time + length,
  notes: pitches.map((pitch) => ({ id: String(pitch), pitch, on: time, end: time + length, chain: [String(pitch)] })),
});

describe("the steps of some staves", () => {
  const timemap = [
    { tstamp: 0, on: ["a", "x"] }, { tstamp: 500, on: ["b", "c"] }, { tstamp: 700 }, { tstamp: 1000, on: ["x2"] },
    { tstamp: 1500, on: ["tied"] }, { tstamp: 2000, on: ["a-rend2", "u1", "u2"] },
  ];
  const pitch: Record<string, number> = { a: 60, x: 40, b: 67, c: 64, x2: 41, tied: 64, "a-rend2": 60, u1: 62, u2: 62 };
  const staff = (id: string) => (id.startsWith("x") ? 2 : 1);
  const steps = (staves: number[], held: string[] = []) =>
    stepsOf(timemap, new Set(staves), { pitchOf: (id) => pitch[id], staffOf: staff, held: new Set(held) });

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
    expect([1, 2, 3].map((n) => enough(n, "keys"))).toEqual([1, 2, 3]);
    expect([1, 2, 3].map((n) => enough(n, "voice"))).toEqual([1, 1, 1]);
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
    const s = (right: number, wrong: number) => stars({ points: 0, streak: 0, best: 0, right, wrong, skipped: 0, quick: 0, short: 0 });
    expect([s(100, 5), s(80, 20), s(50, 50), s(1, 9), s(0, 0)]).toEqual([3, 2, 1, 0, 3]);
  });
});

describe("how long notes sound", () => {
  const timemap = [
    { tstamp: 0, on: ["a"] }, { tstamp: 1000, on: ["b"] }, { tstamp: 2000, on: ["b2"] }, { tstamp: 4000, on: ["c"] },
    { tstamp: 4500 }, { tstamp: 6000, on: ["d"] },
  ];
  const pitch: Record<string, number> = { a: 60, b: 62, b2: 62, c: 64, d: 65 };
  const off: Record<string, number> = { a: 1000, b: 2000, b2: 4000, c: 4500, d: 6500 };
  const joins: Record<string, string> = { b: "b2" };
  const list = stepsOf(timemap, new Set([1]), {
    pitchOf: (id) => pitch[id.replace(/-rend\d+$/, "")], staffOf: () => 1, held: new Set(["b2"]),
    follow: (id) => joins[id], offOf: (id) => off[id],
  });

  it("joins a tie into one note, to the end of the last", () => {
    expect(chainOf("b", (id) => joins[id])).toEqual(["b", "b2"]);
    expect(list.map((s) => [s.time, s.until, s.notes[0]!.end])).toEqual([[0, 1000, 1000], [1000, 4000, 4000], [4000, 4500, 4500], [6000, 6500, 6500]]);
  });

  it("waits until a long note is held for its length, less a little", () => {
    expect(leeway(3000)).toBe(450);
    expect(leeway(200)).toBe(200);
    expect(leeway(3000, "piano")).toBe(550);
    const g = new Game(list);
    expect(g.play(60, 0)).toBe("held");
    expect(g.update(500, () => true)).toBe("ignored");
    expect(g.update(900, () => true)).toBe("right"); // 100 ms short is within the 250 allowed
    expect(g.play(62, 1000)).toBe("held");
    expect(g.update(2000, () => true)).toBe("ignored");
    expect(g.progress(g.holding.get(62)!)).toBeCloseTo(1 / 3);
    expect(g.update(3000, () => true)).toBe("ignored");
    expect(g.update(3600, () => true)).toBe("right");
    expect(g.score.right).toBe(2);
  });

  it("asks again for a note let go too soon", () => {
    const g = new Game(list);
    g.goTo(1, 0);
    g.play(62, 0);
    g.update(1000, () => true);
    expect(g.update(1100, () => false)).toBe("short");
    expect(g.at).toBe(1);
    expect(g.waiting).toEqual([62]);
    expect(g.score).toMatchObject({ short: 1, streak: 0, right: 0 });
    expect(g.play(62, 2000)).toBe("held");
    expect(g.update(5000, () => true)).toBe("right");
  });

  it("goes as fast as the speed the score is played at", () => {
    const g = new Game([long(0, 2000, 60), step(2000, 62)]);
    g.speed = 0.5; // 4000 ms as played, less 550
    g.play(60, 0);
    expect(g.update(3000, () => true)).toBe("ignored");
    expect(g.update(3500, () => true)).toBe("right");
  });

  it("holds a note on while others are played over it, and counts it if it stops too soon", () => {
    const steps: Step[] = [
      { ...long(0, 500, 48, 60), notes: [{ id: "x", pitch: 48, on: 0, end: 2000, chain: ["x"] }, { id: "y", pitch: 60, on: 0, end: 500, chain: ["y"] }] },
      long(500, 500, 62), long(1000, 1000, 64), step(2000, 65),
    ];
    const g = new Game(steps);
    g.play(48, 0);
    expect(g.play(60, 0)).toBe("held");
    expect(g.update(400, () => true)).toBe("right");
    expect([...g.holding.keys()]).toEqual([48]);
    expect(g.play(48, 450)).toBe("ignored");
    g.play(62, 500);
    expect(g.update(1000, () => true)).toBe("right");
    g.play(64, 1000);
    expect(g.update(1200, (p) => p !== 48)).toBe("short"); // let go with 800 of 2000 ms still to sound
    expect(g.at).toBe(2); // it goes on, as the note was struck before
    expect(g.update(2000, () => true)).toBe("right");
    expect(g.score).toMatchObject({ right: 3, short: 1 });
  });

  it("lets a voice sing one note of a chord, and the microphone stop hearing a note a little late", () => {
    const g = new Game([long(0, 1000, 60, 64, 67), step(1000, 62)]);
    expect(g.play(64, 0, "voice")).toBe("held");
    expect(g.update(550, () => true)).toBe("ignored");
    expect(g.update(560, () => false)).toBe("short");
    g.play(64, 1000, "voice");
    expect(g.update(1600, () => true)).toBe("ignored");
    expect(g.update(1660, () => true)).toBe("right"); // within 1000 less 350
  });
});
