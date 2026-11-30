// Go to a bar by typing its number. The number at the playhead is shown while it isn't being typed.

import { register } from "../core/commands";
import { el, setStatus } from "../core/dom";
import { route } from "../core/router";
import { state } from "../core/state";

export interface Bar {
  id: string;
  n: number;
}

interface Hooks {
  /** What going to a bar means now. */
  go: (bar: { id: string; time: number | null; node: Element }) => void;
}

let hooks: Hooks;
let bars: Bar[] = [];

/**
 * The bar of a number, or the one nearest to it. A number may be there twice, as in two movements: then the one after
 * where we are.
 */
export function findBar(list: readonly Bar[], wanted: number, current: string | null): Bar | null {
  const same = list.filter((b) => b.n === wanted);
  if (same.length) return same[(same.findIndex((b) => b.id === current) + 1) % same.length]!;
  return list.reduce<Bar | null>((best, b) => (best && Math.abs(best.n - wanted) <= Math.abs(b.n - wanted) ? best : b), null);
}

const here = (): string | null => state.currentMeasure?.replace(/-rend\d+$/, "") ?? null;

/** The sheet was drawn: list its bars as they are printed. */
export function barsRedrawn(): void {
  bars = [...el.score.querySelectorAll<SVGGElement>("g.measure")].flatMap((m) => {
    const id = m.dataset.id;
    const n = id ? state.measureNo.get(id) : undefined;
    return id && n !== undefined ? [{ id, n }] : [];
  });
  const last = Math.max(0, ...bars.map((b) => b.n));
  el.barFind.disabled = bars.length === 0;
  el.barTotal.textContent = bars.length ? `of ${last}` : "";
  el.barFind.style.width = `${Math.max(2, String(last).length) + 1.6}ch`;
  showBar(here());
}

/** The playhead is in this bar. */
export function showBar(id: string | null): void {
  if (document.activeElement === el.barFind) return;
  const n = id ? state.measureNo.get(id) : bars[0]?.n;
  el.barFind.value = n === undefined ? "" : String(n);
}

function go(): void {
  const wanted = Number.parseInt(el.barFind.value, 10);
  const bar = Number.isNaN(wanted) ? null : findBar(bars, wanted, here());
  el.barFind.blur();
  const node = bar && state.nodes.get(bar.id);
  if (!bar || !node) {
    showBar(here());
    return;
  }
  if (bar.n !== wanted) setStatus(`There is no bar ${wanted}. This is bar ${bar.n}.`);
  const time = state.timemap.find((e) => e.measureOn?.replace(/-rend\d+$/, "") === bar.id)?.tstamp ?? null;
  hooks.go({ id: bar.id, time, node });
  node.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
  el.barFind.value = String(bar.n);
}

export function initBars(h: Hooks): void {
  hooks = h;
  el.barForm.addEventListener("submit", (e) => {
    e.preventDefault();
    go();
  });
  el.barFind.addEventListener("focus", () => el.barFind.select());
  el.barFind.addEventListener("input", () => {
    el.barFind.value = el.barFind.value.replace(/\D/g, "");
  });
  el.barFind.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    el.barFind.blur();
  });
  el.barFind.addEventListener("blur", () => showBar(here()));
  register({
    id: "bar", title: "Go to a bar", keys: ["m"], group: "Score",
    when: () => route.get().screen === "score" && bars.length > 0, run: () => el.barFind.focus(),
  });
}
