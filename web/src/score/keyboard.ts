// The 88-key keyboard (A0..C8) and the falling-notes lane above it, which share one geometry.

import { el } from "../core/dom";
import { isBlack, keyLetter, noteName, octave, pc } from "../core/music";
import { colourVar, shownStaff, state } from "../core/state";
import { playhead } from "../core/playhead";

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

const SWIPE_WAIT_MS = 70;
let swipe = false;

/** Whether a sideways swipe on the keys slides the keyboard (touch), instead of playing a glissando. */
export function setSwipe(on: boolean): void {
  swipe = on;
  el.keys.classList.toggle("swipe", on);
}

export function buildKeyboard(onPress: (pitch: number) => void, onRelease: (pitch: number) => void = () => {}): void {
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

  // While the keyboard can slide, the browser takes a sideways swipe over (pointercancel), so a touch waits a moment
  // before it sounds: a swipe stays silent, and a tap shorter than the wait plays as it lifts.
  const waiting = new Map<number, { timer: ReturnType<typeof setTimeout>; play: () => void }>();
  const settle = (id: number, play: boolean) => {
    const w = waiting.get(id);
    if (!w) return;
    clearTimeout(w.timer);
    waiting.delete(id);
    if (play) w.play();
  };
  // Each finger keeps its own key, so chords and several glissandos at once work on a touch screen.
  const held = new Map<number, number>();
  const hitAt = (id: number, target: Element | null) => {
    const p = Number(target?.closest<HTMLElement>("[data-p]")?.dataset.p);
    if (p && p !== held.get(id)) {
      const was = held.get(id);
      if (was) onRelease(was); // slid to another key
      held.set(id, p);
      onPress(p);
      if (held.size > 1 && el.audio.paused) paintKeys([...held.values()].filter(Boolean).map((pitch) => ({ pitch })));
    }
  };
  el.keys.addEventListener("pointerdown", (e) => {
    if (e.button > 0) return;
    held.set(e.pointerId, 0);
    const play = () => hitAt(e.pointerId, e.target as Element | null);
    if (swipe && e.pointerType !== "mouse") {
      const id = e.pointerId;
      waiting.set(id, { play, timer: setTimeout(() => settle(id, true), SWIPE_WAIT_MS) });
      return;
    }
    e.preventDefault();
    play();
  });
  el.keys.addEventListener("pointermove", (e) => {
    if (swipe && e.pointerType !== "mouse") return; // moving sideways slides the keyboard
    if (held.has(e.pointerId)) hitAt(e.pointerId, document.elementFromPoint(e.clientX, e.clientY));
  });
  const release = (e: PointerEvent) => {
    settle(e.pointerId, e.type === "pointerup");
    const p = held.get(e.pointerId);
    held.delete(e.pointerId);
    if (p && ![...held.values()].includes(p)) onRelease(p);
  };
  addEventListener("pointerup", release);
  addEventListener("pointercancel", release);
  addEventListener("blur", () => {
    for (const id of [...waiting.keys()]) settle(id, false);
    for (const p of new Set(held.values())) if (p) onRelease(p);
    held.clear();
  });
  el.keys.addEventListener("contextmenu", (e) => e.preventDefault()); // a long press is a held note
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
export function paintKeys(list: { pitch: number; colour?: string }[]): void {
  for (const k of lit) {
    k.classList.remove("down");
    k.style.removeProperty("--part");
  }
  lit = [];
  for (const { pitch, colour } of list) {
    const k = keyEls.get(pitch);
    if (!k) continue;
    k.classList.add("down");
    if (colour) k.style.setProperty("--part", colour);
    lit.push(k);
  }
}

/** Mark keys for a moment or until they are marked otherwise. */
export function markKey(pitch: number, mark: "next" | "hit" | "miss", on: boolean, colour?: string): void {
  const k = keyEls.get(pitch);
  if (!k) return;
  k.classList.toggle(mark, on);
  if (colour) k.style.setProperty("--next", colour);
}

/** A key held for a note that has to sound: it fills from the bottom as the note sounds; null takes it off. */
export function holdKey(pitch: number, part: number | null, colour?: string): void {
  const k = keyEls.get(pitch);
  if (!k) return;
  k.classList.toggle("hold", part !== null);
  if (part === null) k.style.removeProperty("--hold");
  else k.style.setProperty("--hold", part.toFixed(3));
  if (colour) k.style.setProperty("--next", colour);
}

export const activeKeyList = (): { pitch: number; colour?: string }[] =>
  [...state.active]
    .map((id) => ({ pitch: state.pitches[id] ?? -1, colour: colourVar(state.noteStaff[id] ?? 1) }))
    .filter((x) => x.pitch >= 0);

// ---------- falling notes ----------

const LOOKAHEAD_MS = 3000;
let fallingOn = true;
/** Notes held in a game, by pitch, with how far they have sounded. */
let holding = new Map<number, number>();

export function setHolding(to: Map<number, number>): void {
  holding = to;
}
let palette: Record<string, string> | null = null;

export function invalidatePalette(): void {
  palette = null;
}

export function setFalling(on: boolean): void {
  fallingOn = on;
  el.falling.hidden = !on;
  drawFalling(playhead(), shownStaff);
}

function cssVar(name: string): string {
  if (!palette) {
    const style = getComputedStyle(document.documentElement);
    palette = {};
    for (const k of ["--color-line", "--color-ok", "--color-p1", "--color-p2", "--color-p3", "--color-p4", "--color-pp"]) {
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
  const colours: Record<number, string> = {};
  const colourOf = (staff: number) => {
    return (colours[staff] ??= state.tints[staff] ?? cssVar(`--color-${state.colour[staff] ?? "p1"}`));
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
    // A note held in a game: what is still to sound is outlined, and a glow at the keys grows as it sounds
    const part = n.on <= nowMs ? holding.get(n.pitch) : undefined;
    if (part !== undefined) {
      ctx.globalAlpha = 1;
      ctx.lineWidth = 2;
      ctx.strokeStyle = cssVar("--color-ok");
      ctx.stroke();
      const glow = Math.max(3, Math.min(24, 4 + part * 20));
      ctx.fillStyle = cssVar("--color-ok");
      ctx.fillRect(bx - 1, H - glow, bw + 2, glow);
    }
  }
  ctx.globalAlpha = 1;
}
