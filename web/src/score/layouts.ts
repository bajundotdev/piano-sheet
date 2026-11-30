// How the sheet is laid out: each way says what to ask of the engraver and how wide a page is on screen.

import { signal } from "../core/signal";
import { store } from "../core/store";

export type LayoutName = "page" | "wide" | "tall";

export interface SheetLayout {
  title: string;
  /** The lines are broken anew when the sheet or the notes change size. */
  reflows: boolean;
  /** What to ask for, in the units of the engraver. */
  request(available: number, zoom: number): { width: number; scale: number };
  /** The width of a page on screen, in px. */
  pageWidth(drawn: number, available: number, zoom: number): number;
}

/** The zoom that shows music at its own size. */
export const PLAIN = 40;
/** A4 on a screen, at 96 px to the inch. */
const A4 = 794;

export const LAYOUTS: Record<LayoutName, SheetLayout> = {
  page: {
    title: "A4 pages",
    reflows: false,
    request: () => ({ width: 2100, scale: PLAIN }),
    pageWidth: (_, available, zoom) => (Math.min(A4, available) * zoom) / PLAIN,
  },
  wide: {
    title: "One line, without end",
    reflows: false,
    request: () => ({ width: 60000, scale: PLAIN }),
    pageWidth: (drawn, _, zoom) => (drawn * zoom) / PLAIN,
  },
  tall: {
    title: "One page, without end",
    reflows: true,
    request: (available, zoom) => ({ width: Math.round((Math.max(280, available) * 100) / zoom), scale: zoom }),
    pageWidth: (_, available) => available,
  },
};

const kept = store.get("sheet");
export const layout = signal<LayoutName>(kept && kept in LAYOUTS ? (kept as LayoutName) : "tall");
export const current = (): SheetLayout => LAYOUTS[layout.get()];

export function setLayout(name: LayoutName): void {
  store.set("sheet", name);
  layout.set(name);
}
