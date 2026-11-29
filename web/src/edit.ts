// Correcting notes on the sheet: choose a note or rest, then drag it, use the keys or the buttons, or press a piano key.
// The server changes the MusicXML; the sheet is drawn again and the piano is rendered anew when it is next played.

import { api, postJson } from "./api";
import { el, h, setStatus } from "./dom";
import { hidePrint, printWanted, showPrint, togglePrint } from "./printed";
import { state } from "./state";
import type { ScoreInfo, ScoreMeta } from "./types";

interface EditState {
  undo: number;
  redo: number;
  checkBars: NonNullable<ScoreInfo["checkBars"]>;
  selected?: string;
  changed?: boolean;
}

interface Hooks {
  /** Draw again without touching the audio. */
  redraw: () => Promise<void>;
  /** Draw again and render the piano; play when ready. */
  withAudio: (play: boolean) => Promise<void>;
  hear: (pitch: number, staff: number) => void;
  seek: (ms: number) => void;
  checks: () => void;
  plainPitch: () => void;
}

let hooks: Hooks;
let on = false;
let selected: string | null = null;
let counts = { undo: 0, redo: 0 };
let busy: Promise<unknown> = Promise.resolve();
let tools: Record<string, HTMLButtonElement> = {};
let noteLine: HTMLParagraphElement;

const TYPES = ["whole", "half", "quarter", "eighth", "16th", "32nd"] as const;
const NAMES = ["Whole", "Half", "Quarter", "Eighth", "Sixteenth", "Thirty-second"];

export const isEditing = (): boolean => on;

/** Scans and other MusicXML can be corrected; ABC has its own editor. */
const editable = (meta: ScoreMeta | null): boolean => Boolean(meta && /\.(musicxml|xml)$/i.test(meta.source));

// ---------- turning it on and off ----------

export function editScoreChanged(): void {
  if (on) stop();
  el.editBtn.disabled = !editable(state.meta);
}

async function start(): Promise<void> {
  if (on || !state.id || !editable(state.meta)) return;
  el.audio.pause();
  try {
    const s = await api<EditState>(`/api/scores/${state.id}/edit`, { method: "POST" });
    on = true;
    hooks.plainPitch();
    el.editBtn.setAttribute("aria-pressed", "true");
    el.editBar.hidden = false;
    el.score.classList.add("editing");
    if (s.changed) await hooks.redraw();
    take(s);
    showSelection();
  } catch (e) {
    setStatus((e as Error).message, "error");
  }
}

function stop(): void {
  on = false;
  selected = null;
  el.editBtn.setAttribute("aria-pressed", "false");
  el.editBar.hidden = true;
  el.score.classList.remove("editing");
  clearMarks();
  hidePrint();
}

async function finish(): Promise<void> {
  stop();
  if (state.audioStale) await hooks.withAudio(false);
}

function take(s: EditState): void {
  counts = { undo: s.undo, redo: s.redo };
  state.info = { ...(state.info ?? {}), checkBars: s.checkBars };
  hooks.checks();
}

// ---------- making a change ----------

/** One after the other: a key held down makes several changes. */
function queue(run: () => Promise<void>): Promise<void> {
  const next = busy.then(run, run).catch((e: Error) => setStatus(e.message, "error"));
  busy = next;
  return next;
}

function change(op: string, value: number | string | null = null, sound = true): void {
  void queue(async () => {
    const id = state.id;
    if (!on || !selected || !id) return;
    const s = await postJson<EditState>(`/api/scores/${id}/edit/note`, { note: selected, op, value });
    if (id !== state.id) return;
    state.audioStale = true;
    selected = s.selected ?? selected;
    await hooks.redraw();
    take(s);
    showSelection();
    setStatus("");
    if (sound) play();
  });
}

function stepHistory(which: "undo" | "redo"): void {
  void queue(async () => {
    const id = state.id;
    if (!on || !id || !counts[which]) return;
    const s = await api<EditState>(`/api/scores/${id}/edit/${which}`, { method: "POST" });
    state.audioStale = true;
    await hooks.redraw();
    take(s);
    showSelection();
  });
}

function resetBar(): void {
  const index = barIndex();
  if (index < 0) return;
  void queue(async () => {
    const s = await api<EditState>(`/api/scores/${state.id}/edit/bar/${index}/reset`, { method: "POST" });
    state.audioStale = true;
    await hooks.redraw();
    take(s);
    showSelection();
  });
}

function play(): void {
  const pitch = selected ? state.pitches[selected] : undefined;
  if (selected && pitch !== undefined) hooks.hear(pitch, state.noteStaff[selected] ?? 1);
}

/** A key of the on-screen piano while a note is chosen gives it that pitch. Returns whether it did. */
export function editPitch(midi: number): boolean {
  if (!on || !selected) return false;
  change("midi", midi, false);
  return true;
}

// ---------- the selection ----------

const notesOnSheet = (): SVGGElement[] => [...el.score.querySelectorAll<SVGGElement>("g.note, g.rest, g.mRest")];
const nodeOf = (id: string | null): SVGGElement | null =>
  id ? el.score.querySelector<SVGGElement>(`[data-id="${CSS.escape(id)}"]`) : null;

function headBox(node: SVGGElement): DOMRect {
  return (node.querySelector(".notehead") ?? node).getBoundingClientRect();
}

/** The note or rest at a point, or the nearest one within reach of a finger. */
function noteAt(x: number, y: number, reach: number): SVGGElement | null {
  let best: SVGGElement | null = null;
  let least = reach;
  for (const node of notesOnSheet()) {
    const b = headBox(node);
    const d = Math.hypot(Math.max(b.left - x, 0, x - b.right), Math.max(b.top - y, 0, y - b.bottom));
    if (d < least) {
      least = d;
      best = node;
      if (d === 0) break;
    }
  }
  return best;
}

function clearMarks(): void {
  for (const n of el.score.querySelectorAll(".edit-selected")) n.classList.remove("edit-selected");
}

function select(id: string | null, sound = false): void {
  selected = id;
  showSelection();
  if (sound) play();
}

function showSelection(): void {
  clearMarks();
  const node = nodeOf(selected);
  if (!node) selected = null;
  node?.classList.add("edit-selected");
  const measure = node?.closest<SVGGElement>("g.measure");
  const isRest = node ? !node.classList.contains("note") : false;
  for (const [name, b] of Object.entries(tools)) {
    if (name === "undo") b.disabled = !counts.undo;
    else if (name === "redo") b.disabled = !counts.redo;
    else if (name === "next") b.disabled = !state.info?.checkBars?.length;
    else if (name === "print") b.setAttribute("aria-pressed", String(printWanted()));
    else if (name !== "done") b.disabled = !node || (isRest && ["step-up", "step-down", "sharp", "flat", "natural", "tie"].includes(name));
  }
  const i = barIndex();
  const wrong = state.info?.checkBars?.find((b) => b.index === i);
  const bar = measure?.dataset.id ? state.measureNo.get(measure.dataset.id) : undefined;
  noteLine.toggleAttribute("data-bad", Boolean(wrong));
  noteLine.textContent = !node
    ? "Choose a note or a rest."
    : wrong
      ? `Bar ${bar ?? ""}: ${wrong.parts.map((p) => `part ${p.part} has ${p.got} instead of ${p.want}`).join(", ")}`
      : `Bar ${bar ?? ""} adds up.`;
  showPrint(node ? { bar: i, staff: staffNumber(node), name: bar === undefined ? "" : String(bar) } : null);
  if (measure) {
    const r = measure.getBoundingClientRect();
    const d = el.desk.getBoundingClientRect();
    if (r.bottom < d.top + 20 || r.top > d.bottom - 20) measure.scrollIntoView({ block: "center" });
  }
}

function barIndex(): number {
  const measure = nodeOf(selected)?.closest("g.measure");
  return measure ? [...el.score.querySelectorAll("g.measure")].indexOf(measure) : -1;
}

/** The next or previous note of the same staff. */
function move(by: number): void {
  const node = nodeOf(selected);
  const staff = node ? staffNumber(node) : 1;
  const line = notesOnSheet().filter((n) => staffNumber(n) === staff);
  const i = node ? line.indexOf(node) : -1;
  const next = line[i + by];
  if (next) select(next.dataset.id ?? null, true);
}

function staffNumber(node: SVGGElement): number {
  const staff = node.closest("g.staff");
  const measure = staff?.closest("g.measure");
  return staff && measure ? [...measure.querySelectorAll(":scope > g.staff")].indexOf(staff) : 0;
}

function nextToCheck(): void {
  const list = state.info?.checkBars ?? [];
  const now = barIndex();
  const bar = list.find((b) => b.index > now) ?? list[0];
  if (!bar) return;
  const measure = el.score.querySelectorAll<SVGGElement>("g.measure")[bar.index];
  const staves = measure ? [...measure.querySelectorAll<SVGGElement>(":scope > g.staff")] : [];
  const first = (staves[(bar.parts[0]?.part ?? 1) - 1] ?? staves[0])?.querySelector<SVGGElement>("g.note, g.rest, g.mRest");
  if (first) select(first.dataset.id ?? null);
  measure?.scrollIntoView({ block: "center" });
}

// ---------- dragging ----------

/** Half the distance between two staff lines on screen: one step up or down. */
function stepHeight(node: SVGGElement): number {
  const lines = [...(node.closest("g.staff")?.querySelectorAll<SVGPathElement>(":scope > path") ?? [])].slice(0, 5);
  const ys = lines.map((l) => l.getBoundingClientRect()).map((r) => (r.top + r.bottom) / 2).sort((a, b) => a - b);
  return ys.length === 5 ? (ys[4]! - ys[0]!) / 8 : 4;
}

function onPointerDown(e: PointerEvent): void {
  if (!on || e.button > 0 || !e.isPrimary) return;
  const node = noteAt(e.clientX, e.clientY, e.pointerType === "mouse" ? 8 : 22);
  if (!node) return;
  e.preventDefault();
  const id = node.dataset.id ?? null;
  select(id, true);
  if (!node.classList.contains("note")) return;
  const height = stepHeight(node);
  const box = headBox(node);
  const page = node.closest<HTMLElement>(".page");
  let steps = 0;
  let ghost: HTMLElement | null = null;
  const onMove = (m: PointerEvent) => {
    if (m.pointerId !== e.pointerId) return;
    steps = Math.round((e.clientY - m.clientY) / height);
    if (!ghost && steps && page) {
      ghost = h("div", { class: "edit-ghost" });
      page.append(ghost);
    }
    if (ghost && page) {
      const p = page.getBoundingClientRect();
      ghost.style.left = `${box.left + box.width / 2 - p.left}px`;
      ghost.style.top = `${box.top + box.height / 2 - p.top - steps * height}px`;
    }
  };
  const onUp = (m: PointerEvent) => {
    if (m.pointerId !== e.pointerId) return;
    removeEventListener("pointermove", onMove);
    removeEventListener("pointerup", onUp);
    removeEventListener("pointercancel", onUp);
    ghost?.remove();
    if (m.type === "pointerup" && steps) change("step", steps);
  };
  addEventListener("pointermove", onMove);
  addEventListener("pointerup", onUp);
  addEventListener("pointercancel", onUp);
}

// ---------- keys ----------

function onKey(e: KeyboardEvent): void {
  if ((e.target as Element).closest("textarea, input, select, [contenteditable], dialog") || e.altKey) return;
  const stopHere = () => {
    e.preventDefault();
    e.stopImmediatePropagation();
  };
  if (!on) {
    if ((e.key === "e" || e.key === "E") && !e.metaKey && !e.ctrlKey && !el.editBtn.disabled) {
      stopHere();
      void start();
    }
    return;
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
    stopHere();
    stepHistory(e.shiftKey ? "redo" : "undo");
    return;
  }
  if (e.metaKey || e.ctrlKey) return;
  if (e.code === "Space") {
    stopHere();
    if (state.audioStale) void hooks.withAudio(true);
    else el.play.click();
    return;
  }
  const act: Record<string, () => void> = {
    ArrowLeft: () => move(-1),
    ArrowRight: () => move(1),
    ArrowUp: () => change("step", e.shiftKey ? 7 : 1),
    ArrowDown: () => change("step", e.shiftKey ? -7 : -1),
    ".": () => change("dot"),
    "#": () => change("alter", 1),
    b: () => change("alter", -1),
    n: () => change("alter", 0),
    r: () => change("rest"),
    t: () => change("tie"),
    Enter: () => change("insert"),
    Delete: () => change("delete", null, false),
    Backspace: () => change("delete", null, false),
    Escape: () => (selected ? select(null) : void finish()),
    e: () => void finish(),
    p: () => { togglePrint(); showSelection(); },
  };
  TYPES.forEach((t, i) => (act[String(i + 1)] = () => change("type", t)));
  const run = act[e.key] ?? act[e.key.toLowerCase()];
  if (!run || (e.target instanceof HTMLButtonElement && e.key === "Enter")) return;
  stopHere();
  run();
}

// ---------- the toolbar ----------

function noteIcon(kind: number): string {
  const hollow = kind < 2;
  const head = `<ellipse cx="7" cy="19" rx="4.6" ry="3.3" transform="rotate(-20 7 19)" ${hollow ? 'fill="none" stroke="currentColor" stroke-width="1.8"' : 'fill="currentColor"'}/>`;
  const stem = kind > 0 ? '<path d="M11.2 18V3" stroke="currentColor" stroke-width="1.5" fill="none"/>' : "";
  let flags = "";
  for (let f = 0; f < kind - 2; f++) flags += `<path d="M11.2 ${3 + f * 4.2}c.4 3 4.6 3.6 3.8 7.4" stroke="currentColor" stroke-width="1.6" fill="none"/>`;
  return `<svg viewBox="0 0 18 24" aria-hidden="true">${head}${stem}${flags}</svg>`;
}

function tool(name: string, label: string, content: string, act: () => void): HTMLButtonElement {
  const b = h("button", { type: "button", class: "edit-tool", title: label });
  b.setAttribute("aria-label", label);
  b.innerHTML = content;
  // Taking the focus would make Enter press the button again instead of adding a note
  b.addEventListener("pointerdown", (e) => e.preventDefault());
  b.addEventListener("click", act);
  tools[name] = b;
  return b;
}

function buildBar(): void {
  tools = {};
  const group = (label: string, ...buttons: HTMLElement[]) => {
    const g = h("div", { class: "edit-group" }, ...buttons);
    g.setAttribute("role", "group");
    g.setAttribute("aria-label", label);
    return g;
  };
  noteLine = h("p", { class: "edit-note" });
  noteLine.setAttribute("role", "status");
  el.editBar.replaceChildren(
    group("Length",
      ...TYPES.map((t, i) => tool(t, `${NAMES[i]} (${i + 1})`, noteIcon(i), () => change("type", t))),
      tool("dot", "Dot (.)", "<b>&middot;</b> dot", () => change("dot"))),
    group("Pitch",
      tool("step-up", "Up (arrow up)", "&uarr;", () => change("step", 1)),
      tool("step-down", "Down (arrow down)", "&darr;", () => change("step", -1)),
      tool("sharp", "Sharp (#)", "&#9839;", () => change("alter", 1)),
      tool("flat", "Flat (B)", "&#9837;", () => change("alter", -1)),
      tool("natural", "Natural (N)", "&#9838;", () => change("alter", 0))),
    group("Notes",
      tool("rest", "Rest or note (R)", "Rest", () => change("rest")),
      tool("tie", "Tie to the next note (T)", "Tie", () => change("tie")),
      tool("insert", "Add a note after it (Enter)", "+ Note", () => change("insert")),
      tool("delete", "Take it out (Delete)", "Delete", () => change("delete", null, false))),
    group("History",
      tool("undo", "Undo (Cmd or Ctrl Z)", "Undo", () => stepHistory("undo")),
      tool("redo", "Redo (Shift Cmd or Ctrl Z)", "Redo", () => stepHistory("redo")),
      tool("reset", "This bar back to how it was read", "Reset bar", resetBar)),
    noteLine,
    group("Bars",
      tool("print", "Show the bar as it is printed (P)", "Print", () => { togglePrint(); showSelection(); }),
      tool("next", "The next bar that doesn't add up", "Next to check", nextToCheck),
      tool("done", "Finish correcting (E)", "Done", () => void finish())),
  );
  tools.done?.classList.add("btn-primary");
}

export function initEdit(h_: Hooks): void {
  hooks = h_;
  buildBar();
  el.editBtn.addEventListener("click", () => void (on ? finish() : start()));
  el.score.addEventListener("pointerdown", onPointerDown);
  // A finger beside a note drags it; anywhere else it scrolls the page
  el.score.addEventListener("touchstart", (e) => {
    const t = e.touches.length === 1 ? e.touches[0] : undefined;
    if (on && t && noteAt(t.clientX, t.clientY, 22)) e.preventDefault();
  }, { passive: false });
  // A click on a note chooses it, and doesn't play and seek as it does otherwise
  el.score.addEventListener("click", (e) => on && e.stopImmediatePropagation(), true);
  el.play.addEventListener("click", (e) => {
    if (!state.audioStale || !el.audio.paused) return;
    e.stopImmediatePropagation();
    void hooks.withAudio(true);
  }, true);
  addEventListener("keydown", onKey, true);
}
