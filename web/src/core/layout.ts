// The parts of the shell that open and close, remembered on this device.

import { signal } from "./signal";
import { store } from "./store";

export type Width = "phone" | "tablet" | "wide";

const phone = matchMedia("(max-width: 47.99rem)");
const tablet = matchMedia("(max-width: 73.99rem)");
const now = (): Width => (phone.matches ? "phone" : tablet.matches ? "tablet" : "wide");

export const width = signal<Width>(now());
for (const m of [phone, tablet]) m.addEventListener("change", () => width.set(now()));

/** Wide: the rail at full width or as icons. Narrower: whether it lies open over the page. */
export const railOpen = signal(false);
export const inspectorOpen = signal(false);

/** What the score is open for. */
export type Mode = "view" | "edit" | "game";
export const mode = signal<Mode>("view");

/** Nothing but the score. */
export const scoreOnly = signal(false);

const fresh = (w: Width): void => {
  railOpen.set(w === "wide" && store.get("rail") !== "0");
  inspectorOpen.set(w === "wide" && store.get("sidebar") !== "0");
};
width.watch(fresh);

export function setRail(open: boolean): void {
  railOpen.set(open);
  if (width.get() === "wide") store.set("rail", open ? "1" : "0");
}

export function setInspector(open: boolean): void {
  inspectorOpen.set(open);
  if (width.get() === "wide") store.set("sidebar", open ? "1" : "0");
}

/** What lies over the page gives way when something in it was chosen. */
export function closeDrawers(): void {
  if (width.get() !== "wide") railOpen.set(false);
}
