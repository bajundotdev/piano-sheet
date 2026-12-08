// A colour of one's own for each staff: on the sheet, the keys and the falling notes. Kept with the score on this device.

import { el, h } from "../core/dom";
import { event } from "../core/signal";
import { state } from "../core/state";
import { store } from "../core/store";

export const tinted = event();

const key = (): string => `tints:${state.id}`;
const HEX = /^#[0-9a-f]{6}$/i;
let of: string | null = null;

export function loadTints(): void {
  if (of === state.id) return;
  of = state.id;
  state.tints = {};
  try {
    const kept = JSON.parse(store.get(key()) ?? "{}") as Record<string, unknown>;
    for (const [n, hex] of Object.entries(kept)) if (typeof hex === "string" && HEX.test(hex)) state.tints[Number(n)] = hex;
  } catch {
    /* not kept */
  }
}

function setTint(n: number, hex: string): void {
  state.tints = { ...state.tints, [n]: hex };
  store.set(key(), JSON.stringify(state.tints));
  tinted.emit();
}

export function resetTints(): void {
  state.tints = {};
  store.set(key(), "{}");
  tinted.emit();
}

const own = (n: number): string => {
  const hex = getComputedStyle(document.documentElement).getPropertyValue(`--color-${state.colour[n] ?? "p1"}`).trim();
  return HEX.test(hex) ? hex : "#7c5cd6";
};

/** The dot of a staff, which opens the choice of its colour. */
export function colourInput(n: number, name: string): HTMLInputElement {
  const input = h("input", { type: "color", class: "colour", value: state.tints[n] ?? own(n), title: `Colour of ${name}` });
  input.setAttribute("aria-label", `Colour of ${name}`);
  input.addEventListener("input", () => setTint(n, input.value));
  const stop = tinted.on(() => {
    if (input.isConnected) input.value = state.tints[n] ?? own(n);
    else stop();
  });
  return input;
}

/** Notes the reader guessed are drawn in the guess colour (--color-guess, set apart from the bar checks and the parts). */
export function markGuessed(ids: string[]): void {
  for (const n of el.score.querySelectorAll(".guessed")) n.classList.remove("guessed");
  for (const id of ids) el.score.querySelector(`[data-id="${CSS.escape(id)}"]`)?.classList.add("guessed");
}
