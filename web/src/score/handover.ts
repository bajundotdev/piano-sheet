// Where the parts can't be mixed here (Safari: stems.ts), a change of the mix is rendered by the server. So that the
// music doesn't stop meanwhile, the new mix loads in a second, muted <audio> element while the old one plays on. When
// it can play, it starts where the old one is, is brought in step with it, and takes its place in one go.

import { el } from "../core/dom";
import { swapAudio } from "../core/audioel";

/** Seconds apart at most when the new mix takes over: about a frame and a half. */
export const IN_STEP = 0.025;
/** How long the server may take to render a mix. */
const RENDER_MS = 180_000;
const SEEK_MS = 5_000;

let pending: HTMLAudioElement | null = null;

/** Whether `good` happens to the element before `bad` or the time runs out. */
function waitFor(a: HTMLMediaElement, good: string, ms: number, bad = "error"): Promise<boolean> {
  return new Promise((resolve) => {
    const done = (ok: boolean) => {
      clearTimeout(timer);
      a.removeEventListener(good, yes);
      a.removeEventListener(bad, no);
      resolve(ok);
    };
    const yes = () => done(true);
    const no = () => done(false);
    const timer = setTimeout(no, ms);
    a.addEventListener(good, yes);
    a.addEventListener(bad, no);
  });
}

function drop(a: HTMLMediaElement): void {
  a.pause();
  a.removeAttribute("src");
  a.load();
}

/** A mix is on its way. */
export const handingOver = (): boolean => pending !== null;

/** Forget the mix on its way: another change, or a new piece, comes instead. */
export function cancelHandover(): void {
  if (!pending) return;
  const a = pending;
  pending = null;
  drop(a);
}

/**
 * Play `url` in place of the mix playing now, without stopping it. `done(true)` once the new mix is heard;
 * `done(false)` if it can't be played, and the old one plays on.
 */
export function handOver(url: string, make: () => HTMLAudioElement, done: (ok: boolean) => void): void {
  cancelHandover();
  const next = make();
  pending = next;
  next.preload = "auto";
  next.preservesPitch = true;
  next.muted = true;
  next.src = url;
  void inStep(next).then((ok) => {
    if (pending !== next) return; // a later change came in meanwhile
    pending = null;
    if (ok) take(next);
    else drop(next);
    done(ok);
  });
}

/** Load `next`, and play it in step with the <audio> element, unheard. */
async function inStep(next: HTMLAudioElement): Promise<boolean> {
  const alive = () => pending === next;
  if (!(await waitFor(next, "canplay", RENDER_MS)) || !alive()) return false;
  if (el.audio.paused) return true; // stopped meanwhile: take() puts it where the old one stopped
  next.playbackRate = el.audio.playbackRate;
  // A seek costs a moment before the element plays on: aim ahead by what the last one cost
  let lead = 0;
  for (let i = 0; i < 6; i++) {
    next.currentTime = Math.max(0, el.audio.currentTime + lead);
    if (!(await waitFor(next, "seeked", SEEK_MS)) || !alive()) return false;
    if (next.paused) {
      try {
        await next.play();
      } catch {
        return false;
      }
    }
    if (!(await moving(next)) || !alive()) return false;
    if (el.audio.paused) return true;
    const behind = el.audio.currentTime - next.currentTime;
    if (Math.abs(behind) <= IN_STEP) return true;
    lead += behind;
  }
  return true; // as near as it gets: better than stopping
}

/** Whether the element's clock runs on, and not only stands where a seek put it. */
function moving(a: HTMLMediaElement): Promise<boolean> {
  const from = a.currentTime;
  return new Promise((resolve) => {
    const started = Date.now();
    const look = setInterval(() => {
      if (a.currentTime !== from && !a.paused) {
        clearInterval(look);
        resolve(true);
      } else if (Date.now() - started > SEEK_MS) {
        clearInterval(look);
        resolve(false);
      }
    }, 10);
  });
}

/** The new mix in place of the old one, heard from the same moment on. */
function take(next: HTMLAudioElement): void {
  const old = el.audio;
  next.playbackRate = old.playbackRate;
  if (old.paused) {
    next.pause();
    next.currentTime = old.currentTime;
  }
  next.muted = false;
  swapAudio(next);
  drop(old);
}
