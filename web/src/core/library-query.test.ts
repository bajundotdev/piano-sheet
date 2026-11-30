import { expect, it } from "vitest";

import type { SavedScore } from "../services/types";
import { query, recent, type Query } from "./library-query";

const row = (id: string, name: string, created: string, more: Partial<SavedScore> = {}): SavedScore =>
  ({ id, name, created, format: "musicxml", origin: "upload", status: "ready", ...more });
const rows = [
  row("a", "Psalm 121", "2026-11-01", { scan: "source.pdf" }),
  row("b", "Ávé Verum 10", "2026-11-03"),
  row("c", "Ave verum 9", "2026-11-02", { format: "abc" }),
];
const ids = (q: Partial<Query>, opened?: Map<string, number>) =>
  query(rows, { find: "", kind: "all", sort: "added", ...q }, opened).map((r) => r.id);

it("sorts by when they were added, opened or by name with numbers", () => {
  expect(ids({})).toEqual(["b", "c", "a"]);
  expect(ids({ sort: "opened" }, new Map([["a", 5], ["c", 9]]))).toEqual(["c", "a", "b"]);
  expect(ids({ sort: "name" })).toEqual(["c", "b", "a"]);
});
it("finds every word, without accents or case", () => {
  expect(ids({ find: " VERUM ave" })).toEqual(["b", "c"]);
  expect(ids({ find: "psalm 9" })).toEqual([]);
});
it("filters by kind", () => {
  expect(ids({ kind: "scan" })).toEqual(["a"]);
  expect(ids({ kind: "abc" })).toEqual(["c"]);
  expect(ids({ kind: "notation" })).toEqual(["b"]);
});
it("doesn't change the list it was given", () => {
  const before = rows.map((r) => r.id);
  expect(recent(rows, new Map([["a", 1]]), 2).map((r) => r.id)).toEqual(["a", "b"]);
  expect(rows.map((r) => r.id)).toEqual(before);
});
