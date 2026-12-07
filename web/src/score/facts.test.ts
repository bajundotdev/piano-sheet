import { expect, it } from "vitest";

import { factsOf } from "./facts";

const o = { key: "A minor", scan: true, expressive: true };

it("names the time signature the info has now", () => {
  expect(factsOf({ time: "17/8", measures: 3 }, o)).toEqual(["A minor", "17/8", "3 bars", "read from a scan"]);
  expect(factsOf({ time: "4/4", measures: 3 }, o)).toEqual(["A minor", "4/4", "3 bars", "read from a scan"]);
});
