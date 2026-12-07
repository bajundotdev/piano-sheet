import { expect, it } from "vitest";

import { errorAction } from "./scanAction";

const failed = { status: "error" as const, error: "No staff found on this picture." };

it("offers handwriting when a printed reading finds no staff", () => {
  expect(errorAction({ ...failed, noStaff: true })).toBe("handwriting");
});

it("offers nothing more when handwriting finds no staff", () => {
  expect(errorAction({ ...failed, handwritten: true })).toBeNull();
  expect(errorAction({ ...failed, noStaff: true, handwritten: true })).toBeNull();
  expect(errorAction(failed)).toBeNull(); // a job that lost its flag, read as handwriting before a refresh
});

it("retries other errors", () => {
  expect(errorAction({ status: "error", error: "The ROG is away." })).toBe("retry");
  expect(errorAction({ status: "error", error: "The ROG is away.", handwritten: true })).toBe("retry");
});

const wrapped = {
  status: "error" as const,
  error:
    "ROG GPU OMR could not read this scan: ROG OMR failed (HTTP 422: No staff found on this picture. Try a clearer photo.)",
};

it("offers nothing when a wrapped server error says no staff was found", () => {
  expect(errorAction({ ...wrapped, handwritten: true })).toBeNull();
  expect(errorAction(wrapped)).toBeNull(); // flag lost after a refresh
  expect(errorAction({ ...wrapped, noStaff: true })).toBe("handwriting"); // printed path stays
});
