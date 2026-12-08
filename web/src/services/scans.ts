// Scans being uploaded and read, shown in a strip under the top bar.
//
// The server runs the job and owns its progress, so a refresh or another score on screen doesn't disturb it.
// The file itself stays in IndexedDB until its job ends: an upload cut off by a refresh, or a job lost when the
// app restarts, is sent again. The upload key makes that safe, since the server answers a known key with its job.

import { ApiError, api } from "./api";
import { el, h, setStatus } from "../core/dom";
import { state } from "../core/state";
import { libraryChanged, refreshLibrary } from "./library";
import { type ErrorAction, NO_STAFF, errorAction } from "./scanAction";
import type { ScoreMeta } from "./types";

export { errorAction };

interface Job {
  id: string;
  key: string;
  /** The kept file this job reads. */
  scoreId: string;
  name: string;
  status: "running" | "done" | "error";
  stage: string;
  page: number;
  pages: number;
  percent: number;
  error?: string;
  /** A printed reading found no staff. */
  noStaff?: boolean;
  /** Read as handwriting; the server doesn't say, so this tab remembers what it sent. */
  handwritten?: boolean;
  score?: ScoreMeta;
}

interface StoredFile {
  key: string;
  name: string;
  file: Blob;
  created: number;
  attempts: number;
  handwritten?: boolean;
}

interface Card {
  root: HTMLElement;
  name: HTMLElement;
  stage: HTMLElement;
  percent: HTMLElement;
  bar: HTMLElement;
  fill: HTMLElement;
  open: HTMLButtonElement;
  close: HTMLButtonElement;
}

const POLL_MS = 1000;
const MAX_ATTEMPTS = 3;
const KEEP_MS = 24 * 3600 * 1000;
/** The browser's own upload is the first tenth of the bar; the server reports the rest. */
const UPLOAD_SHARE = 10;

// ---------- files waiting for their job to end ----------

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open("sheet-piano", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("uploads", { keyPath: "key" });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function withStore<T>(mode: IDBTransactionMode, run: (s: IDBObjectStore) => IDBRequest<T>): Promise<T | undefined> {
  try {
    const db = await openDb();
    try {
      return await new Promise<T>((resolve, reject) => {
        const tx = db.transaction("uploads", mode);
        const req = run(tx.objectStore("uploads"));
        tx.oncomplete = () => resolve(req.result);
        tx.onerror = tx.onabort = () => reject(tx.error);
      });
    } finally {
      db.close();
    }
  } catch {
    return undefined; // private window or storage full: the scan still works, it just can't resume an upload
  }
}

const keepFile = (f: StoredFile) => withStore("readwrite", (s) => s.put(f));
const dropFile = (key: string) => withStore("readwrite", (s) => s.delete(key));
const keptFiles = async (): Promise<StoredFile[]> => (await withStore<StoredFile[]>("readonly", (s) => s.getAll())) ?? [];

// This tab started the scan while this score was open; it survives a refresh of the tab.
const origin = {
  set(key: string): void {
    try { sessionStorage.setItem(`scan:${key}`, state.id ?? ""); } catch { /* private mode */ }
  },
  get(key: string): string | null {
    try { return sessionStorage.getItem(`scan:${key}`); } catch { return null; }
  },
  drop(key: string): void {
    try { sessionStorage.removeItem(`scan:${key}`); } catch { /* private mode */ }
  },
};

// ---------- state ----------

const uploads = new Map<string, { name: string; percent: number }>();
const failed = new Map<string, { name: string; error: string }>();
const jobs = new Map<string, Job>();
const cards = new Map<string, Card>();
const dismissed = new Set<string>();
/** Keys of scans sent or read again as handwriting. */
const handwrittenKeys = new Set<string>();
/** When each upload last ended: a list fetched just before may not know its job yet. */
const sentAt = new Map<string, number>();
let openScore: (meta: ScoreMeta) => Promise<void> = async () => {};
let timer: ReturnType<typeof setTimeout> | undefined;
let polling = false;
let offline = false;
let running = "";

export function initScans(open: (meta: ScoreMeta) => Promise<void>): void {
  openScore = open;
  libraryChanged.on(refreshScans);
  document.addEventListener("visibilitychange", () => document.hidden || void poll());
  void poll();
}

export async function addScan(file: File, handwritten = false): Promise<void> {
  // Not randomUUID: browsers withhold it on plain http, which is how a tablet reaches the app
  const key = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
  origin.set(key);
  if (handwritten) handwrittenKeys.add(key);
  uploads.set(key, { name: file.name, percent: 0 });
  draw();
  await keepFile({ key, name: file.name, file, created: Date.now(), attempts: 1, handwritten });
  send(key, file.name, file, handwritten);
}

/** A score was renamed or deleted: its job on the strip may have changed or gone. */
export const refreshScans = (): void => void poll();

/** Read a scan the server kept, without sending the file again. */
export async function readAgain(scoreId: string, handwritten = false): Promise<void> {
  const job = await api<Job>(`/api/scores/${scoreId}/read`, {
    method: "POST",
    ...(handwritten ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify({ handwritten: true }) } : {}),
  });
  if (handwritten) handwrittenKeys.add(job.key);
  for (const [key, j] of jobs) if (j.scoreId === scoreId) jobs.delete(key);
  origin.set(job.key);
  jobs.set(job.key, job);
  draw();
  schedule();
  setTimeout(() => void poll(), 2 * POLL_MS); // in case a list fetched just before replaced this job
}

function send(key: string, name: string, file: Blob, handwritten = false): void {
  uploads.set(key, { name, percent: 0 });
  draw();
  const body = new FormData();
  body.append("file", file, name);
  if (handwritten) body.append("kind", "handwritten");
  const xhr = new XMLHttpRequest(); // fetch can't report upload progress
  xhr.open("POST", "/api/scans");
  xhr.setRequestHeader("X-Upload-Key", key);
  xhr.upload.onprogress = (e) => {
    if (!e.lengthComputable) return;
    uploads.set(key, { name, percent: (UPLOAD_SHARE * e.loaded) / e.total });
    draw();
  };
  xhr.onload = () => {
    uploads.delete(key);
    sentAt.set(key, Date.now());
    if (xhr.status >= 200 && xhr.status < 300) {
      jobs.set(key, JSON.parse(xhr.responseText) as Job);
    } else {
      let error = `The upload failed (${xhr.status}).`;
      try {
        const detail: unknown = (JSON.parse(xhr.responseText) as { detail?: unknown }).detail;
        if (typeof detail === "string") error = detail;
      } catch { /* not JSON */ }
      failed.set(key, { name, error });
      void dropFile(key);
    }
    draw();
    void poll();
  };
  xhr.onerror = () => {
    // The app is away; the kept file is sent again once it answers.
    uploads.delete(key);
    offline = true;
    draw();
    schedule();
  };
  xhr.send(body);
}

// ---------- following the jobs ----------

function schedule(): void {
  clearTimeout(timer);
  const active = offline || uploads.size > 0 || [...jobs.values()].some((j) => j.status === "running");
  if (active) timer = setTimeout(() => void poll(), POLL_MS);
}

async function poll(): Promise<void> {
  if (polling) return;
  polling = true;
  try {
    const list = await api<Job[]>("/api/scans");
    offline = false;
    jobs.clear();
    for (const j of list) if (!dismissed.has(j.key)) jobs.set(j.key, { ...j, handwritten: j.handwritten || handwrittenKeys.has(j.key) });
    await resume();
    for (const j of jobs.values()) {
      if (j.status === "running") continue;
      void dropFile(j.key);
      if (j.status === "done" && j.score) await maybeOpen(j, j.score);
    }
  } catch (e) {
    if (!(e instanceof ApiError)) offline = true;
  } finally {
    polling = false;
    draw();
    schedule();
    // The list of saved scores says which are being read
    const now = [...jobs.values()].map((j) => `${j.scoreId}${j.status}`).join();
    if (now !== running) void refreshLibrary();
    running = now;
  }
}

/** Send again what was cut off: kept files the server has no job for. */
async function resume(): Promise<void> {
  for (const f of await keptFiles()) {
    if (jobs.has(f.key) || uploads.has(f.key) || failed.has(f.key)) continue;
    if (Date.now() - (sentAt.get(f.key) ?? 0) < 5000) continue;
    if (dismissed.has(f.key) || Date.now() - f.created > KEEP_MS) {
      await dropFile(f.key);
    } else if (f.attempts >= MAX_ATTEMPTS) {
      failed.set(f.key, { name: f.name, error: "This scan was interrupted too often. Open the file again." });
      await dropFile(f.key);
    } else {
      await keepFile({ ...f, attempts: f.attempts + 1 });
      if (f.handwritten) handwrittenKeys.add(f.key);
      send(f.key, f.name, f.file, f.handwritten);
    }
  }
}

/** Open the result by itself only when that doesn't take the user away from anything. */
async function maybeOpen(job: Job, score: ScoreMeta): Promise<void> {
  const from = origin.get(job.key);
  if (from === null) return;
  origin.drop(job.key);
  if (from === (state.id ?? "") && el.audio.paused) await open(job, score);
}

async function open(job: Job, score: ScoreMeta): Promise<void> {
  dismiss(job.key);
  try {
    await openScore(score);
  } catch (e) {
    setStatus((e as Error).message, "error");
  }
}

function dismiss(key: string): void {
  const job = jobs.get(key);
  dismissed.add(key);
  jobs.delete(key);
  failed.delete(key);
  origin.drop(key);
  void dropFile(key);
  if (job) void api(`/api/scans/${job.id}`, { method: "DELETE" }).catch(() => undefined);
  draw();
}

// ---------- the strip ----------

function stageText(j: Job): string {
  if (j.status === "done") return "Ready";
  if (j.status === "error") {
    if (errorAction(j) === "handwriting") return `${NO_STAFF} If it's handwritten, read it as handwriting.`;
    return j.error ?? "This scan couldn't be read.";
  }
  if (offline) return "Waiting for the app…";
  switch (j.stage) {
    case "queued": return "Waiting for another scan";
    case "sending": case "starting": return "Preparing the pages";
    case "annotating": return "Looking for tempo and dynamics";
    default: return j.pages > 1 ? `Reading page ${j.page} of ${j.pages}` : "Reading the page";
  }
}

function makeCard(key: string): Card {
  const name = h("span", { class: "min-w-0 truncate text-sm font-bold" });
  const stage = h("span", { class: "min-w-0 flex-1 truncate text-xs text-ink-soft" });
  const percent = h("span", { class: "w-10 shrink-0 text-right text-sm font-bold tabular-nums text-accent-strong" });
  const open_ = h("button", { type: "button", class: "btn btn-primary h-8", textContent: "Open" });
  const close = h("button", { type: "button", class: "btn h-8", textContent: "Dismiss" });
  const fill = h("div", { class: "scan-fill" });
  const bar = h("div", { class: "scan-bar" }, fill);
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  open_.addEventListener("click", () => {
    const j = jobs.get(key);
    if (j?.score) void open(j, j.score);
    else if (j?.status === "error") {
      const again = errorAction(j) === "handwriting";
      void readAgain(j.scoreId, again).catch((e: Error) => setStatus(e.message, "error"));
    }
  });
  close.addEventListener("click", () => dismiss(key));
  const root = h("li", { class: "scan-card" },
    h("div", { class: "scan-line" }, name, stage, percent, open_, close), bar);
  return { root, name, stage, percent, bar, fill, open: open_, close };
}

function draw(): void {
  const rows: { key: string; name: string; stage: string; percent: number; status: Job["status"] }[] = [];
  for (const [key, u] of uploads) rows.push({ key, name: u.name, stage: "Uploading", percent: u.percent, status: "running" });
  for (const [key, j] of jobs) if (!uploads.has(key)) rows.push({ key, name: j.name, stage: stageText(j), percent: j.percent, status: j.status });
  for (const [key, f] of failed) rows.push({ key, name: f.name, stage: f.error, percent: 0, status: "error" });

  const keys = new Set(rows.map((r) => r.key));
  for (const [key, card] of cards) {
    if (keys.has(key)) continue;
    card.root.remove();
    cards.delete(key);
  }
  for (const r of rows) {
    let card = cards.get(r.key);
    if (!card) {
      card = makeCard(r.key);
      cards.set(r.key, card);
      el.scans.append(card.root);
    }
    const pct = Math.round(r.percent);
    card.name.textContent = card.name.title = r.name;
    card.stage.textContent = card.stage.title = r.stage;
    card.stage.classList.toggle("text-danger", r.status === "error");
    card.percent.textContent = r.status === "error" ? "" : `${pct}%`;
    card.bar.hidden = r.status === "error";
    card.bar.setAttribute("aria-valuenow", String(pct));
    card.bar.setAttribute("aria-label", `${r.name}: ${r.stage}`);
    card.fill.style.width = `${r.percent}%`;
    card.fill.classList.toggle("done", r.status === "done");
    const job = jobs.get(r.key);
    const action: ErrorAction = r.status === "error" && job ? errorAction(job) : null;
    const canRetry = action !== null;
    card.open.hidden = r.status !== "done" && !canRetry;
    card.open.textContent = action === "handwriting" ? "Read as handwriting" : canRetry ? "Try again" : "Open";
    card.close.hidden = r.status === "running";
  }
  el.scans.hidden = rows.length === 0;
}
