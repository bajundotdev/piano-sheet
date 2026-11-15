import "./style.css";

import { api, postJson } from "./api";
import { audioCtx } from "./audition";
import { el, h, setStatus, statusIs } from "./dom";
import { buildKeyboard, setFalling, setKeyLabels } from "./keyboard";
import { NEW_ABC } from "./music";
import { initPlayer, pause, seekBy, setAudio, showMeasure, togglePlay } from "./player";
import {
  debounce, hear, initParts, loadInfo, loadScore, render, setTranspose, setZoom,
} from "./score";
import { state } from "./state";
import { toggleMic } from "./tuner";
import type { Health, Sample, ScoreMeta } from "./types";

const store = {
  get: (k: string): string | null => {
    try { return localStorage.getItem(k); } catch { return null; }
  },
  set: (k: string, v: string): void => {
    try { localStorage.setItem(k, v); } catch { /* private mode */ }
  },
};

// ---------- menus: popovers placed under (or, in the dock, above) the button that opened them ----------

function initMenus(): void {
  for (const menu of document.querySelectorAll<HTMLElement>("[popover]")) {
    menu.addEventListener("toggle", (e) => {
      const open = (e as ToggleEvent).newState === "open";
      const invoker = document.querySelector<HTMLElement>(`[popovertarget="${menu.id}"][data-last]`)
        ?? document.querySelector<HTMLElement>(`[popovertarget="${menu.id}"]`);
      invoker?.setAttribute("aria-expanded", String(open));
      if (!open || !invoker) return;
      const r = invoker.getBoundingClientRect();
      const m = menu.getBoundingClientRect();
      const above = r.top > innerHeight / 2;
      const left = Math.max(8, Math.min(r.left, innerWidth - m.width - 8));
      menu.style.left = `${left}px`;
      menu.style.top = above ? `${Math.max(8, r.top - m.height - 6)}px` : `${r.bottom + 6}px`;
      menu.querySelector<HTMLElement>("button, a, input, select")?.focus({ preventScroll: true });
    });
  }
  document.addEventListener("click", (e) => {
    const b = (e.target as Element).closest<HTMLElement>("[popovertarget]");
    if (!b) return;
    document.querySelectorAll("[popovertarget][data-last]").forEach((x) => x.removeAttribute("data-last"));
    b.dataset.last = "";
  }, true);
  // Close a menu after choosing something in it (switches and selects stay open)
  for (const menu of document.querySelectorAll<HTMLElement>(".menu")) {
    menu.addEventListener("click", (e) => {
      if ((e.target as Element).closest("a.menu-item, button.menu-item")) menu.hidePopover();
    });
  }
}

// ---------- side panel and tabs ----------

const narrow = matchMedia("(max-width: 767px)");

function setSidebar(open: boolean, remember = true): void {
  el.sidebar.hidden = !open;
  el.sidebarBtn.setAttribute("aria-pressed", String(open));
  if (remember && !narrow.matches) store.set("sidebar", open ? "1" : "0");
  if (state.id && !narrow.matches) rerenderAfterLayout();
}
const rerenderAfterLayout = debounce(() => el.audio.paused && void render(), 250);

function selectTab(name: string): void {
  for (const t of el.tabs.querySelectorAll<HTMLElement>("[role=tab]")) {
    const on = t.dataset.tab === name;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
  }
  for (const p of el.sidebar.querySelectorAll<HTMLElement>("[role=tabpanel]")) p.hidden = p.dataset.panel !== name;
  store.set("tab", name);
}

function initSidebar(): void {
  setSidebar(narrow.matches ? false : store.get("sidebar") !== "0", false);
  el.sidebarBtn.addEventListener("click", () => setSidebar(el.sidebar.hidden === true));
  // Crossing the breakpoint: wide screens get the remembered state back, phones start closed.
  narrow.addEventListener("change", () => setSidebar(narrow.matches ? false : store.get("sidebar") !== "0", false));
  el.tabs.addEventListener("click", (e) => {
    const t = (e.target as Element).closest<HTMLElement>("[role=tab]");
    if (t?.dataset.tab) selectTab(t.dataset.tab);
  });
  el.tabs.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    const tabs = [...el.tabs.querySelectorAll<HTMLElement>("[role=tab]:not([hidden])")];
    const i = tabs.findIndex((t) => t.getAttribute("aria-selected") === "true");
    const next = tabs[(i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
    if (next?.dataset.tab) {
      selectTab(next.dataset.tab);
      next.focus();
    }
  });
  selectTab(store.get("tab") ?? "parts");
  // Keep the mobile overlay panel above the dock
  new ResizeObserver(() => document.documentElement.style.setProperty("--dock-h", `${el.dock.offsetHeight}px`)).observe(el.dock);
}

// ---------- theme ----------

function initTheme(): void {
  el.themeBtn.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    store.set("theme", next);
    showMeasure(state.currentMeasure);
  });
}

// ---------- keyboard dock options ----------

function initDock(): void {
  buildKeyboard((p) => hear([{ pitch: p }], 0.8));
  const labels = (store.get("keyLabels") as "white" | "all" | "off" | null) ?? "white";
  const falling = store.get("falling") !== "0";
  setKeyLabels(labels);
  setFalling(falling);
  for (const s of document.querySelectorAll<HTMLSelectElement>(".view-labels")) {
    s.value = labels;
    s.addEventListener("change", () => {
      setKeyLabels(s.value as "white" | "all" | "off");
      store.set("keyLabels", s.value);
      document.querySelectorAll<HTMLSelectElement>(".view-labels").forEach((o) => (o.value = s.value));
    });
  }
  for (const c of document.querySelectorAll<HTMLInputElement>(".view-falling")) {
    c.checked = falling;
    c.addEventListener("change", () => {
      setFalling(c.checked);
      store.set("falling", c.checked ? "1" : "0");
      document.querySelectorAll<HTMLInputElement>(".view-falling").forEach((o) => (o.checked = c.checked));
    });
  }
  const showKeys = (on: boolean) => {
    el.keyboard.hidden = !on;
    el.keysBtn.setAttribute("aria-pressed", String(on));
    store.set("keys", on ? "1" : "0");
    if (on) setFalling(document.querySelector<HTMLInputElement>(".view-falling")?.checked ?? true);
  };
  showKeys(store.get("keys") !== "0");
  el.keysBtn.addEventListener("click", () => showKeys(el.keyboard.hidden === true));
  // The View menu (wide screens) and the dock's display menu (phones) both carry these switches.
  for (const [cls, onChange] of [[".view-follow", () => undefined], [".view-band", () => showMeasure(state.currentMeasure)]] as const) {
    const all = [...document.querySelectorAll<HTMLInputElement>(cls)];
    for (const c of all) {
      c.addEventListener("change", () => {
        all.forEach((o) => (o.checked = c.checked));
        onChange();
      });
    }
  }
}

// ---------- health and samples ----------

async function loadHealth(): Promise<void> {
  try {
    const health = await api<Health>("/api/health");
    state.soundfont = health.soundfont.ready;
    if (!health.soundfont.ready) {
      setStatus("The grand piano SoundFont is still downloading. Playback starts once it lands.", "busy");
      setTimeout(loadHealth, 5000);
    } else if (statusIs("busy", "SoundFont")) {
      setStatus("Grand piano ready.", "ok");
      if (state.id) setAudio();
    }
  } catch {
    setTimeout(loadHealth, 5000);
  }
}

async function loadSamples(): Promise<void> {
  const list = await api<Sample[]>("/api/samples");
  const short = (name: string) => name.replace(/\s*\(.*\)$/, "");
  el.sampleList.replaceChildren(
    ...list.map((s) => {
      const b = h("button", { type: "button", class: "menu-item flex-col items-start gap-0" },
        h("span", { class: "font-semibold" }, short(s.name)),
        h("span", { class: "text-xs text-ink-soft" }, /\((.*)\)/.exec(s.name)?.[1] ?? s.format.toUpperCase()));
      b.addEventListener("click", () => void openSample(s.file));
      return b;
    }),
  );
  el.emptySamples.replaceChildren(
    ...list.map((s) => {
      const b = h("button", { type: "button", class: "chip", title: s.name }, short(s.name));
      b.addEventListener("click", () => void openSample(s.file));
      return b;
    }),
  );
}

async function openSample(file: string): Promise<void> {
  setStatus("Opening sample…", "busy");
  try {
    await loadScore(await api<ScoreMeta>(`/api/samples/${encodeURIComponent(file)}`, { method: "POST" }));
  } catch (e) {
    setStatus((e as Error).message, "error");
  }
}

// ---------- opening files and the ABC editor ----------

async function upload(file: File): Promise<void> {
  const scan = /\.(png|jpe?g|pdf)$/i.test(file.name);
  setStatus(scan ? `Reading ${file.name} with homr. A page usually takes 20–60 seconds.` : `Opening ${file.name}…`, "busy");
  const body = new FormData();
  body.append("file", file);
  try {
    await loadScore(await api<ScoreMeta>("/api/scores/upload", { method: "POST", body }));
  } catch (e) {
    setStatus((e as Error).message, "error");
  }
}

function initFiles(): void {
  el.file.addEventListener("change", () => {
    const f = el.file.files?.[0];
    el.file.value = "";
    document.getElementById("menu-file")?.hidePopover();
    if (f) void upload(f);
  });
  addEventListener("dragover", (e) => e.preventDefault());
  addEventListener("drop", (e) => {
    e.preventDefault();
    const f = e.dataTransfer?.files[0];
    if (f) void upload(f);
  });
  el.newAbc.addEventListener("click", async () => {
    try {
      await loadScore(await postJson<ScoreMeta>("/api/scores/text", { text: NEW_ABC, format: "abc", name: "New tune" }));
      setSidebar(true);
      selectTab("abc");
      el.editor.focus();
    } catch (e) {
      setStatus((e as Error).message, "error");
    }
  });
  const save = debounce(async () => {
    if (!state.id || state.meta?.format !== "abc") return;
    try {
      const name = (/^T:(.*)$/m.exec(el.editor.value)?.[1] ?? state.meta.name).trim();
      const meta = await postJson<ScoreMeta>(`/api/scores/${state.id}/text`, { text: el.editor.value, format: "abc", name }, "PUT");
      state.meta = meta;
      el.title.textContent = meta.name;
      document.title = `${meta.name} · Sheet Piano`;
      pause();
      await render({ newScore: true });
      void loadInfo();
    } catch (e) {
      setStatus((e as Error).message, "error");
    }
  }, 700);
  el.editor.addEventListener("input", save);
}

// ---------- arrange controls ----------

function initArrange(): void {
  el.tDown.addEventListener("click", () => setTranspose(state.transpose - 1));
  el.tUp.addEventListener("click", () => setTranspose(state.transpose + 1));
  el.keyTarget.addEventListener("change", () => setTranspose(Number(el.keyTarget.value)));
  el.zoom.addEventListener("input", () => setZoom(Number(el.zoom.value)));
  el.zoomIn.addEventListener("click", () => setZoom(state.zoom + 6));
  el.zoomOut.addEventListener("click", () => setZoom(state.zoom - 6));
  el.mic.addEventListener("click", () => void toggleMic());
}

// ---------- shortcuts ----------

function initShortcuts(): void {
  addEventListener("keydown", (e) => {
    if ((e.target as Element).closest("textarea, input, select, [contenteditable]") || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.code === "Space") {
      e.preventDefault();
      audioCtx();
      togglePlay();
    } else if (e.code === "ArrowRight") seekBy(5);
    else if (e.code === "ArrowLeft") seekBy(-5);
    else if (e.key === "\\") setSidebar(el.sidebar.hidden === true);
    else if (e.key === "k" || e.key === "K") el.keysBtn.click();
    else if (e.key === "+" || e.key === "=") setZoom(state.zoom + 6);
    else if (e.key === "-") setZoom(state.zoom - 6);
  });
  let lastWidth = el.score.clientWidth;
  addEventListener("resize", debounce(() => {
    if (Math.abs(el.score.clientWidth - lastWidth) > 40) {
      lastWidth = el.score.clientWidth;
      if (el.audio.paused) void render();
    }
  }, 300));
}

// ---------- boot ----------

function openFromHash(): void {
  const id = location.hash.slice(1);
  if (!/^[0-9a-f]{32}$/.test(id) || id === state.id) return;
  api<ScoreMeta>(`/api/scores/${id}`)
    .then((m) => loadScore(m))
    .catch(() => history.replaceState(null, "", location.pathname));
}

initMenus();
initSidebar();
initTheme();
initDock();
initPlayer();
initParts();
initFiles();
initArrange();
initShortcuts();
el.play.addEventListener("click", () => audioCtx(), { capture: true });
await Promise.all([loadHealth(), loadSamples().catch(() => undefined)]);
addEventListener("hashchange", openFromHash);
openFromHash();
