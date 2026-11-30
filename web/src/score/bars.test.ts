import { expect, it, vi } from "vitest";

vi.mock("../core/dom", () => ({ el: {}, setStatus: () => undefined }));
vi.mock("../core/router", () => ({ route: { get: () => ({ screen: "score" }) } }));
const { findBar } = await import("./bars");

const list = [1, 2, 3, 1, 2].map((n, i) => ({ id: `m${i}`, n }));

it("finds a bar by its number", () => expect(findBar(list, 3, null)?.id).toBe("m2"));
it("takes the next of two with the same number, and goes round", () => {
  expect(findBar(list, 2, null)?.id).toBe("m1");
  expect(findBar(list, 2, "m1")?.id).toBe("m4");
  expect(findBar(list, 2, "m4")?.id).toBe("m1");
});
it("goes to the nearest there is", () => {
  expect(findBar(list, 99, null)?.id).toBe("m2");
  expect(findBar(list, 0, null)?.id).toBe("m0");
  expect(findBar([], 1, null)).toBeNull();
});
