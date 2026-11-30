import { expect, it, vi } from "vitest";

import { commandFor, keyLabel, register, run } from "./commands";

const press = (key: string, code = "", shiftKey = false) => ({ key, code, shiftKey });
let there = true;
const play = vi.fn();
register(
  { id: "play", title: "Play", group: "Playback", keys: ["Space"], when: () => there, run: play },
  { id: "zoom", title: "Larger", group: "Score", keys: ["+", "="], run: vi.fn() },
  { id: "keys", title: "Keys", group: "Score", keys: ["k"], run: vi.fn() },
  { id: "note", title: "Only listed", group: "While editing", hint: "A", keys: ["a"] },
);

it("finds a command by key, by code and in either case", () => {
  expect(commandFor(press(" ", "Space"))?.id).toBe("play");
  expect(commandFor(press("+", "Equal", true))?.id).toBe("zoom");
  expect(commandFor(press("K", "KeyK", true))?.id).toBe("keys");
  expect(commandFor(press("q"))).toBeUndefined();
});

it("leaves out what can't be done now and what is only listed", () => {
  there = false;
  expect(commandFor(press(" ", "Space"))).toBeUndefined();
  expect(run("play")).toBe(false);
  expect(play).not.toHaveBeenCalled();
  there = true;
  expect(run("play")).toBe(true);
  expect(commandFor(press("a"))).toBeUndefined();
  expect(run("note")).toBe(false);
  expect(run("unknown")).toBe(false);
});

it("refuses two commands of one name", () => expect(() => register({ id: "play", title: "", group: "" })).toThrow(/Two commands/));

it("names keys", () => expect(["Space", "k", "ArrowLeft", "shift+x"].map(keyLabel)).toEqual(["Space", "K", "←", "Shift X"]));
