// The piano keys on this device: drag the grip for height, choose how many keys are on screen in the display menu.
// With fewer than all of them, the keyboard slides: swipe it left or right, or drag the strip above it.

import { el, h } from "../core/dom";
import { drawFalling, keySpan, setSwipe } from "./keyboard";
import { moving, playhead } from "../core/playhead";
import { shownStaff } from "../core/state";
import { store } from "../core/store";

const WHITE_KEYS = 52;
const ALL = 88;
const MIN_COUNT = 8;
const PRESETS = [13, 25, 37, 49, 61, ALL];
const MIN_HEIGHT = 64;
/** Touch targets a fingertip fits: a real white key is about 23 mm, or 88 CSS px, wide. */
const FINGER = { width: 56, height: 220 };
const ROOMY = 24; // from this width, every white key has room for its letter
const SHEET_LEFT = 96; // the sheet keeps at least this much of the screen
const STEP = 16;

const saved = (key: string): number => Number(store.get(key)) || 0;
let height = 0; // 0: the default for this screen
let count = ALL; // how many keys the screen shows
let touched = 0; // when the strip was last moved by hand

const touch = matchMedia("(any-pointer: coarse)");
const defaultHeight = (): number => (touch.matches && innerWidth >= 768 ? 160 : innerWidth >= 640 ? 112 : 96);
const view = (): number => el.keysScroll.clientWidth;
const keyHeight = (): number => parseFloat(getComputedStyle(el.keyboard).getPropertyValue("--key-h")) || defaultHeight();

/** What is left for the keys once the top bar, the controls, the falling notes and some sheet have their space. */
function maxHeight(): number {
  const sheet = el.desk.clientHeight;
  if (!sheet) return Math.max(MIN_HEIGHT, innerHeight); // not on screen
  return Math.max(MIN_HEIGHT, Math.floor(sheet + (el.keyboard.hidden ? 0 : keyHeight()) - SHEET_LEFT));
}

/** A white key's width: seven of every twelve keys are white. */
const whiteWidth = (): number => view() / (count >= ALL ? WHITE_KEYS : (count * 7) / 12);

const clamp = (v: number, lo: number, hi: number): number => Math.min(hi, Math.max(lo, v));

function apply(): void {
  const max = maxHeight();
  const px = clamp(height || defaultHeight(), MIN_HEIGHT, max);
  el.keyboard.style.setProperty("--key-h", `${px}px`);
  el.keysGrip.setAttribute("aria-valuemin", String(MIN_HEIGHT));
  el.keysGrip.setAttribute("aria-valuemax", String(max));
  el.keysGrip.setAttribute("aria-valuenow", String(px));
  el.keyHeight.min = String(MIN_HEIGHT);
  el.keyHeight.max = String(max);
  el.keyHeight.value = String(px);
  el.keyHeightVal.textContent = `${px} px`;

  const w = view();
  if (w) {
    const zoomed = count < ALL;
    const total = whiteWidth() * WHITE_KEYS;
    const middle = (el.keysScroll.scrollLeft + w / 2) / (el.keysStage.offsetWidth || w);
    el.keysStage.style.width = zoomed ? `${total}px` : "";
    el.keysScroll.scrollLeft = zoomed ? middle * total - w / 2 : 0;
    el.keysPan.hidden = !zoomed;
    el.keys.classList.toggle("roomy", whiteWidth() >= ROOMY);
    setSwipe(zoomed);
    drawThumb();
  }
  if (document.activeElement !== el.keyCount) el.keyCount.value = String(count);
  el.keysFewer.disabled = count <= MIN_COUNT;
  el.keysMore.disabled = count >= ALL;
  for (const b of el.keyPresets.querySelectorAll<HTMLElement>("button")) b.setAttribute("aria-pressed", String(Number(b.dataset.n) === count));
  drawFalling(playhead(), shownStaff);
}

function setHeight(px: number, remember = true): void {
  height = px ? clamp(Math.round(px), MIN_HEIGHT, maxHeight()) : 0;
  if (remember) store.set("keyHeight", String(height));
  apply();
}

function setCount(n: number): void {
  count = clamp(Math.round(n) || ALL, MIN_COUNT, ALL);
  store.set("keyCount", String(count));
  apply();
}

// ---------- the strip ----------

function drawThumb(): void {
  const total = el.keysStage.offsetWidth;
  if (!total) return;
  const w = view();
  el.keysThumb.style.left = `${(el.keysScroll.scrollLeft / total) * 100}%`;
  el.keysThumb.style.width = `${(w / total) * 100}%`;
  el.keysPan.setAttribute("aria-valuenow", String(Math.round((el.keysScroll.scrollLeft / Math.max(1, total - w)) * 100)));
}

function panBy(px: number): void {
  touched = performance.now();
  el.keysScroll.scrollLeft += px;
}

/** While a score plays, slide to the sounding notes when none of them is in view. */
export function followKeys(pitches: number[]): void {
  if (el.keysPan.hidden || !moving() || !el.follow.checked || !pitches.length) return;
  if (performance.now() - touched < 4000) return;
  const total = el.keysStage.offsetWidth;
  const w = view();
  const left = el.keysScroll.scrollLeft;
  const at = pitches.map((p) => {
    const { x, w: kw } = keySpan(p);
    return (x + kw / 2) * total;
  });
  if (at.some((x) => x > left && x < left + w)) return;
  const target = at.reduce((a, b) => a + b, 0) / at.length - w / 2;
  el.keysScroll.scrollTo({ left: target, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

/** Follow one pointer from press to release. */
function onDrag(node: HTMLElement, start: (e: PointerEvent) => (e: PointerEvent) => void, end: () => void = () => undefined): void {
  node.addEventListener("pointerdown", (e) => {
    if (e.button > 0 || !e.isPrimary) return;
    e.preventDefault();
    node.setPointerCapture(e.pointerId);
    node.classList.add("dragging");
    const move = start(e);
    const stop = () => {
      node.removeEventListener("pointermove", move);
      node.classList.remove("dragging");
      end();
    };
    node.addEventListener("pointermove", move);
    node.addEventListener("lostpointercapture", stop, { once: true });
  });
}

export function initKeySize(): void {
  height = saved("keyHeight");
  count = clamp(saved("keyCount") || ALL, MIN_COUNT, ALL);

  let lastTap = 0;
  let moved = false;
  onDrag(el.keysGrip, (e) => {
    const from = e.clientY;
    const was = keyHeight();
    moved = false;
    return (m) => {
      if (Math.abs(m.clientY - from) < 3 && !moved) return;
      moved = true;
      setHeight(was + from - m.clientY, false);
    };
  }, () => {
    if (moved) {
      store.set("keyHeight", String(height));
      lastTap = 0;
      return;
    }
    const now = performance.now();
    if (now - lastTap < 350) setHeight(0);
    lastTap = now;
  });
  el.keysGrip.addEventListener("keydown", (e) => {
    const by = e.key === "ArrowUp" ? STEP : e.key === "ArrowDown" ? -STEP : 0;
    if (!by) return;
    e.preventDefault();
    setHeight(keyHeight() + by);
  });

  onDrag(el.keysPan, (e) => {
    const r = el.keysPan.getBoundingClientRect();
    const t = el.keysThumb.getBoundingClientRect();
    const total = el.keysStage.offsetWidth;
    // Pressing beside the thumb brings the middle of the view there
    if (e.clientX < t.left || e.clientX > t.right) panBy(((e.clientX - r.left) / r.width) * total - view() / 2 - el.keysScroll.scrollLeft);
    const from = e.clientX;
    const was = el.keysScroll.scrollLeft;
    return (m) => {
      touched = performance.now();
      el.keysScroll.scrollLeft = was + ((m.clientX - from) / r.width) * total;
    };
  });
  el.keysPan.addEventListener("keydown", (e) => {
    const by = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!by) return;
    e.preventDefault();
    e.stopPropagation(); // not a seek
    panBy(by * whiteWidth() * 7);
  });
  el.keysScroll.addEventListener("scroll", drawThumb, { passive: true });
  el.keysScroll.addEventListener("pointerdown", () => (touched = performance.now()));
  el.keysScroll.addEventListener("touchmove", () => (touched = performance.now()), { passive: true });
  el.keysScroll.addEventListener("wheel", () => (touched = performance.now()), { passive: true });

  el.keyHeight.addEventListener("input", () => setHeight(Number(el.keyHeight.value)));
  el.keysFewer.addEventListener("click", () => setCount(count - 1));
  el.keysMore.addEventListener("click", () => setCount(count + 1));
  el.keyCount.addEventListener("input", () => {
    const n = Number(el.keyCount.value);
    if (n >= MIN_COUNT && n <= ALL) setCount(n); // half-typed numbers wait
  });
  el.keyCount.addEventListener("change", () => {
    setCount(Number(el.keyCount.value));
    el.keyCount.value = String(count);
  });
  el.keyPresets.replaceChildren(
    ...PRESETS.map((n) => {
      const b = h("button", { type: "button", class: "chip" }, n === ALL ? "All 88" : String(n));
      b.dataset.n = String(n);
      b.addEventListener("click", () => setCount(n));
      return b;
    }),
  );
  el.keysFinger.addEventListener("click", () => {
    height = FINGER.height; // kept even where it doesn't fit, e.g. until the tablet is turned upright
    store.set("keyHeight", String(height));
    setCount(Math.floor(((view() / FINGER.width) * 12) / 7));
  });
  el.keysReset.addEventListener("click", () => {
    setHeight(0);
    setCount(ALL);
  });

  // Turning the tablet, opening the keyboard or hiding the falling notes changes what fits; the choice itself is kept
  new ResizeObserver(apply).observe(el.keysScroll);
  addEventListener("resize", apply);
  apply();
}
