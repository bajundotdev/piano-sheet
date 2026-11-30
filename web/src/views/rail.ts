// The rail: where to go, the scores opened last, and whether the ROG is there.

import { setTheme } from "./theme";
import { run } from "../core/commands";
import { el, h } from "../core/dom";
import { icon } from "../core/icons";
import { closeDrawers, railOpen, setRail, width } from "../core/layout";
import { recent } from "../core/library-query";
import { route } from "../core/router";
import { describeWorker, status } from "../services/health";
import { library, opened } from "../services/library";
import { openSaved } from "../services/open";

const RECENTS = 5;

function drawRecents(): void {
  const now = route.get();
  const rows = recent(library.get().rows.filter((r) => r.status === "ready"), opened.get(), RECENTS);
  el.recentsBox.hidden = rows.length === 0;
  el.recents.replaceChildren(
    ...rows.map((r) => {
      const a = h("a", { class: "rail-item", href: `#${r.id}`, title: r.name }, icon("doc"), h("span", {}, r.name));
      if (now.screen === "score" && now.id === r.id) a.setAttribute("aria-current", "page");
      a.addEventListener("click", (e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey) return;
        e.preventDefault();
        closeDrawers();
        void openSaved(r);
      });
      return h("li", {}, a);
    }),
  );
}

function drawPlace(): void {
  const screen = route.get().screen;
  document.body.dataset.screen = screen;
  el.rail.querySelector('[data-nav="projects"]')?.[screen === "projects" ? "setAttribute" : "removeAttribute"]("aria-current", "page");
  el.railNew.classList.toggle("btn-primary", screen !== "home");
  closeDrawers();
  drawRecents();
}

function drawOpen(): void {
  const open = railOpen.get();
  const over = width.get() !== "wide";
  document.body.dataset.rail = open ? "open" : "closed";
  el.railScrim.hidden = !(open && over);
  const label = open ? "Make the navigation smaller" : "Open the navigation";
  el.railClose.setAttribute("aria-label", label);
  el.railClose.title = label;
  el.railClose.setAttribute("aria-expanded", String(open));
}

export function initRail(): void {
  library.watch(drawRecents);
  opened.watch(drawRecents);
  route.watch(drawPlace);
  railOpen.watch(drawOpen);
  width.watch(drawOpen);
  el.railClose.addEventListener("click", () => setRail(!railOpen.get()));
  for (const b of document.querySelectorAll(".rail-open")) b.addEventListener("click", () => setRail(true));
  el.railScrim.addEventListener("click", closeDrawers);
  addEventListener("keydown", (e) => {
    if (e.key === "Escape" && railOpen.get() && width.get() !== "wide") closeDrawers();
  });
  el.railSearch.addEventListener("click", () => run("search"));
  el.railKeys.addEventListener("click", () => run("help"));
  el.themeBtn.addEventListener("click", () => setTheme());
  status.watch((s) => {
    const d = describeWorker(s?.worker ?? null, s?.checking);
    el.railDot.dataset.tone = d.tone;
    el.railEngineText.textContent = d.text;
    el.railEngine.title = d.title || d.text;
  });
}
