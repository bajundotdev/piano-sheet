// The bar being corrected as it is printed on the scan, beside the sheet.

import { api } from "../services/api";
import { el } from "../core/dom";
import { state } from "../core/state";
import { store } from "../core/store";

interface System {
  page: number;
  y1: number;
  y2: number;
  unit: number;
  staves: [number, number][];
  /** For every staff of the score, which staff of this system it is. */
  rows: (number | null)[];
}

interface Print {
  pages: [number, number][];
  systems: System[];
  bars: ({ system: number; x1: number; x2: number; exact: boolean } | null)[];
}

interface Target {
  bar: number;
  staff: number;
  name: string;
}

const home = el.printed.nextSibling;
const parent = el.printed.parentElement!;

let print: Print | null = null;
let of: string | null = null; // the score that print or its error belongs to
let problem = "";
let target: Target | null = null;
let showing = false;
let allParts = false;
let zoom = 1;
let shown = "";

export const printWanted = (): boolean => store.get("print") !== "0";

const isScan = (): boolean => Boolean(state.meta?.scan);

export function togglePrint(): void {
  store.set("print", printWanted() ? "0" : "1");
  if (!printWanted()) hidePrint();
}

export function hidePrint(): void {
  showing = false;
  el.printed.hidden = true;
}

/** Show the bar of a note, or ask for one. */
export function showPrint(wanted: Target | null): void {
  if (!printWanted() || !isScan()) {
    hidePrint();
    return;
  }
  if (wanted) target = wanted;
  if (of !== state.id) {
    print = null;
    problem = "";
    target = wanted;
    shown = "";
    void load();
  }
  if (!showing) {
    showing = true;
    place();
    el.printed.hidden = false;
  }
  draw();
}

async function load(): Promise<void> {
  const id = state.id;
  of = id;
  try {
    const found = await api<Print>(`/api/scores/${id}/print`);
    if (of !== id) return;
    print = found;
  } catch (e) {
    if (of !== id) return;
    problem = (e as Error).message;
  }
  if (showing) draw();
}

/** In rem, how wide the workspace is. */
const room = (): number => el.frame.clientWidth / parseFloat(getComputedStyle(document.documentElement).fontSize);
/** The inspector lies over the sheet below this, so it isn't a place for the print (see sheet.css). */
const INSPECTOR = 56;
const COLUMN = 64;

function placeNow(): "strip" | "panel" | "column" {
  const inspector = !el.sidebar.hidden;
  return room() < (inspector ? INSPECTOR : COLUMN) ? "strip" : inspector ? "panel" : "column";
}

/** In the inspector if it is open, beside the sheet if not, and above it where there is little room. */
function place(): void {
  shown = ""; // moving or hiding it loses where it was scrolled to
  const to = placeNow();
  el.printed.dataset.place = to;
  if (to === "strip") el.strip.append(el.printed);
  else if (to === "panel") el.sidebar.prepend(el.printed);
  else parent.insertBefore(el.printed, home);
}

function say(text: string): void {
  el.printedLabel.textContent = text;
  el.printedLabel.title = text;
}

function draw(): void {
  const bar = target && print?.bars[target.bar];
  const system = bar ? print?.systems[bar.system] : undefined;
  for (const b of [el.printedAll, el.printedIn, el.printedOut]) b.disabled = !system;
  if (!print || !target || !bar || !system) {
    el.printedPage.hidden = true;
    el.printedLabel.classList.remove("truncate"); // an explanation is read in full
    say(problem || (!print ? "Finding the bars on the page…" : !target ? "Choose a note to see its bar in print." : "This bar wasn't found on the page."));
    return;
  }
  const row = system.rows[target.staff] ?? null;
  say(`Bar ${target.name}, page ${system.page + 1}${bar.exact ? "" : ", about here"}`);
  el.printedLabel.classList.add("truncate");
  el.printedPage.hidden = false;
  const url = `/api/scores/${state.id}/print/${system.page}.jpg`;
  if (el.printedImg.getAttribute("src") !== url) el.printedImg.src = url;
  el.printedImg.alt = `Page ${system.page + 1} of the scan`;

  // What has to be seen: the bar and a little of its neighbours, on this staff or on all of them
  const [width, height] = print.pages[system.page]!;
  const staff = row === null || allParts ? undefined : system.staves[row];
  const spaces = staff ? 5.5 : 4;
  const y1 = (staff ? staff[0] : system.y1) - spaces * system.unit;
  const y2 = (staff ? staff[1] : system.y2) + spaces * system.unit;
  const margin = (bar.x2 - bar.x1) * 0.08;
  const x1 = bar.x1 - margin, x2 = bar.x2 + margin;
  const view = el.printedView;
  // Scale: how wide the whole page is on screen
  const fit = Math.min(view.clientWidth / (x2 - x1), (view.clientHeight / (y2 - y1)) * (width / height));
  const w = Math.max(100, Math.min(fit, 2600) * zoom);
  const hh = (w * height) / width;
  el.printedPage.style.width = `${w}px`;
  el.printedPage.style.height = `${hh}px`;
  const band = el.printedBand;
  band.toggleAttribute("data-about", !bar.exact);
  const pad = (staff ? 3.2 : 1.6) * system.unit;
  const top = (staff ? staff[0] : system.y1) - pad, bottom = (staff ? staff[1] : system.y2) + pad;
  band.style.left = `${bar.x1 * w}px`;
  band.style.width = `${(bar.x2 - bar.x1) * w}px`;
  band.style.top = `${top * hh}px`;
  band.style.height = `${(bottom - top) * hh}px`;
  // Another note of the same bar leaves it where it was dragged to
  const key = [of, target.bar, row, allParts, zoom, view.clientWidth, view.clientHeight].join();
  if (key === shown) return;
  shown = key;
  view.scrollTo(((x1 + x2) / 2) * w - view.clientWidth / 2, ((y1 + y2) / 2) * hh - view.clientHeight / 2);
}

export function initPrinted(): void {
  el.printedAll.addEventListener("click", () => {
    allParts = !allParts;
    zoom = 1;
    el.printedAll.setAttribute("aria-pressed", String(allParts));
    draw();
  });
  const by = (factor: number) => {
    zoom = Math.min(4, Math.max(0.4, zoom * factor));
    draw();
  };
  el.printedIn.addEventListener("click", () => by(1.25));
  el.printedOut.addEventListener("click", () => by(0.8));
  for (const b of [el.printedAll, el.printedIn, el.printedOut]) b.addEventListener("pointerdown", (e) => e.preventDefault());
  el.printedImg.addEventListener("error", () => {
    el.printedPage.hidden = true;
    say("This page couldn't be shown.");
  });
  const again = () => {
    if (!showing) return;
    place();
    draw();
  };
  new ResizeObserver(() => el.printed.dataset.place !== placeNow() && again()).observe(el.frame);
  new MutationObserver(again).observe(el.sidebar, { attributeFilter: ["hidden"] });
  new ResizeObserver(() => showing && draw()).observe(el.printedView);
}
