// Placeholders shaped like a sheet, shown while a score is opened or engraved again.
// Grey blocks with one light sweeping across them all at once, as a news feed does while it loads.

import { el, h } from "../core/dom";

function bone(cls: string, style = ""): HTMLElement {
  const b = h("span", { class: `bone ${cls}` });
  if (style) b.style.cssText = style;
  return b;
}

/** One line of music: a brace, five staff lines and a few bars of notes. */
function system(staves: number): HTMLElement {
  const sys = h("div", { class: "skel-system" });
  sys.append(bone("skel-brace"));
  const lines = h("div", { class: "skel-staves" });
  for (let s = 0; s < staves; s++) {
    const staff = h("div", { class: "skel-staff" });
    for (let l = 0; l < 5; l++) staff.append(bone("skel-line"));
    // note heads at a few heights, so it reads as music and not as text
    for (let n = 0; n < 7; n++) {
      const x = 8 + n * 13 + ((s * 5 + n * 3) % 4);
      const y = 10 + (((n * 37 + s * 11) % 5) * 18);
      staff.append(bone("skel-head", `left:${x}%;top:${y}%`));
    }
    lines.append(staff);
  }
  sys.append(lines);
  return sys;
}

function page(first: boolean, systems: number): HTMLElement {
  const p = h("div", { class: "page skel-page" });
  if (first) {
    p.append(
      h("div", { class: "skel-head-block" }, bone("skel-title"), bone("skel-subtitle"), bone("skel-composer")),
    );
  }
  for (let i = 0; i < systems; i++) p.append(system(2));
  return p;
}

/** Put grey placeholders where the score will be. */
export function showSkeleton(layoutName: string): void {
  el.score.dataset.layout = layoutName;
  el.score.removeAttribute("data-rendering");
  const pages = layoutName === "page" ? [page(true, 4), page(false, 5)] : layoutName === "wide" ? [page(true, 1)] : [page(true, 5)];
  const wrap = h("div", { class: "skel" }, h("span", { class: "sr-only" }, "Engraving the score…"), ...pages);
  for (const p of pages) p.setAttribute("aria-hidden", "true");
  el.score.replaceChildren(wrap);
  el.score.setAttribute("aria-busy", "true");
}

/** The pages that are there are being drawn again: let them shimmer until the new ones come. */
export function markRendering(on: boolean): void {
  if (on && el.score.querySelector(".page:not(.skel-page)")) el.score.dataset.rendering = "";
  else el.score.removeAttribute("data-rendering");
  el.score.setAttribute("aria-busy", String(on));
}

export const hasSkeleton = (): boolean => Boolean(el.score.querySelector(".skel"));
