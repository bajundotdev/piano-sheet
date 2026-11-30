// Finding, sorting and filtering the saved scores. Pure, so the views stay small and this is tested.

import type { SavedScore } from "../services/types";

export type Kind = "all" | "scan" | "notation" | "abc";
export type Sort = "opened" | "added" | "name";

export interface Query {
  find: string;
  kind: Kind;
  sort: Sort;
}

export const KINDS: Record<Kind, string> = { all: "All kinds", scan: "Scans", notation: "MusicXML and MEI", abc: "ABC tunes" };
export const SORTS: Record<Sort, string> = { opened: "Recently opened", added: "Recently added", name: "Name" };

export const plain = (s: string): string => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

const kindOf = (s: SavedScore): Kind => (s.scan ? "scan" : s.format === "abc" ? "abc" : "notation");

type Order = (a: SavedScore, b: SavedScore) => number;
const added: Order = (a, b) => b.created.localeCompare(a.created);

/** How each sort orders two scores; `opened` is when this device last opened them. */
const orders = (opened: ReadonlyMap<string, number>): Record<Sort, Order> => ({
  added,
  opened: (a, b) => (opened.get(b.id) ?? 0) - (opened.get(a.id) ?? 0) || added(a, b),
  name: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" }) || added(a, b),
});

export function query(rows: readonly SavedScore[], q: Query, opened: ReadonlyMap<string, number> = new Map()): SavedScore[] {
  const words = plain(q.find).split(/\s+/).filter(Boolean);
  return rows
    .filter((r) => (q.kind === "all" || kindOf(r) === q.kind) && words.every((w) => plain(r.name).includes(w)))
    .sort(orders(opened)[q.sort]);
}

export const recent = (rows: readonly SavedScore[], opened: ReadonlyMap<string, number>, count: number): SavedScore[] =>
  query(rows, { find: "", kind: "all", sort: "opened" }, opened).slice(0, count);
