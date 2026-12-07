// Bars of a scan that don't add up: listed in the Parts tab and outlined on the sheet.

import { el, h } from "../core/dom";
import { boxOf } from "./loop";
import { showGuesses } from "./guesses";
import { state } from "../core/state";

let bands: HTMLElement[] = [];

const describe = (parts: { part: number; got: string; want: string }[]): string =>
  parts.map((p) => `part ${p.part}: ${p.got} instead of ${p.want}`).join(", ");

export function showChecks(seek: (ms: number) => void): void {
  for (const b of bands) b.remove();
  bands = [];
  el.reader.textContent = state.info?.reader ? `Read by ${state.info.reader}` : "";
  el.reader.hidden = !state.info?.reader;
  const list = state.info?.checkBars ?? [];
  el.checkBox.hidden = list.length === 0;
  el.checkLabel.textContent = list.length === 1 ? "Check 1 bar" : `Check ${list.length} bars`;
  const printed = [...el.score.querySelectorAll<SVGGElement>("g.measure")];
  el.checkBars.replaceChildren(
    ...list.map((c) => {
      const b = h("button", { type: "button", class: "chip", title: describe(c.parts) }, c.bar);
      b.setAttribute("aria-label", `Bar ${c.bar}, ${describe(c.parts)}`);
      b.addEventListener("click", () => {
        const node = [...el.score.querySelectorAll<SVGGElement>("g.measure")][c.index];
        node?.scrollIntoView({ block: "center" });
        const at = state.timemap.find((e) => e.measureOn && e.measureOn === node?.dataset.id);
        if (at) seek(at.tstamp);
      });
      return h("li", {}, b);
    }),
  );
  showGuesses();
  for (const c of list) {
    const node = printed[c.index];
    const page = node?.closest<HTMLElement>(".page");
    const box = node?.dataset.id ? boxOf(node.dataset.id) : null;
    if (!page || !box) continue;
    const p = page.getBoundingClientRect();
    const band = h("div", { class: "check-band", title: describe(c.parts) });
    Object.assign(band.style, {
      left: `${box.left - p.left}px`, top: `${box.top - p.top - 6}px`, width: `${box.width}px`, height: `${box.height + 12}px`,
    });
    page.prepend(band);
    bands.push(band);
  }
}
