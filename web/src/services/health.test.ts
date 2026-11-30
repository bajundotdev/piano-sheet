import { expect, it } from "vitest";

import { describeWorker } from "./health";

it("says whether the ROG is there", () => {
  expect(describeWorker(null).text).toBe("Local engine");
  expect(describeWorker({ configured: true, online: false, error: "timeout" })).toMatchObject({ tone: "warm", title: "timeout" });
  expect(describeWorker({ configured: true, online: true, gpu: "RTX 2070", models: ["homr"], latencyMs: 8.4 })).toMatchObject({
    tone: "ok", text: "ROG GPU · Online (8 ms)", detail: "RTX 2070 · homr",
  });
  expect(describeWorker({ configured: true, online: true }, true).text).toMatch(/Checking/);
});
