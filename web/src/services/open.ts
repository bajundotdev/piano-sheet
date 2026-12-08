// The ways to open a score. How it is shown is the score screen's business.

import { setStatus } from "../core/dom";
import { NEW_ABC } from "../core/music";
import { api, postJson } from "./api";
import { refreshLibrary } from "./library";
import { addScan, readAgain } from "./scans";
import type { Sample, SavedScore, ScoreMeta } from "./types";

type Show = (meta: ScoreMeta) => Promise<void>;
let show: Show = async () => undefined;

export const initOpen = (how: Show): void => {
  show = how;
};

/** Say what went wrong instead of throwing. */
async function attempt(message: string, task: () => Promise<void>): Promise<boolean> {
  if (message) setStatus(message, "busy");
  try {
    await task();
    return true;
  } catch (e) {
    setStatus((e as Error).message, "error");
    return false;
  }
}

export const SCAN = /\.(png|jpe?g|pdf)$/i;

export async function openFile(file: File, handwritten = false): Promise<void> {
  if (SCAN.test(file.name)) return addScan(file, handwritten);
  await attempt(`Opening ${file.name}…`, async () => {
    const body = new FormData();
    body.append("file", file);
    await show(await api<ScoreMeta>("/api/scores/upload", { method: "POST", body }));
    void refreshLibrary();
  });
}

export async function openSaved(row: SavedScore): Promise<void> {
  if (row.status === "reading") return;
  await attempt(row.status === "unread" ? "" : `Opening ${row.name}…`, async () => {
    if (row.status === "unread") {
      await readAgain(row.id);
      void refreshLibrary();
    } else await show(await api<ScoreMeta>(`/api/scores/${row.id}`));
  });
}

/** Returns whether there is such a score. */
export const openById = (id: string): Promise<boolean> =>
  attempt("", async () => show(await api<ScoreMeta>(`/api/scores/${id}`)));

export const openSample = (file: string): Promise<boolean> =>
  attempt("Opening sample…", async () => show(await api<ScoreMeta>(`/api/samples/${encodeURIComponent(file)}`, { method: "POST" })));

export const newTune = (): Promise<boolean> =>
  attempt("", async () => {
    await show(await postJson<ScoreMeta>("/api/scores/text", { text: NEW_ABC, format: "abc", name: "New tune" }));
    void refreshLibrary();
  });

export const samples = (): Promise<Sample[]> => api<Sample[]>("/api/samples");
