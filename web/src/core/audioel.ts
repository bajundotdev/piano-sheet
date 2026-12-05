// The <audio> element can be replaced while it plays (score/handover.ts): listen to it through onAudio, and the
// listener moves with it.

import { el } from "./dom";

const listeners: [string, EventListener][] = [];

/** Listen to the <audio> element, whichever element it is by then. */
export function onAudio<K extends keyof HTMLMediaElementEventMap>(
  type: K,
  fn: (e: HTMLMediaElementEventMap[K]) => void,
): void {
  listeners.push([type, fn as EventListener]);
  el.audio.addEventListener(type, fn);
}

/** Put `next` where the <audio> element is, listeners and all. The old one is returned as it was, heard no more. */
export function swapAudio(next: HTMLAudioElement): HTMLAudioElement {
  const old = el.audio;
  for (const [type, fn] of listeners) {
    old.removeEventListener(type, fn);
    next.addEventListener(type, fn);
  }
  next.id = old.id;
  next.preload = old.preload;
  if (old.isConnected) old.replaceWith(next);
  el.audio = next;
  return old;
}
