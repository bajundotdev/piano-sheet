import { expect, it, vi } from "vitest";

vi.mock("../core/dom", () => ({ el: {}, h: () => ({}) }));
vi.mock("./colours", () => ({ markGuessed: () => {} }));

const { aType, describeGuess, sortGuesses } = await import("./guesses");
type Guess = Parameters<typeof describeGuess>[0];

const guess = (g: Partial<Guess>): Guess => ({ id: "n1", bar: 3, index: 2, part: 1, reason: "unsure", suggest: null, ...g });

it("describes a time signature that may be misread", () =>
  expect(describeGuess(guess({ reason: "meter", id: null }))).toBe("The time signature may be misread. Check it."));

it("describes a missing stem that a note value fills", () =>
  expect(describeGuess(guess({ reason: "stem", suggest: { type: "half", dots: 0 } }))).toBe("Bar 3: no stem. A half fills the bar."));

it("says an eighth, not a eighth", () => {
  expect(describeGuess(guess({ reason: "stem", suggest: { type: "eighth", dots: 0 } }))).toBe("Bar 3: no stem. An eighth fills the bar.");
  expect(aType("eighth")).toBe("an eighth");
  expect(aType("quarter")).toBe("a quarter");
  expect(aType("half")).toBe("a half");
});

it("describes a missing stem that nothing fills", () =>
  expect(describeGuess(guess({ reason: "stem", suggest: { type: "quarter", dots: 0, fits: false } }))).toBe(
    "Bar 3: no stem. Nothing fills the bar, so it's a quarter for now.",
  ));

it("describes a note the reader wasn't sure of", () =>
  expect(describeGuess(guess({ reason: "unsure" }))).toBe("Bar 3: the reader wasn't sure of this note."));

it("test guesses sort meter first", () => {
  const list = [
    guess({ reason: "unsure", bar: 1 }), guess({ reason: "stem", bar: 5 }), guess({ reason: "meter", bar: 4 }), guess({ reason: "stem", bar: 2 }),
  ];
  expect(sortGuesses(list).map((g) => `${g.reason}${g.bar}`)).toEqual(["meter4", "stem2", "stem5", "unsure1"]);
});
