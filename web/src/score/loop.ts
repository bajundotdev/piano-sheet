// Loop a passage. The range is kept as bars in playing order (a repeated bar is there twice), so it stays put when
// the tempo, the key or the Expressive switch changes every time in the score.

import { register } from "../core/commands";
import { route } from "../core/router";
import { el, h, setStatus } from "../core/dom";
import { state } from "../core/state";
import { store } from "../core/store";
import { onAudio } from "../core/audioel";

/** A bar each time it is played. */
interface Played {
  id: string;
  n: number;
  start: number;
  end: number;
}

let played: Played[] = [];
let scoreId: string | null = null;
let range: { from: number; to: number } | null = null;
let on = false;
/** Choosing on the sheet: waiting for the first bar, or for the last with the first chosen. */
let choosing: { first: number | null } | null = null;
let seek: (ms: number) => void = () => undefined;

const EARLY_MS = 60; // a seek can land slightly before its target

// ---------- for the player ----------

/** Where playback must jump to from t, if it has left the passage. */
export function loopJump(t: number): number | null {
  const p = passage();
  if (!on || !p) return null;
  return t < p.start - EARLY_MS || t >= p.end ? p.start : null;
}

export const isLooping = (): boolean => on && passage() !== null;

/** The score was engraved again: its bars may have other ids and times. */
export function refreshLoop(): void {
  const starts = state.timemap.filter((e) => e.measureOn);
  const last = state.timemap[state.timemap.length - 1]?.tstamp ?? 0;
  played = starts.map((e, i) => {
    const id = e.measureOn!.replace(/-rend\d+$/, "");
    return { id, n: state.measureNo.get(id) ?? i + 1, start: e.tstamp, end: starts[i + 1]?.tstamp ?? last };
  });
  if (state.id !== scoreId) {
    scoreId = state.id;
    on = false;
    range = saved();
    stopChoosing();
  }
  if (range && (range.from >= played.length || range.to >= played.length)) range = null;
  if (!range) on = false;
  draw();
}

// ---------- range ----------

function passage(): { start: number; end: number } | null {
  const a = range && played[range.from];
  const b = range && played[range.to];
  return a && b && b.end > a.start ? { start: a.start, end: b.end } : null;
}

function saved(): typeof range {
  try {
    const v = JSON.parse(store.get(`loop:${state.id}`) ?? "null") as { from?: unknown; to?: unknown } | null;
    const ok = (x: unknown): x is number => Number.isInteger(x) && (x as number) >= 0;
    return v && ok(v.from) && ok(v.to) && v.from <= v.to ? { from: v.from, to: v.to } : null;
  } catch {
    return null;
  }
}

function setRange(from: number, to: number): void {
  const max = played.length - 1;
  if (max < 0) return;
  const clamp = (i: number) => Math.min(max, Math.max(0, i));
  range = { from: clamp(Math.min(from, to)), to: clamp(Math.max(from, to)) };
  store.set(`loop:${state.id}`, JSON.stringify(range));
}

function turn(next: boolean): void {
  if (next && !range) {
    const i = current();
    setRange(i, i);
  }
  on = next && range !== null;
  const p = passage();
  if (on && p && loopJump(el.audio.currentTime * 1000) !== null) seek(p.start);
  draw();
}

/** The bar at the playhead. */
function current(): number {
  const t = el.audio.currentTime * 1000 + 1;
  let i = 0;
  while (i + 1 < played.length && played[i + 1]!.start <= t) i++;
  return i;
}

/** The shortest way from one printed bar to another: with repeats, bars 2 to 3 don't go round by bar 1. */
function setBars(isFirst: (p: Played) => boolean, isLast: (p: Played) => boolean): boolean {
  let best: { from: number; to: number } | null = null;
  let first = -1;
  played.forEach((p, i) => {
    if (isFirst(p)) first = i;
    if (first >= 0 && isLast(p) && (!best || i - first < best.to - best.from)) best = { from: first, to: i };
  });
  best = best as { from: number; to: number } | null;
  if (best) setRange(best.from, best.to);
  return best !== null;
}

/** Bars by their printed numbers, the other end kept unless it would come before. */
function setNumbers(from: number, to: number): void {
  if (setBars((p) => p.n === from, (p) => p.n === to)) turn(true);
}

/** Setting an end before the start (or the other way round) moves both to that bar. */
function setStart(i: number): void {
  setRange(i, range && range.to >= i ? range.to : i);
  turn(true);
}

function setEnd(i: number): void {
  setRange(range && range.from <= i ? range.from : i, i);
  turn(true);
}

// ---------- choosing on the sheet ----------

/** The staff lines of every staff in a printed bar. */
export function boxOf(id: string): DOMRect | null {
  const node = state.nodes.get(id);
  if (!node) return null;
  const staves = [...node.querySelectorAll<SVGGElement>(":scope > g.staff")];
  const boxes = (staves.length ? staves : [node]).map((s) => s.getBoundingClientRect());
  const left = Math.min(...boxes.map((b) => b.left));
  const top = Math.min(...boxes.map((b) => b.top));
  return new DOMRect(left, top, Math.max(...boxes.map((b) => b.right)) - left, Math.max(...boxes.map((b) => b.bottom)) - top);
}

/** The printed bar at a point: the one whose box is nearest, within the space around a system. */
function barAt(x: number, y: number): string | null {
  let best: string | null = null;
  let least = 60;
  for (const id of new Set(played.map((p) => p.id))) {
    const b = boxOf(id);
    if (!b) continue;
    const d = Math.hypot(Math.max(b.left - x, 0, x - b.right), Math.max(b.top - y, 0, y - b.bottom));
    if (d < least) {
      least = d;
      best = id;
    }
  }
  return best;
}

function startChoosing(): void {
  choosing = { first: null };
  el.score.classList.add("choosing");
  setStatus("Choose the first bar", "busy");
}

function stopChoosing(): void {
  if (!choosing) return;
  choosing = null;
  el.score.classList.remove("choosing");
  setStatus("");
}

function choose(e: MouseEvent): void {
  if (!choosing) return;
  e.preventDefault();
  e.stopPropagation();
  const id = barAt(e.clientX, e.clientY);
  if (!id) return;
  if (choosing.first === null) {
    choosing.first = played.findIndex((p) => p.id === id);
    setRange(choosing.first, choosing.first);
    draw();
    setStatus(`From bar ${played[choosing.first]!.n}. Choose the last bar`, "busy");
    return;
  }
  const start = played[choosing.first]!.id;
  // Either bar can be tapped first
  if (!setBars((p) => p.id === start, (p) => p.id === id)) setBars((p) => p.id === id, (p) => p.id === start);
  stopChoosing();
  turn(true);
}

// ---------- drawing ----------

let bands: HTMLElement[] = [];

function draw(): void {
  for (const b of bands) b.remove();
  bands = [];
  el.loopBtn.disabled = played.length === 0;
  el.loopBtn.setAttribute("aria-pressed", String(on));
  el.loopOn.checked = on;
  const a = range && played[range.from];
  const b = range && played[range.to];
  const here = played[current()];
  if (document.activeElement !== el.loopFrom) el.loopFrom.value = String((a ?? here)?.n ?? "");
  if (document.activeElement !== el.loopTo) el.loopTo.value = String((b ?? here)?.n ?? "");
  const label = a && b ? (a === b ? `bar ${a.n}` : `bars ${a.n} to ${b.n}`) : "";
  el.loopBtn.setAttribute("aria-label", on ? `Repeating ${label}` : "Repeat a passage");
  el.loopBtn.title = on ? `Repeating ${label} (L)` : "Repeat a passage (L)";

  const p = passage();
  const total = (el.audio.duration || 0) * 1000;
  el.scrubLoop.hidden = !on || !p || !total;
  if (p && total) {
    el.scrubLoop.style.left = `${(p.start / total) * 100}%`;
    el.scrubLoop.style.width = `${(Math.min(p.end, total) - p.start) / total * 100}%`;
  }
  if (!range) return;

  // One box per system: neighbouring bars with the same top are one stretch
  let open: { page: HTMLElement; left: number; top: number; right: number; bottom: number } | null = null;
  const close = () => {
    if (!open) return;
    const pr = open.page.getBoundingClientRect();
    const band = h("div", { class: `loop-band${on ? "" : " off"}` });
    Object.assign(band.style, {
      left: `${open.left - pr.left - 2}px`,
      top: `${open.top - pr.top - 8}px`,
      width: `${open.right - open.left + 4}px`,
      height: `${open.bottom - open.top + 16}px`,
    });
    open.page.prepend(band);
    bands.push(band);
    open = null;
  };
  const seen = new Set<string>();
  for (const { id } of played.slice(range.from, range.to + 1)) {
    if (seen.has(id)) continue;
    seen.add(id);
    const page = state.nodes.get(id)?.closest<HTMLElement>(".page");
    const box = boxOf(id);
    if (!page || !box) continue;
    if (open && open.page === page && Math.abs(open.top - box.top) < 4 && box.left >= open.left) {
      open.right = Math.max(open.right, box.right);
      open.bottom = Math.max(open.bottom, box.bottom);
    } else {
      close();
      open = { page, left: box.left, top: box.top, right: box.right, bottom: box.bottom };
    }
  }
  close();
}

// ---------- controls ----------

export function initLoop(seekTo: (ms: number) => void): void {
  seek = seekTo;
  el.loopMenu.addEventListener("toggle", (e) => {
    if ((e as ToggleEvent).newState === "open") draw();
  });
  el.loopOn.addEventListener("change", () => turn(el.loopOn.checked));
  for (const input of [el.loopFrom, el.loopTo]) {
    input.addEventListener("change", () => {
      const [from, to] = [Number(el.loopFrom.value), Number(el.loopTo.value)];
      const n = Number(input.value);
      setNumbers(input === el.loopFrom ? n : Math.min(from, n), input === el.loopTo ? n : Math.max(to, n));
      input.value = String(played[(input === el.loopFrom ? range?.from : range?.to) ?? current()]?.n ?? "");
    });
  }
  el.loopFromHere.addEventListener("click", () => setStart(current()));
  el.loopToHere.addEventListener("click", () => setEnd(current()));
  el.loopChoose.addEventListener("click", startChoosing);
  el.score.addEventListener("click", choose, true);
  onAudio("loadedmetadata", draw);
  addEventListener("keydown", (e) => {
    if (e.key === "Escape" && choosing) stopChoosing();
  });
  const when = () => played.length > 0 && route.get().screen === "score";
  register(
    { id: "loop", title: "Repeat the passage, or not", group: "Playback", keys: ["l"], when, run: () => turn(!on) },
    { id: "loop-start", title: "Loop from this bar", group: "Playback", keys: ["["], when, run: () => setStart(current()) },
    { id: "loop-end", title: "Loop to this bar", group: "Playback", keys: ["]"], when, run: () => setEnd(current()) },
  );
}
