// What is around the sheet: the inspector and its tabs, the piano roll, full screen.

import { el } from "../core/dom";
import { inspectorOpen, mode, scoreOnly, setInspector } from "../core/layout";
import { route } from "../core/router";
import { store } from "../core/store";
import { leaveEdit } from "../score/edit";
import { setFalling, setKeyLabels } from "../score/keyboard";
import { LAYOUTS, layout, setLayout, type LayoutName } from "../score/layouts";
import { onAudio } from "../core/audioel";

type Labels = "white" | "all" | "off";

export function selectTab(name: string, remember = true): void {
  const target = el.tabs.querySelector<HTMLElement>(`[role=tab][data-tab="${name}"]`);
  const active = target && !target.hidden ? name : "parts";
  for (const t of el.tabs.querySelectorAll<HTMLElement>("[role=tab]")) {
    const on = t.dataset.tab === active;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
  }
  for (const p of el.sidebar.querySelectorAll<HTMLElement>("[role=tabpanel]")) p.hidden = p.dataset.panel !== active;
  if (remember) store.set("tab", active);
}

export function showTab(name: string): void {
  setInspector(true);
  selectTab(name);
}

function initInspector(): void {
  inspectorOpen.watch((open) => {
    el.sidebar.hidden = !open;
    el.sidebarBtn.setAttribute("aria-pressed", String(open));
  });
  el.sidebarBtn.addEventListener("click", () => setInspector(!inspectorOpen.get()));
  el.sidebarClose.addEventListener("click", () => setInspector(false));
  el.mixerBtn.addEventListener("click", () => {
    const there = inspectorOpen.get() && document.getElementById("tab-parts")?.getAttribute("aria-selected") === "true";
    if (there) setInspector(false);
    else showTab("parts");
  });
  el.tabs.addEventListener("click", (e) => {
    const t = (e.target as Element).closest<HTMLElement>("[role=tab]");
    if (t?.dataset.tab) selectTab(t.dataset.tab);
  });
  el.tabs.addEventListener("keydown", (e) => {
    if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
    const tabs = [...el.tabs.querySelectorAll<HTMLElement>("[role=tab]:not([hidden])")];
    if (!tabs.length) return;
    e.preventDefault();
    const i = tabs.findIndex((t) => t.getAttribute("aria-selected") === "true");
    const next = tabs[e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
    if (next?.dataset.tab) {
      selectTab(next.dataset.tab);
      next.focus();
    }
  });
  selectTab(store.get("tab") ?? "parts", false);
}

export function showKeys(on: boolean): void {
  el.keyboard.hidden = !on;
  el.keysBtn.setAttribute("aria-pressed", String(on));
  store.set("keys", on ? "1" : "0");
  if (on) setFalling(document.querySelector<HTMLInputElement>(".view-falling")?.checked ?? true);
}

function initRoll(): void {
  const labels = (store.get("keyLabels") as Labels | null) ?? "white";
  const falling = store.get("falling") !== "0";
  setKeyLabels(labels);
  setFalling(falling);
  for (const s of document.querySelectorAll<HTMLSelectElement>(".view-labels")) {
    s.value = labels;
    s.addEventListener("change", () => {
      setKeyLabels(s.value as Labels);
      store.set("keyLabels", s.value);
    });
  }
  for (const c of document.querySelectorAll<HTMLInputElement>(".view-falling")) {
    c.checked = falling;
    c.addEventListener("change", () => {
      setFalling(c.checked);
      store.set("falling", c.checked ? "1" : "0");
    });
  }
  showKeys(store.get("keys") !== "0");
  el.keysBtn.addEventListener("click", () => showKeys(el.keyboard.hidden === true));
}

export function toggleFullScreen(): void {
  if (document.fullscreenElement) void document.exitFullscreen();
  else void document.documentElement.requestFullscreen?.().catch(() => undefined);
}

function initLayouts(): void {
  const buttons = [...document.querySelectorAll<HTMLButtonElement>("[data-sheet]")];
  for (const b of buttons) {
    const name = b.dataset.sheet as LayoutName;
    b.title = LAYOUTS[name].title;
    b.addEventListener("click", () => setLayout(name));
  }
  layout.watch((name) => buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.sheet === name))));
}

export const toggleOnly = (): void => scoreOnly.set(!scoreOnly.get());

/** Nothing but the score, and a small bar to play it and to come back. */
function initOnly(): void {
  scoreOnly.watch((only) => {
    if (only) leaveEdit();
    document.body.toggleAttribute("data-only", only);
    el.onlyBtn.setAttribute("aria-pressed", String(only));
    const label = only ? "Show everything (Esc)" : "Score only (O)";
    el.onlyBtn.title = label;
    el.onlyBtn.setAttribute("aria-label", only ? "Show everything" : "Score only");
    el.onlyPlay.hidden = !only;
  });
  el.onlyBtn.addEventListener("click", toggleOnly);
  el.menuOnly.addEventListener("click", () => scoreOnly.set(true));
  el.onlyPlay.addEventListener("click", () => el.play.click());
  const showPlaying = () => {
    const on = !el.audio.paused;
    el.onlyPlay.querySelector(".i-play")?.classList.toggle("hidden", on);
    el.onlyPlay.querySelector(".i-pause")?.classList.toggle("hidden", !on);
    el.onlyPlay.setAttribute("aria-label", on ? "Pause" : "Play");
  };
  for (const e of ["play", "pause", "ended"] as const) onAudio(e, showPlaying);
  route.watch((r) => r.screen !== "score" && scoreOnly.set(false));
}

/** Show the piano roll with falling notes. */
export function showRoll(): void {
  showKeys(true);
  for (const c of document.querySelectorAll<HTMLInputElement>(".view-falling")) c.checked = true;
  setFalling(true);
}

function initModes(): void {
  mode.watch((m) => {
    for (const [b, is] of [[el.viewBtn, "view"], [el.editBtn, "edit"], [el.gameBtn, "game"]] as const) b.setAttribute("aria-pressed", String(m === is));
    document.body.dataset.mode = m;
  });
  scoreOnly.watch((only) => only && mode.get() === "game" && mode.set("view"));
}

export function initScoreShell(): void {
  initModes();
  initLayouts();
  initOnly();
  initInspector();
  initRoll();
  el.fullBtn.hidden = !document.fullscreenEnabled;
  el.fullBtn.addEventListener("click", toggleFullScreen);
}
