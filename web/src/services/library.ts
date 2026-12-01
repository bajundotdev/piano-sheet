// The scores kept on the server. Views watch `library`; only this module talks to the API about them.

import { event, signal } from "../core/signal";
import { store } from "../core/store";
import { api, postJson } from "./api";
import type { SavedScore, ScoreMeta } from "./types";

export interface Library {
  rows: SavedScore[];
  /** Nothing has been listed yet. */
  loading: boolean;
  problem: string;
}

export const library = signal<Library>({ rows: [], loading: true, problem: "" });
/** A score was renamed or removed here. */
export const renamed = signal<ScoreMeta | null>(null);
export const libraryChanged = event();

export async function refreshLibrary(): Promise<void> {
  try {
    library.set({ rows: await api<SavedScore[]>("/api/scores"), loading: false, problem: "" });
  } catch (e) {
    library.set({ ...library.get(), loading: false, problem: `The saved scores couldn't be listed: ${(e as Error).message}` });
  }
}

export async function renameScore(id: string, name: string): Promise<void> {
  const meta = await postJson<ScoreMeta>(`/api/scores/${id}`, { name }, "PATCH");
  library.set({ ...library.get(), rows: library.get().rows.map((r) => (r.id === id ? { ...r, name: meta.name } : r)) });
  renamed.set(meta);
  libraryChanged.emit();
}

export async function removeScore(id: string): Promise<void> {
  await api(`/api/scores/${id}`, { method: "DELETE" });
  library.set({ ...library.get(), rows: library.get().rows.filter((r) => r.id !== id) });
  libraryChanged.emit();
}

/** Hide a score from guests, or let them see it again. */
export async function shareScore(id: string, shared: boolean): Promise<void> {
  await postJson<ScoreMeta>(`/api/scores/${id}/shared`, { shared }, "PUT");
  library.set({ ...library.get(), rows: library.get().rows.map((r) => (r.id === id ? { ...r, shared } : r)) });
}

export const thumbUrl = (r: SavedScore): string => `/api/scores/${r.id}/thumb.svg`;

// ---------- when each was last opened on this device ----------

const KEPT = 200;

function read(): Map<string, number> {
  try {
    return new Map(JSON.parse(store.get("opened") ?? "[]") as [string, number][]);
  } catch {
    return new Map();
  }
}

export const opened = signal<ReadonlyMap<string, number>>(read());

export function markOpened(id: string): void {
  const next = [...opened.get()].filter(([x]) => x !== id);
  next.push([id, Date.now()]);
  opened.set(new Map(next.slice(-KEPT)));
  store.set("opened", JSON.stringify(next.slice(-KEPT)));
}
