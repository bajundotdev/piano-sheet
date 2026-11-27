// The 88-key keyboard (A0..C8) and the falling-notes lane above it, which share one geometry.

import { el } from "./dom";
import { isBlack, keyLetter, noteName, octave, pc } from "./music";
import { audibleStaff, state } from "./state";
import type { PartColour } from "./types";

const LOW = 21;
const HIGH = 108;
const keyEls = new Map<number, HTMLDivElement>();
const whites: number[] = [];
for (let p = LOW; p <= HIGH; p++) if (!isBlack(p)) whites.push(p);
const WHITE_W = 100 / whites.length; // percent of the keyboard width

/** Left edge and width of a key, as fractions of the keyboard width. */
export function keySpan(p: number): { x: number; w: number } {
  if (!isBlack(p)) return { x: (whites.indexOf(p) * WHITE_W) / 100, w: WHITE_W / 100 };
  const left = whites.indexOf(p - 1) + 1;
  return { x: (left * WHITE_W - WHITE_W * 0.31) / 100, w: (WHITE_W * 0.62) / 100 };
}

export function buildKeyboard(onPress: (pitch: number) => void): void {
  const frag = document.createDocumentFragment();
  for (let p = LOW; p <= HIGH; p++) {
    const { x, w } = keySpan(p);
    const k = document.createElement("div");
    k.className = isBlack(p) ? "b" : `w${p === 60 ? " c4mark" : ""}`;
    k.dataset.p = String(p);
    k.title = noteName(p);
    if (pc(p) === 0) k.dataset.c = ""; // C keys keep their label on narrow screens
    k.style.left = `${x * 100}%`;
    k.style.width = `${w * 100}%`;
    const label = document.createElement("span");
    // White keys: letter plus octave on every C (and on all keys when "All keys" is chosen); black keys: sharp name.
    label.textContent = isBlack(p) ? keyLetter(p) : `${keyLetter(p)}${octave(p)}`;
    label.dataset.short = keyLetter(p);
    k.append(label);
    frag.append(k);
    keyEls.set(p, k);
  }
  el.keys.replaceChildren(frag);

  let down = false;
  let last = 0;
  const hitAt = (target: Element | null) => {
    const p = Number(target?.closest<HTMLElement>("[data-p]")?.dataset.p);
    if (p && p !== last) {
      last = p;
      onPress(p);
    }
  };
  el.keys.addEventListener("pointerdown", (e) => {
    if (e.button > 0) return;
    e.preventDefault();
    down = true;
    last = 0;
    hitAt(e.target as Element | null);
  });
  el.keys.addEventListener("pointermove", (e) => {
    if (down) hitAt(document.elementFromPoint(e.clientX, e.clientY));
  });
  const release = () => {
    down = false;
    last = 0;
  };
  addEventListener("pointerup", release);
  addEventListener("pointercancel", release);
  addEventListener("blur", release);
}

export function setKeyLabels(mode: "white" | "all" | "off"): void {
  el.keys.classList.toggle("labels-all", mode === "all");
  el.keys.classList.toggle("labels-off", mode === "off");
  // White keys show the octave on C only, unless every key is labelled.
  for (const [p, k] of keyEls) {
    const span = k.firstElementChild as HTMLElement | null;
    if (!span || isBlack(p)) continue;
    span.textContent = mode === "all" || keyLetter(p) === "C" ? `${keyLetter(p)}${octave(p)}` : keyLetter(p);
  }
}

export function markRange(lo: number | null, hi = 0): void {
  for (const [p, k] of keyEls) k.classList.toggle("in-range", lo != null && p >= lo && p <= hi);
}

let lit: HTMLDivElement[] = [];
export function paintKeys(list: { pitch: number; cls?: PartColour }[]): void {
  for (const k of lit) k.classList.remove("down", "c1", "c2", "c3", "c4", "cp");
  lit = [];
  for (const { pitch, cls } of list) {
    const k = keyEls.get(pitch);
    if (!k) continue;
    k.classList.add("down");
    if (cls) k.classList.add(cls);
    lit.push(k);
  }
}

export const activeKeyList = (): { pitch: number; cls?: PartColour }[] =>
  [...state.active]
    .map((id) => ({ pitch: state.pitches[id] ?? -1, cls: state.colour[state.noteStaff[id] ?? 1] }))
    .filter((x) => x.pitch >= 0);

// ---------- falling notes ----------

const LOOKAHEAD_MS = 3000;
let fallingOn = true;
let palette: Record<string, string> | null = null;

export function invalidatePalette(): void {
  palette = null;
}

export function setFalling(on: boolean): void {
  fallingOn = on;
  el.falling.hidden = !on;
  drawFalling(el.audio.currentTime * 1000, audibleStaff);
}

function cssVar(name: string): string {
  if (!palette) {
    const style = getComputedStyle(document.documentElement);
    palette = {};
    for (const k of ["--color-line", "--color-p1", "--color-p2", "--color-p3", "--color-p4", "--color-pp"]) {
      palette[k] = style.getPropertyValue(k).trim() || "#7c5cd6";
    }
  }
  return palette[name] ?? "#7c5cd6";
}

/** Notes due in the next few seconds fall towards the keys; a note touches the keyboard as it sounds. */
export function drawFalling(nowMs: number, audible: (staff: number) => boolean = () => true): void {
  const c = el.falling;
  if (!fallingOn || c.hidden) return;
  const dpr = devicePixelRatio || 1;
  const W = c.clientWidth;
  const H = c.clientHeight;
  if (!W || !H) return;
  if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) {
    c.width = Math.round(W * dpr);
    c.height = Math.round(H * dpr);
  }
  const ctx = c.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  // Faint octave guides at each C, as in a practice app's lane
  ctx.fillStyle = cssVar("--color-line");
  for (let p = 24; p <= HIGH; p += 12) ctx.fillRect(Math.round(keySpan(p).x * W) + 0.5, 0, 1, H);

  const pad = 4; // the keys element is inset by px-1
  const kw = W - pad * 2;
  const colours: Record<string, string> = {};
  const colourOf = (staff: number) => {
    const cls = state.colour[staff] ?? "c1";
    return (colours[cls] ??= cssVar(`--color-${cls === "cp" ? "pp" : cls.replace("c", "p")}`));
  };
  const yOf = (t: number) => H - ((t - nowMs) / LOOKAHEAD_MS) * H;

  for (const n of state.notes) {
    if (n.on > nowMs + LOOKAHEAD_MS) break;
    if (n.off < nowMs || !audible(n.staff)) continue;
    const { x, w } = keySpan(n.pitch);
    const top = Math.max(0, yOf(n.off));
    const bottom = Math.min(H, yOf(n.on));
    if (bottom - top < 1) continue;
    const bx = pad + x * kw + 1;
    const bw = Math.max(3, w * kw - 2);
    ctx.globalAlpha = n.on <= nowMs ? 1 : 0.78;
    ctx.fillStyle = colourOf(n.staff);
    ctx.beginPath();
    ctx.roundRect(bx, top, bw, bottom - top, Math.min(4, bw / 2));
    ctx.fill();
  }
  ctx.globalAlpha = 1;
}
