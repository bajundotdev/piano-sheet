// Scores kept on the server: the Saved menu, and the latest few on the empty page.

import { api, postJson } from "./api";
import { el, h, setStatus } from "./dom";
import { readAgain, refreshScans } from "./scans";
import { state } from "./state";
import type { SavedScore, ScoreMeta } from "./types";

const RECENT = 4;
const FORMATS: Record<string, string> = { musicxml: "MusicXML", mxl: "MusicXML", abc: "ABC", mei: "MEI", humdrum: "Humdrum" };
const when = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const plain = (s: string): string => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

let rows: SavedScore[] = [];
/** The row being renamed or about to be deleted. */
let busy: { id: string; task: "rename" | "delete" } | null = null;
let openScore: (meta: ScoreMeta) => Promise<void> = async () => {};

export async function initSaved(open: (meta: ScoreMeta) => Promise<void>): Promise<void> {
  openScore = open;
  el.savedMenu.addEventListener("toggle", (e) => {
    if ((e as ToggleEvent).newState !== "open") return;
    el.savedSearch.value = "";
    busy = null;
    void refresh();
  });
  el.savedSearch.addEventListener("input", () => {
    busy = null;
    draw();
  });
  await refresh();
}

async function refresh(): Promise<void> {
  try {
    rows = await api<SavedScore[]>("/api/scores");
    draw();
    drawRecent();
  } catch (e) {
    note(`The saved scores couldn't be listed: ${(e as Error).message}`);
  }
}

function note(text: string): void {
  el.savedNote.textContent = text;
  el.savedNote.hidden = !text;
}

async function choose(row: SavedScore): Promise<void> {
  try {
    if (row.status === "unread") {
      await readAgain(row.id);
      return;
    }
    setStatus(`Opening ${row.name}…`, "busy");
    await openScore(await api<ScoreMeta>(`/api/scores/${row.id}`));
  } catch (e) {
    setStatus((e as Error).message, "error");
  }
}

function describe(row: SavedScore): string {
  if (row.status === "reading") return "Being read now";
  if (row.status === "unread") return row.error ? "Couldn't be read. Choose it to try again." : "Not read yet. Choose it to read it.";
  const kind = row.scan ? `Scan (${row.scan.split(".").pop()?.toUpperCase() ?? ""})` : FORMATS[row.format] ?? row.format;
  return `${kind}, ${when.format(new Date(row.created))}`;
}

const PENCIL = '<path d="M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4"/>';
const BIN = '<path d="M5 7h14M10 7V4.5h4V7M7 7l1 13h8l1-13M10.5 11v5M13.5 11v5"/>';

function tool(label: string, path: string, act: () => void): HTMLButtonElement {
  const b = h("button", { type: "button", class: "saved-tool", title: label });
  b.setAttribute("aria-label", label);
  b.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
  b.addEventListener("click", act);
  return b;
}

/** Start or end renaming or deleting a row, keeping the keyboard focus on it. */
function setBusy(next: typeof busy): void {
  const id = next?.id ?? busy?.id;
  busy = next;
  draw();
  const row = el.savedList.querySelector<HTMLElement>(`[data-id="${id}"]`);
  const target = row?.querySelector<HTMLElement>("input") ?? row?.querySelector<HTMLElement>("button");
  (target ?? el.savedSearch).focus();
  if (target instanceof HTMLInputElement) target.select();
}

function onEscape(node: HTMLElement): void {
  node.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.preventDefault(); // leaves the menu open
    e.stopPropagation();
    setBusy(null);
  });
}

function renameForm(r: SavedScore): HTMLElement {
  const input = h("input", { type: "text", class: "input", value: r.name, maxLength: 120, required: true });
  input.setAttribute("aria-label", `New name for ${r.name}`);
  const cancel = h("button", { type: "button", class: "btn" }, "Cancel");
  cancel.addEventListener("click", () => setBusy(null));
  const form = h("form", { class: "flex items-center gap-2 px-1.5 py-2" },
    input, h("button", { type: "submit", class: "btn btn-primary" }, "Rename"), cancel);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const name = input.value.trim();
    if (name) void rename(r, name);
  });
  onEscape(form);
  return form;
}

function deleteForm(r: SavedScore): HTMLElement {
  const cancel = h("button", { type: "button", class: "btn" }, "Cancel");
  cancel.addEventListener("click", () => setBusy(null));
  const yes = h("button", { type: "button", class: "btn border-danger text-danger" }, "Delete");
  yes.addEventListener("click", () => {
    yes.disabled = true;
    void remove(r);
  });
  const box = h("div", { class: "px-3 py-2" },
    h("p", { class: "truncate font-semibold", title: r.name }, r.name),
    h("p", { class: "text-xs text-ink-soft" }, r.scan ? "Delete it and its uploaded file? This can't be undone." : "Delete it? This can't be undone."),
    h("div", { class: "mt-2 flex gap-2" }, cancel, yes));
  onEscape(box);
  return box;
}

async function rename(r: SavedScore, name: string): Promise<void> {
  try {
    const meta = await postJson<ScoreMeta>(`/api/scores/${r.id}`, { name }, "PATCH");
    if (state.id === r.id) {
      state.meta = meta;
      el.title.textContent = meta.name;
      document.title = `${meta.name} · Sheet Piano`;
    }
    r.name = meta.name;
    setBusy(null);
    drawRecent();
    refreshScans();
  } catch (e) {
    setStatus((e as Error).message, "error");
    note(`It couldn't be renamed: ${(e as Error).message}`);
  }
}

async function remove(r: SavedScore): Promise<void> {
  try {
    await api(`/api/scores/${r.id}`, { method: "DELETE" });
  } catch (e) {
    setBusy(null);
    setStatus((e as Error).message, "error");
    note(`It couldn't be deleted: ${(e as Error).message}`);
    return;
  }
  if (state.id === r.id) {
    history.replaceState(null, "", location.pathname);
    location.reload(); // back to the empty page
    return;
  }
  rows = rows.filter((x) => x.id !== r.id);
  setBusy(null);
  drawRecent();
  refreshScans();
}

function rowOf(r: SavedScore): HTMLElement {
  const b = h("button", { type: "button", class: "menu-item min-w-0 flex-1 flex-col items-start gap-0 disabled:opacity-60", title: r.error ?? r.name, disabled: r.status === "reading" },
    h("span", { class: "w-full truncate font-semibold" }, r.name),
    h("span", { class: `w-full truncate text-xs ${r.status === "unread" ? "text-danger" : "text-ink-soft"}` }, describe(r)));
  b.addEventListener("click", () => void choose(r));
  const row = h("div", { class: "flex items-center" }, b, tool(`Rename ${r.name}`, PENCIL, () => setBusy({ id: r.id, task: "rename" })));
  if (r.status !== "reading") row.append(tool(`Delete ${r.name}`, BIN, () => setBusy({ id: r.id, task: "delete" })));
  return row;
}

function draw(): void {
  const words = plain(el.savedSearch.value).split(/\s+/).filter(Boolean);
  const found = rows.filter((r) => words.every((w) => plain(r.name).includes(w)));
  el.savedList.replaceChildren(
    ...found.map((r) => {
      const task = busy?.id === r.id ? busy.task : null;
      const node = task === "rename" ? renameForm(r) : task === "delete" ? deleteForm(r) : rowOf(r);
      node.dataset.id = r.id;
      return node;
    }),
  );
  note(found.length ? "" : rows.length ? "No saved score has that name." : "Files you open are kept here, so you can open them again.");
}

function drawRecent(): void {
  const recent = rows.filter((r) => r.status === "ready").slice(0, RECENT);
  if (!el.emptySavedBox.isConnected) return; // a score has taken the empty page's place
  el.emptySaved.replaceChildren(
    ...recent.map((r) => {
      const b = h("button", { type: "button", class: "chip max-w-full", title: r.name }, h("span", { class: "truncate" }, r.name));
      b.addEventListener("click", () => void choose(r));
      return b;
    }),
  );
  el.emptySavedBox.hidden = recent.length === 0;
}
