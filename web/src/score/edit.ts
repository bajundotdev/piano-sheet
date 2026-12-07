// Correcting notes on the sheet: choose a note or rest, then drag it, use the keys or the buttons, or press a piano key.
// With "Place" on, a click on a staff puts a note there: its height gives the pitch, its place in the bar the beat.
// The server changes the MusicXML; the sheet is drawn again and the piano is rendered anew when it is next played.

import { api, postJson } from "../services/api";
import { el, h, setStatus } from "../core/dom";
import { register } from "../core/commands";
import { mode, scoreOnly } from "../core/layout";
import { icon } from "../core/icons";
import { route } from "../core/router";
import { hidePrint, printWanted, showPrint, togglePrint } from "./printed";
import { state } from "../core/state";
import { askMeter } from "../core/dialogs";
import { initGuesses } from "./guesses";
import { noteIcon, restIcon } from "./valueicons";
import type { Guess, ScoreInfo, ScoreMeta } from "../services/types";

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
  /** The facts under the title, from the info. */
  facts: () => void;
  plainPitch: () => void;
}

let hooks: Hooks;
let on = false;
let selected: string | null = null;
let counts = { undo: 0, redo: 0 };
let busy: Promise<unknown> = Promise.resolve();
let tools: Record<string, HTMLButtonElement> = {};
const noteLine = el.editNote;
const choices: HTMLSelectElement[] = [];

const TYPES = ["whole", "half", "quarter", "eighth", "16th", "32nd"] as const;
const QUARTERS = [4, 2, 1, 0.5, 0.25, 0.125];
const CLEFS = { treble: "Treble", treble8vb: "Treble 8vb", bass: "Bass", alto: "Alto", tenor: "Tenor" } as const;
const KEYS = ["C\u266D", "G\u266D", "D\u266D", "A\u266D", "E\u266D", "B\u266D", "F", "C", "G", "D", "A", "E", "B", "F\u266F", "C\u266F"];
/** The note that a click puts on the staff. */
const pen = { type: 2, dots: 0, voice: 1, tuplet: 0, grace: false, rest: false };
/** The signs a note can have: their name in MusicXML, what they are, and how they look on a button. */
const MARKS: [string, string, string][] = [
  ["fermata", "Fermata: hold it (H)", '<path d="M3 16a9 9 0 0 1 18 0" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="15" r="1.8" fill="currentColor"/>'],
  ["breath-mark", "Breath after it (,)", '<path d="M13.5 6c3.5 1 3.5 7-2 11.5 1.5-2.5 2-4 1.5-5.5a3 3 0 1 1 .5-6z" fill="currentColor"/>'],
  ["caesura", "Caesura: stop after it", '<path d="M7 20 12 4M13 20 18 4" stroke="currentColor" stroke-width="2"/>'],
  ["staccato", "Staccato: short (')", '<circle cx="12" cy="12" r="2.6" fill="currentColor"/>'],
  ["staccatissimo", "Staccatissimo: very short", '<path d="M9.5 6h5L12 18z" fill="currentColor"/>'],
  ["tenuto", "Tenuto: held in full (_)", '<path d="M4 12h16" stroke="currentColor" stroke-width="2.6"/>'],
  ["accent", "Accent (>)", '<path d="m4 7 16 5-16 5" fill="none" stroke="currentColor" stroke-width="2"/>'],
  ["strong-accent", "Marcato (^)", '<path d="m7 19 5-14 5 14" fill="none" stroke="currentColor" stroke-width="2.2"/>'],
  ["trill-mark", "Trill", '<text x="12" y="17" text-anchor="middle" font-size="15" font-style="italic" font-weight="700" font-family="serif" fill="currentColor">tr</text>'],
  ["mordent", "Mordent", '<path d="m2 14 4-4 4 4 4-4 4 4 4-4M12 6v12" fill="none" stroke="currentColor" stroke-width="2"/>'],
  ["inverted-mordent", "Short trill", '<path d="m2 14 4-4 4 4 4-4 4 4 4-4" fill="none" stroke="currentColor" stroke-width="2"/>'],
  ["turn", "Turn", '<path d="M4 14a3.2 3.2 0 1 0 3-5.5c4 0 6 7 10 7a3.2 3.2 0 1 0 3-5.5" fill="none" stroke="currentColor" stroke-width="2"/>'],
  ["arpeggiate", "Roll the chord", '<path d="M12 3c4 2-4 4 0 6s-4 4 0 6-4 4 0 6" fill="none" stroke="currentColor" stroke-width="2"/>'],
];
let layoutKept: { key: string; layout: Promise<Layout> } | null = null;
let version = 0; // of the score, so that what is known of a bar is forgotten with every change

/** What isn't done with a grace note. */
const NOT_GRACE = ["whole", "half", "dot", "triplet", "duplet", "voice1", "voice2", "rest", "bar-rest", "tie-all", "beam", "stem", ...MARKS.map(([m]) => m)];
let placing = false;
let choosing = false; // this press chose a note, so its click doesn't place one
let ghost: HTMLElement | null = null;
let slurFrom: string | null = null; // the first note of a slur whose last note is still to be chosen

const NAMES = ["Whole", "Half", "Quarter", "Eighth", "Sixteenth", "Thirty-second"];

export const isEditing = (): boolean => on;

/** Scans and other MusicXML can be corrected; ABC has its own editor. */
const editable = (meta: ScoreMeta | null): boolean => Boolean(meta && /\.(musicxml|xml)$/i.test(meta.source));

// ---------- turning it on and off ----------

export function editScoreChanged(): void {
  if (on) stop();
  el.editBtn.disabled = !editable(state.meta);
  el.editBtn.title = el.editBtn.disabled && state.meta ? "Only MusicXML and scans are corrected on the sheet" : "Correct notes (E)";
}

/** The sheet was drawn again by something else, e.g. at another width. */
export function editRedrawn(): void {
  if (on) showSelection();
}

/** Another screen is shown. */
export function leaveEdit(): void {
  if (on) stop();
}

async function start(): Promise<void> {
  if (on || !state.id || !editable(state.meta)) return;
  scoreOnly.set(false); // its tools are around the score
  el.audio.pause();
  try {
    const s = await api<EditState>(`/api/scores/${state.id}/edit`, { method: "POST" });
    on = true;
    hooks.plainPitch();
    showMode();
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
  slurFrom = null;
  showMode();
  el.score.classList.remove("editing", "placing");
  setPlacing(false);
  clearMarks();
  hidePrint();
}

function showMode(): void {
  if (on) mode.set("edit");
  else if (mode.get() === "edit") mode.set("view");
  for (const part of [el.editBar, el.editHistory, el.editNote]) part.hidden = !on;
}

async function finish(): Promise<void> {
  stop();
  if (state.audioStale) await hooks.withAudio(false);
}

function take(s: EditState): void {
  version++;
  counts = { undo: s.undo, redo: s.redo };
  state.info = { ...(state.info ?? {}), checkBars: s.checkBars };
  hooks.checks();
  void refreshGuesses();
}

/** The reader's guesses come with the info, and note ids exist once the editor is open: ask again after every change. */
async function refreshGuesses(): Promise<void> {
  const id = state.id;
  if (!on || !id || !state.info?.guesses) return;
  const info = await api<ScoreInfo>(`/api/scores/${id}/info`).catch(() => null);
  if (!info || !on || id !== state.id) return;
  state.info = { ...(state.info ?? {}), guesses: info.guesses ?? [], time: info.time, measures: info.measures };
  hooks.checks();
  hooks.facts();
}

/** The time signature of a guessed bar, asked for and set. */
async function setMeter(g: Guess): Promise<void> {
  const answer = await askMeter(g.bar);
  if (!answer) return;
  void queue(async () => {
    const id = state.id;
    if (!on || !id) return;
    const s = await postJson<EditState>(`/api/scores/${id}/edit/meter`, { bar: g.index, ...answer });
    if (id === state.id) await took(s, false);
  });
}

// ---------- making a change ----------

/** One after the other: a key held down makes several changes. */
function queue(run: () => Promise<void>): Promise<void> {
  const next = busy.then(run, run).catch((e: Error) => setStatus(e.message, "error"));
  busy = next;
  return next;
}

/** Show what the server made of a correction. */
async function took(s: EditState, sound: boolean): Promise<void> {
  state.audioStale = true;
  selected = s.selected ?? selected;
  await hooks.redraw();
  take(s);
  showSelection();
  setStatus("");
  if (sound) play();
}

function change(op: string, value: number | string | null = null, sound = true): void {
  void queue(async () => {
    const id = state.id;
    if (!on || !selected || !id) return;
    const s = await postJson<EditState>(`/api/scores/${id}/edit/note`, { note: selected, op, value });
    if (id === state.id) await took(s, sound);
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
    // A note can be put on a rest, and in unison with the other voice
    if (placing && (!node.classList.contains("note") || voiceOf(node) !== pen.voice)) continue;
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
  for (const n of el.score.querySelectorAll(".edit-selected, .edit-from")) n.classList.remove("edit-selected", "edit-from");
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
  const from = nodeOf(slurFrom);
  if (!from) slurFrom = null;
  from?.classList.add("edit-from");
  const measure = node?.closest<SVGGElement>("g.measure");
  const isRest = node ? !node.classList.contains("note") : false;
  const isGrace = Boolean(selected && state.graces.has(selected));
  for (const [name, b] of Object.entries(tools)) {
    if (name === "undo") b.disabled = !counts.undo;
    else if (name === "redo") b.disabled = !counts.redo;
    else if (name === "next") b.disabled = !state.info?.checkBars?.length;
    else if (name === "print") b.setAttribute("aria-pressed", String(printWanted()));
    else if (name === "place") b.setAttribute("aria-pressed", String(placing));
    else if (name === "voice1" || name === "voice2") {
      b.disabled = !placing && (!node || isRest || isGrace);
      b.setAttribute("aria-pressed", String((placing ? pen.voice : node ? voiceNow() : 0) === Number(name.slice(-1))));
    } else if (placing && name === "grace") {
      b.disabled = false;
      b.setAttribute("aria-pressed", String(pen.grace));
    } else if (name === "slash") {
      b.disabled = !isGrace;
    } else if (placing && (name === "triplet" || name === "duplet")) {
      b.disabled = false;
      b.setAttribute("aria-pressed", String(pen.tuplet === (name === "triplet" ? 3 : 2)));
    } else if (placing && name === "rest") {
      b.disabled = false;
      b.setAttribute("aria-pressed", String(pen.rest));
    } else if (placing && (name === "dot" || (TYPES as readonly string[]).includes(name))) {
      b.disabled = false;
      b.setAttribute("aria-pressed", String(name === "dot" ? pen.dots > 0 : TYPES[pen.type] === name));
    } else if (name !== "done") b.disabled = !node || (isRest && ["step-up", "step-down", "sharp", "flat", "natural", "tie", "tie-all", "chord", "beam", "stem", "slur", "grace", ...MARKS.map(([m]) => m).filter((m) => m !== "fermata")].includes(name)) || (isGrace && NOT_GRACE.includes(name));
  }
  tools.slur?.setAttribute("aria-pressed", String(Boolean(slurFrom)));
  if (!placing) for (const n of [...TYPES, "dot", "triplet", "duplet", "grace", "rest"]) tools[n]?.removeAttribute("aria-pressed");
  showLengths(placing ? pen.rest : isRest);
  for (const c of choices) c.disabled = !node;
  void showSigns(isGrace ? null : selected, barIndex());
  const i = barIndex();
  const wrong = state.info?.checkBars?.find((b) => b.index === i);
  const bar = measure?.dataset.id ? state.measureNo.get(measure.dataset.id) : undefined;
  noteLine.toggleAttribute("data-bad", Boolean(wrong));
  noteLine.textContent = slurFrom
    ? slurFrom === selected ? "Choose the last note of the slur, then press Slur again." : "Press Slur again to end it on this note."
    : !node
    ? placing
      ? `Click on a staff to place a ${pen.rest ? "rest" : "note"}.`
      : "Choose a note or a rest."
    : wrong
      ? `Bar ${bar ?? ""}: ${wrong.parts.map((p) => `part ${p.part} has ${p.got} instead of ${p.want}`).join(", ")}`
      : `Bar ${bar ?? ""} adds up.`;
  showPrint(node ? { bar: i, staff: staffNumber(node), name: bar === undefined ? "" : String(bar) } : null);
  if (measure) {
    const box = node!.getBoundingClientRect();
    const d = el.desk.getBoundingClientRect();
    const down = box.top < d.top + 8 || box.bottom > d.bottom - 8;
    const along = box.left < d.left + 8 || box.right > d.right - 8;
    if (down || along) node!.scrollIntoView({ block: down ? "center" : "nearest", inline: along ? "center" : "nearest" });
  }
}

let lengthsAsRests: boolean | null = null;

/** The length buttons show rests while a rest is chosen or placed, notes otherwise. */
function showLengths(rests: boolean): void {
  if (lengthsAsRests === rests) return;
  lengthsAsRests = rests;
  TYPES.forEach((t, i) => {
    const b = tools[t];
    if (!b) return;
    const label = `${NAMES[i]}${rests ? " rest" : ""} (${i + 1})`;
    b.innerHTML = rests ? restIcon(i) : noteIcon(i);
    b.title = label;
    b.setAttribute("aria-label", label);
  });
}

/** Press the buttons of the signs the chosen note has. */
async function showSigns(note: string | null, bar: number): Promise<void> {
  const press = (signs: string[]) => {
    for (const [name] of MARKS) tools[name]?.setAttribute("aria-pressed", String(signs.includes(name)));
  };
  if (!note || bar < 0 || !state.id) return press([]);
  const key = `${state.id}:${bar}:${version}`;
  if (layoutKept?.key !== key) layoutKept = { key, layout: api<Layout>(`/api/scores/${state.id}/edit/bar/${bar}`) };
  try {
    const layout = await layoutKept.layout;
    if (on && selected === note) press(layout.marks[note] ?? []);
  } catch {
    layoutKept = null; // only the buttons don't show it
  }
}

/** 1 for the upper voice of its staff, 2 for the lower. */
const voiceNow = (): number => voiceOf(nodeOf(selected));

function voiceOf(node: SVGGElement | null): number {
  const layer = node?.closest("g.layer");
  const staff = layer?.closest("g.staff");
  return layer && staff ? [...staff.querySelectorAll(":scope > g.layer")].indexOf(layer) + 1 || 1 : 1;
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

// ---------- placing ----------

interface Layout {
  length: number;
  notes: Record<string, number>;
  /** Slurs that start in the bar: first note to last note. */
  slurs: Record<string, string>;
  /** The signs on its notes. */
  marks: Record<string, string[]>;
}

/** Choose the first note of a bar. Returns whether notes are being corrected. */
export function editBar(id: string): boolean {
  if (!on) return false;
  const now = nodeOf(selected);
  const staves = nodeOf(id)?.querySelectorAll(":scope > g.staff");
  const first = staves?.[now ? staffNumber(now) : 0]?.querySelector<SVGGElement>("g.note, g.rest, g.mRest");
  select(first?.dataset.id ?? null);
  return true;
}

function setPlacing(to: boolean): void {
  placing = to && on;
  el.score.classList.toggle("placing", placing);
  if (!placing) hideGhost();
}

function hideGhost(): void {
  ghost?.remove();
  ghost = null;
}

const lineHeights = (staff: Element): number[] =>
  [...staff.querySelectorAll<SVGPathElement>(":scope > path")].slice(0, 5)
    .map((l) => l.getBoundingClientRect()).map((b) => (b.top + b.bottom) / 2).sort((a, b) => a - b);

interface Spot {
  staff: SVGGElement;
  position: number;
  /** The middle of the notehead that would be put there. */
  y: number;
  height: number;
}

/** The staff at a point, and the step on it. */
function spotAt(x: number, y: number): Spot | null {
  let best: Spot | null = null;
  let least = Infinity;
  for (const measure of el.score.querySelectorAll<SVGGElement>("g.measure")) {
    const box = measure.getBoundingClientRect();
    if (x < box.left || x > box.right || y < box.top - 80 || y > box.bottom + 80) continue;
    for (const staff of measure.querySelectorAll<SVGGElement>(":scope > g.staff")) {
      const lines = lineHeights(staff);
      if (lines.length !== 5) continue;
      const span = staff.querySelector(":scope > path")!.getBoundingClientRect();
      if (x < span.left || x > span.right) continue;
      const height = (lines[4]! - lines[0]!) / 8;
      const away = Math.max(lines[0]! - y, 0, y - lines[4]!);
      if (away >= least || away > 11 * height) continue;
      least = away;
      const position = Math.round((lines[4]! - y) / height);
      best = { staff, position, height, y: lines[4]! - position * height };
    }
  }
  return best;
}

/** The beat at a point of a bar: that of the notes above or below it, or between them. */
function onsetAt(measure: SVGGElement, x: number, layout: Layout): number {
  const columns = new Map<number, number[]>();
  let head = 10;
  for (const node of measure.querySelectorAll<SVGGElement>("g.note, g.rest")) {
    const at = layout.notes[node.dataset.id ?? ""];
    if (at === undefined) continue;
    const box = headBox(node);
    if (node.classList.contains("note")) head = box.width;
    columns.set(at, [...(columns.get(at) ?? []), box.left + box.width / 2]);
  }
  const points = [...columns].map(([at, xs]) => [at, xs.reduce((a, b) => a + b) / xs.length] as [number, number]).sort((a, b) => a[0] - b[0]);
  const box = measure.getBoundingClientRect();
  if (points[0]?.[0] !== 0) points.unshift([0, points.length ? Math.min(points[0]![1] - head, box.left + 3 * head) : box.left + 3 * head]);
  if (points.at(-1)![0] < layout.length) points.push([layout.length, box.right]);
  for (const [at, px] of points) if (at < layout.length && Math.abs(px - x) < head) return at;
  const xOf = (t: number): number => {
    const i = Math.max(1, points.findIndex(([at]) => at >= t));
    const [t0, x0] = points[i - 1]!, [t1, x1] = points[i] ?? points[i - 1]!;
    return t1 === t0 ? x0 : x0 + ((t - t0) / (t1 - t0)) * (x1 - x0);
  };
  const step = Math.min(0.5, QUARTERS[pen.type]!);
  let best = 0, least = Infinity;
  for (let t = 0; t < layout.length; t += step) {
    const d = Math.abs(xOf(t) - x);
    if (d < least) [best, least] = [t, d];
  }
  return best;
}

/** The time of the first note at or after a point: what a grace note put there leads to. */
function leadsTo(measure: SVGGElement, staff: SVGGElement, x: number, layout: Layout): number {
  const heads = [...staff.querySelectorAll<SVGGElement>("g.note")]
    .filter((n) => voiceOf(n) === pen.voice && !state.graces.has(n.dataset.id ?? "") && layout.notes[n.dataset.id ?? ""] !== undefined)
    .map((n) => ({ at: layout.notes[n.dataset.id ?? ""]!, box: headBox(n) }))
    .sort((a, b) => a.box.left - b.box.left);
  const next = heads.find((n) => n.box.right > x) ?? heads.at(-1);
  return next?.at ?? onsetAt(measure, x, layout);
}

function placeAt(x: number, y: number): void {
  void queue(async () => {
    const spot = on ? spotAt(x, y) : null;
    const measure = spot?.staff.closest<SVGGElement>("g.measure");
    const id = state.id;
    if (!spot || !measure || !id) return;
    const bar = [...el.score.querySelectorAll("g.measure")].indexOf(measure);
    const staff = [...measure.querySelectorAll(":scope > g.staff")].indexOf(spot.staff) + 1;
    const layout = await api<Layout>(`/api/scores/${id}/edit/bar/${bar}`);
    const onset = pen.grace ? leadsTo(measure, spot.staff, x, layout) : onsetAt(measure, x, layout);
    const s = await postJson<EditState>(`/api/scores/${id}/edit/place`, {
      bar, staff, onset, position: spot.position, type: TYPES[pen.type], dots: pen.dots, voice: pen.voice, tuplet: pen.grace || pen.rest ? 0 : pen.tuplet, grace: pen.grace, rest: pen.rest,
    });
    if (id === state.id) await took(s, true);
  });
}

function showGhost(e: PointerEvent): void {
  const spot = placing && e.pointerType === "mouse" && !noteAt(e.clientX, e.clientY, 0.5) ? spotAt(e.clientX, e.clientY) : null;
  const page = spot?.staff.closest<HTMLElement>(".page");
  if (!spot || !page) {
    hideGhost();
    return;
  }
  ghost ??= h("div", { class: "edit-ghost" });
  if (ghost.parentElement !== page) page.append(ghost);
  const p = page.getBoundingClientRect();
  ghost.style.left = `${e.clientX - p.left}px`;
  ghost.style.top = `${spot.y - p.top}px`;
}

/** The voice of the notes to place, or of the chosen note. */
function setVoice(voice: number): void {
  if (placing) {
    pen.voice = voice;
    showSelection();
  } else change("voice", voice, false);
}

function setLength(i: number): void {
  if (!placing) return change("type", TYPES[i]!);
  pen.type = i;
  pen.grace = false;
  showSelection();
}

function setDot(): void {
  if (!placing) return change("dot");
  pen.dots = pen.dots ? 0 : 1;
  pen.tuplet = 0;
  showSelection();
}

/** A triplet (3) or duplet (2) of the notes from the chosen one on, or for the notes to place. */
function setTuplet(notes: 2 | 3): void {
  if (!placing) return change("tuplet", notes, false);
  pen.tuplet = pen.tuplet === notes ? 0 : notes;
  pen.dots = 0;
  pen.rest = false;
  showSelection();
}

/** A grace note before the chosen note, or the pen for placing them. */
function grace(long: boolean): void {
  if (!placing) return change("grace", long ? "long" : null);
  pen.grace = !pen.grace;
  pen.rest = false;
  showSelection();
}

/** A rest for the chosen note and a note for a chosen rest, or rests for the pen. */
function toggleRest(): void {
  if (!placing) return change("rest");
  pen.rest = !pen.rest;
  if (pen.rest) [pen.grace, pen.tuplet] = [false, 0];
  showSelection();
}

/** The whole bar a rest, in the voice of the chosen note or rest. */
const barRest = (): void => change("bar-rest", null, false);

/** The first press starts a slur, or takes off the one that starts here; the second ends it. */
function slur(): void {
  const id = state.id;
  const note = selected;
  if (!id || !note || !nodeOf(note)?.classList.contains("note")) return;
  if (slurFrom && slurFrom !== note) {
    const to = note;
    void queue(async () => {
      const first = slurFrom;
      if (!on || !first) return;
      const s = await postJson<EditState>(`/api/scores/${id}/edit/note`, { note: first, op: "slur", value: to });
      slurFrom = null;
      if (id === state.id) await took({ ...s, selected: to }, false);
    });
    return;
  }
  if (slurFrom) {
    slurFrom = null;
    showSelection();
    return;
  }
  void queue(async () => {
    const layout = await api<Layout>(`/api/scores/${id}/edit/bar/${barIndex()}`);
    if (!on || id !== state.id || selected !== note) return;
    if (layout.slurs[note]) {
      await took(await postJson<EditState>(`/api/scores/${id}/edit/note`, { note, op: "slur", value: null }), false);
      return;
    }
    setPlacing(false); // the last note is chosen, not placed
    slurFrom = note;
    showSelection();
  });
}

/** The other side for the stem. */
function flipStem(): void {
  const node = nodeOf(selected);
  const stem = (node?.closest("g.chord") ?? node)?.querySelector("g.stem")?.getBoundingClientRect();
  if (!node || !stem) return;
  const head = headBox(node);
  change("stem", (stem.top + stem.bottom) / 2 < (head.top + head.bottom) / 2 ? "down" : "up", false);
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
  // While placing, only a notehead itself is chosen: next to it, a click makes another note
  const node = noteAt(e.clientX, e.clientY, placing ? 0.5 : e.pointerType === "mouse" ? 8 : 22);
  choosing = Boolean(node);
  if (!node) return;
  hideGhost();
  e.preventDefault();
  const id = node.dataset.id ?? null;
  select(id, true);
  if (!node.classList.contains("note")) return;
  const height = stepHeight(node);
  const box = headBox(node);
  const page = node.closest<HTMLElement>(".page");
  let steps = 0;
  let shadow: HTMLElement | null = null;
  const onMove = (m: PointerEvent) => {
    if (m.pointerId !== e.pointerId) return;
    steps = Math.round((e.clientY - m.clientY) / height);
    if (!shadow && steps && page) {
      shadow = h("div", { class: "edit-ghost" });
      page.append(shadow);
    }
    if (shadow && page) {
      const p = page.getBoundingClientRect();
      shadow.style.left = `${box.left + box.width / 2 - p.left}px`;
      shadow.style.top = `${box.top + box.height / 2 - p.top - steps * height}px`;
    }
  };
  const onUp = (m: PointerEvent) => {
    if (m.pointerId !== e.pointerId) return;
    removeEventListener("pointermove", onMove);
    removeEventListener("pointerup", onUp);
    removeEventListener("pointercancel", onUp);
    shadow?.remove();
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
    ".": setDot,
    "#": () => change("alter", 1),
    b: () => change("alter", -1),
    n: () => change("alter", 0),
    r: () => (e.shiftKey ? barRest() : toggleRest()),
    t: () => change(e.shiftKey ? "tie-all" : "tie", null, false),
    a: () => { setPlacing(!placing); showSelection(); },
    v: () => setVoice((placing ? pen.voice : voiceNow()) === 1 ? 2 : 1),
    c: () => change("chord", e.shiftKey ? -2 : 2),
    j: () => change("beam", null, false),
    s: flipStem,
    x: () => setTuplet(e.shiftKey ? 2 : 3),
    u: slur,
    h: () => change("mark", "fermata", false),
    ",": () => change("mark", "breath-mark", false),
    "'": () => change("mark", "staccato", false),
    _: () => change("mark", "tenuto", false),
    ">": () => change("mark", "accent", false),
    "^": () => change("mark", "strong-accent", false),
    q: () => grace(e.shiftKey),
    "/": () => change("slash", null, false),
    Enter: () => change("insert"),
    Delete: () => change("delete", null, false),
    Backspace: () => change("delete", null, false),
    Escape: () => slurFrom ? (slurFrom = null, showSelection()) : placing ? (setPlacing(false), showSelection()) : (selected ? select(null) : void finish()),
    e: () => void finish(),
    p: () => { togglePrint(); showSelection(); },
  };
  TYPES.forEach((_, i) => (act[String(i + 1)] = () => setLength(i)));
  const run = act[e.key] ?? act[e.key.toLowerCase()];
  if (!run || (e.target instanceof HTMLButtonElement && e.key === "Enter")) return;
  stopHere();
  run();
}

// ---------- the toolbar ----------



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

/** A list whose choice is a correction. */
function choice(op: string, label: string, name: string, options: [string, string][]): HTMLSelectElement {
  const s = h("select", { class: "edit-tool edit-choice", title: label });
  s.setAttribute("aria-label", label);
  const add = (value: string, text: string) => {
    const o = h("option", { value });
    o.textContent = text;
    s.append(o);
  };
  add("", name);
  for (const [value, text] of options) add(value, text);
  s.addEventListener("change", () => {
    const value = s.value;
    s.value = "";
    s.blur();
    if (value) change(op, op === "key" ? Number(value) : value, false);
  });
  choices.push(s);
  return s;
}

function buildBar(): void {
  tools = {};
  lengthsAsRests = null;
  const group = (label: string, ...buttons: HTMLElement[]) => {
    const g = h("div", { class: "edit-group" }, h("span", { class: "edit-label" }, label), ...buttons);
    g.setAttribute("role", "group");
    g.setAttribute("aria-label", label);
    return g;
  };
  const sized = (size: "third" | "full", b: HTMLButtonElement) => {
    b.dataset.size = size;
    return b;
  };
  el.editBar.replaceChildren(
    group("Length",
      ...TYPES.map((t, i) => sized("third", tool(t, `${NAMES[i]} (${i + 1})`, noteIcon(i), () => setLength(i)))),
      sized("third", tool("dot", "Dot (.)", "<b>&middot;</b>", setDot)),
      sized("third", tool("triplet", "Triplet of this note and the next two, or in the time of this note; again to take it off (X)", "3", () => setTuplet(3))),
      sized("third", tool("duplet", "Duplet of this note and the next, or in the time of this dotted note; again to take it off (Shift X)", "2", () => setTuplet(2)))),
    group("Place",
      sized("full", tool("place", "Place notes by clicking on a staff (A)", "Place notes", () => { setPlacing(!placing); showSelection(); })),
      tool("voice1", "Upper voice (V)", "Voice 1", () => setVoice(1)),
      tool("voice2", "Lower voice (V)", "Voice 2", () => setVoice(2))),
    group("Pitch",
      sized("third", tool("flat", "Flat (B)", "&#9837;", () => change("alter", -1))),
      sized("third", tool("natural", "Natural (N)", "&#9838;", () => change("alter", 0))),
      sized("third", tool("sharp", "Sharp (#)", "&#9839;", () => change("alter", 1))),
      tool("step-up", "Up (arrow up)", "&uarr;", () => change("step", 1)),
      tool("step-down", "Down (arrow down)", "&darr;", () => change("step", -1))),
    group("Notes",
      tool("insert", "Add a note after it (Enter)", "Add", () => change("insert")),
      tool("delete", "Take it out (Delete)", "Delete", () => change("delete", null, false)),
      tool("rest", "Rest or note; while placing, place rests (R)", "Rest", toggleRest),
      tool("bar-rest", "The whole bar a rest, in this voice (Shift R)", "Bar rest", barRest),
      tool("chord", "Another note above, for a chord (C; below with Shift C)", "Chord", () => change("chord", 2)),
      tool("grace", "Grace note before it; after a grace note another one (Q; without a stroke with Shift Q)", "Grace", () => grace(false)),
      tool("slash", "The stroke through a grace note (/)", "Stroke", () => change("slash", null, false)),
      tool("slur", "Slur: on its first note, then on its last; on the first note of a slur it takes it off (U)", "Slur", slur),
      tool("tie", "Tie to the next note (T)", "Tie", () => change("tie", null, false)),
      tool("tie-all", "Tie every note of the chord (Shift T)", "Tie all", () => change("tie-all", null, false)),
      tool("beam", "Join the beam with the next note, or split it (J)", "Beam", () => change("beam", null, false)),
      sized("full", tool("stem", "Stem to the other side (S)", "Turn stem", flipStem))),
    group("Signs", ...MARKS.map(([name, label, drawing]) =>
      sized("third", tool(name, label, `<svg viewBox="0 0 24 24" aria-hidden="true">${drawing}</svg>`, () => change("mark", name, false))))),
    group("From this bar",
      choice("clef", "Clef from this bar on; the notes keep their place on the staff", "Clef", Object.entries(CLEFS)),
      choice("key", "Key of this part from this bar on", "Key", KEYS.map((k, i) => [String(i - 7), `${k} major`]))),
    group("Bar",
      sized("full", tool("next", "The next bar that doesn't add up", "Next to check", nextToCheck)),
      tool("print", "Show the bar as it is printed (P)", "Print", () => { togglePrint(); showSelection(); }),
      tool("reset", "This bar back to how it was read", "Reset", resetBar),
      sized("full", tool("done", "Finish correcting (E)", "Done", () => void finish()))),
  );
  tools.done?.classList.add("btn-primary");
  el.editHistory.replaceChildren(
    tool("undo", "Undo (Cmd or Ctrl Z)", "", () => stepHistory("undo")),
    tool("redo", "Redo (Shift Cmd or Ctrl Z)", "", () => stepHistory("redo")),
  );
  for (const name of ["undo", "redo"]) tools[name]?.append(icon(name));
}

export function initEdit(h_: Hooks): void {
  initGuesses({
    editing: () => on,
    select: (id) => select(id),
    makeType: (id, type) => {
      select(id);
      change("type", type);
    },
    setMeter: (g) => void setMeter(g),
  });
  hooks = h_;
  buildBar();
  el.editBtn.addEventListener("click", () => void start());
  el.viewBtn.addEventListener("click", () => void (on && finish()));
  mode.watch((m) => m !== "edit" && leaveEdit());
  register({
    id: "edit", title: "Correct notes, or finish", group: "Score", keys: ["e"],
    when: () => route.get().screen === "score" && !el.editBtn.disabled, run: () => void start(),
  });
  el.score.addEventListener("pointerdown", onPointerDown);
  // A finger beside a note drags it; anywhere else it scrolls the page
  el.score.addEventListener("touchstart", (e) => {
    const t = e.touches.length === 1 ? e.touches[0] : undefined;
    if (on && t && noteAt(t.clientX, t.clientY, placing ? 0.5 : 22)) e.preventDefault();
  }, { passive: false });
  // A click on a note chooses it, and doesn't play and seek as it does otherwise
  el.score.addEventListener("click", (e) => {
    if (!on) return;
    e.stopImmediatePropagation();
    if (placing && !choosing) placeAt(e.clientX, e.clientY);
    choosing = false;
  }, true);
  el.score.addEventListener("pointermove", showGhost);
  el.score.addEventListener("pointerleave", hideGhost);
  el.play.addEventListener("click", (e) => {
    if (!state.audioStale || !el.audio.paused) return;
    e.stopImmediatePropagation();
    void hooks.withAudio(true);
  }, true);
  addEventListener("keydown", onKey, true);
}
