import "./style.css";

import { api, postJson } from "./api";
import { audioCtx } from "./audition";
import { el, h, setStatus, statusIs } from "./dom";
import { buildKeyboard, drawFalling, invalidatePalette, setFalling, setKeyLabels } from "./keyboard";
import { editPitch, initEdit } from "./edit";
import { initKeySize } from "./keysize";
import { NEW_ABC } from "./music";
import { showChecks } from "./check";
import { initPlayer, pause, seekBy, seekTo, setAudio, showMeasure, togglePlay } from "./player";
import {
  debounce, hear, initParts, loadInfo, loadScore, render, setExpressive, setTranspose, setZoom,
} from "./score";
import { initPrinted } from "./printed";
import { initSaved } from "./saved";
import { addScan, initScans } from "./scans";
import { audibleStaff, state } from "./state";
import { store } from "./store";
import { stopMic, toggleMic } from "./tuner";
import type { AiWorkerStatus, Health, Sample, ScoreMeta } from "./types";

// ---------- menus: popovers placed under (or, in the dock, above) the button that opened them ----------

function findInvoker(menu: HTMLElement, e?: ToggleEvent): HTMLElement | null {
  const src = (e as { source?: Element | null } | undefined)?.source;
  if (src instanceof HTMLElement) return src;
  return document.querySelector<HTMLElement>(`[popovertarget="${menu.id}"][data-last]`)
    ?? document.querySelector<HTMLElement>(`[popovertarget="${menu.id}"]`);
}

function placeMenu(menu: HTMLElement, invoker: HTMLElement): boolean {
  const r = invoker.getBoundingClientRect();
  if (!r.width && !r.height) {
    menu.hidePopover();
    return false;
  }
  const m = menu.getBoundingClientRect();
  const above = r.top > innerHeight / 2;
  const left = Math.max(8, Math.min(r.left, innerWidth - m.width - 8));
  menu.style.left = `${left}px`;
  menu.style.top = above ? `${Math.max(8, r.top - m.height - 6)}px` : `${r.bottom + 6}px`;
  return true;
}

function initMenus(): void {
  const menus = [...document.querySelectorAll<HTMLElement>("[popover]")];
  for (const menu of menus) {
    menu.addEventListener("toggle", (ev) => {
      const e = ev as ToggleEvent;
      const open = e.newState === "open";
      const invoker = findInvoker(menu, e);
      invoker?.setAttribute("aria-expanded", String(open));
      if (!open || !invoker) return;
      if (placeMenu(menu, invoker)) {
        menu.querySelector<HTMLElement>("button, a, input, select")?.focus({ preventScroll: true });
      }
    });
  }
  addEventListener("resize", () => {
    for (const menu of menus) {
      if (!menu.matches(":popover-open")) continue;
      const invoker = findInvoker(menu);
      if (invoker) placeMenu(menu, invoker);
    }
  });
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
}

function selectTab(name: string, remember = true): void {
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
    if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
    const tabs = [...el.tabs.querySelectorAll<HTMLElement>("[role=tab]:not([hidden])")];
    if (!tabs.length) return;
    e.preventDefault();
    const i = tabs.findIndex((t) => t.getAttribute("aria-selected") === "true");
    const nextIdx = e.key === "Home"
      ? 0
      : e.key === "End"
        ? tabs.length - 1
        : (i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    const next = tabs[nextIdx];
    if (next?.dataset.tab) {
      selectTab(next.dataset.tab);
      next.focus();
    }
  });
  selectTab(store.get("tab") ?? "parts", false);
  // Keep the mobile overlay panel above the dock
  new ResizeObserver(() => document.documentElement.style.setProperty("--dock-h", `${el.dock.offsetHeight}px`)).observe(el.dock);
}

// ---------- theme ----------

function applyTheme(next: "light" | "dark"): void {
  document.documentElement.dataset.theme = next;
  invalidatePalette();
  drawFalling(el.audio.currentTime * 1000, audibleStaff);
  showMeasure(state.currentMeasure);
}

function initTheme(): void {
  el.themeBtn.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    store.set("theme", next);
    applyTheme(next);
  });
  const scheme = matchMedia("(prefers-color-scheme: dark)");
  scheme.addEventListener("change", () => {
    const saved = store.get("theme");
    if (saved !== "dark" && saved !== "light") applyTheme(scheme.matches ? "dark" : "light");
  });
}

// ---------- keyboard dock options ----------

function initDock(): void {
  buildKeyboard((p) => {
    hear([{ pitch: p }], 0.8);
    editPitch(p);
  });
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
  initKeySize();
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

// ---------- health, ROG GPU AI status, and samples ----------

function renderAiWorker(w: AiWorkerStatus | null | undefined): void {
  state.aiWorker = w ?? null;
  if (w?.configured && w.online) {
    const ms = w.latencyMs != null ? ` (${Math.round(w.latencyMs)} ms)` : "";
    el.aiDot.className = "size-2 shrink-0 rounded-full bg-ok";
    el.aiBadge.textContent = `ROG GPU · Online${ms}`;
    const parts = [w.gpu, w.models?.length ? w.models.join(", ") : null].filter(Boolean);
    el.aiDetail.textContent = parts.join(" · ");
    el.aiBadge.title = [w.url, ...parts].filter(Boolean).join(" · ");
  } else if (w?.configured) {
    el.aiDot.className = "size-2 shrink-0 rounded-full bg-warm";
    el.aiBadge.textContent = "Local engine (ROG offline)";
    el.aiDetail.textContent = "Using local partitura rules";
    el.aiBadge.title = [w.url, w.error].filter(Boolean).join(" — ") || "ROG GPU worker unreachable; using local fallback";
  } else {
    el.aiDot.className = "size-2 shrink-0 rounded-full bg-ink-soft/50";
    el.aiBadge.textContent = "Local engine";
    el.aiDetail.textContent = "Set ROG_AI_URL for remote GPU OMR & phrasing";
    el.aiBadge.title = "";
  }
}

async function refreshAiStatus(): Promise<void> {
  if (el.aiRefresh.disabled) return;
  const wasOnline = Boolean(state.aiWorker?.online);
  el.aiRefresh.disabled = true;
  el.aiBadge.textContent = "Checking ROG GPU…";
  try {
    const next = await api.aiStatus();
    renderAiWorker(next);
    if (!wasOnline && next.online && state.id && state.expressive) {
      void render({ reloadAudio: state.source === "piano", keepPosition: true });
    }
  } catch {
    renderAiWorker(state.aiWorker ? { ...state.aiWorker, online: false } : null);
  } finally {
    el.aiRefresh.disabled = false;
  }
}

async function loadHealth(): Promise<void> {
  try {
    const health = await api<Health>("/api/health");
    state.soundfont = health.soundfont.ready;
    renderAiWorker(health.aiWorker);
    if (health.expressive === false) {
      el.expressive.disabled = true;
      if (state.expressive) setExpressive(false);
    } else {
      el.expressive.disabled = false;
    }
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
  if (/\.(png|jpe?g|pdf)$/i.test(file.name)) {
    await addScan(file);
    return;
  }
  setStatus(`Opening ${file.name}…`, "busy");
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
  let dragDepth = 0;
  const hasFiles = (e: DragEvent) => Boolean(e.dataTransfer?.types.includes("Files"));
  addEventListener("dragenter", (e) => {
    if (!hasFiles(e)) return;
    dragDepth++;
    el.score.classList.add("drop-target");
  });
  addEventListener("dragover", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
  });
  addEventListener("dragleave", (e) => {
    if (!hasFiles(e)) return;
    if (--dragDepth <= 0) {
      dragDepth = 0;
      el.score.classList.remove("drop-target");
    }
  });
  addEventListener("drop", (e) => {
    dragDepth = 0;
    el.score.classList.remove("drop-target");
    if (!hasFiles(e)) return;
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
  el.expressive.checked = state.expressive;
  el.expressive.setAttribute("aria-checked", String(state.expressive));
  el.expressive.addEventListener("change", () => setExpressive(el.expressive.checked));
  el.aiRefresh.addEventListener("click", () => void refreshAiStatus());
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
  addEventListener("pagehide", stopMic);
}

// ---------- boot ----------

async function openFromHash(): Promise<void> {
  const id = location.hash.slice(1);
  if (!/^[0-9a-f]{32}$/.test(id) || id === state.id) return;
  await api<ScoreMeta>(`/api/scores/${id}`)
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
initPrinted();
initEdit({
  redraw: () => render({ reloadAudio: false, keepPosition: true }),
  withAudio: async (play) => {
    state.audioStale = false;
    await render({ reloadAudio: true, keepPosition: true });
    if (play && state.pending) state.pending.wasPlaying = true;
    void loadInfo();
  },
  hear: (pitch, staff) => hear([{ pitch, staff }], 0.7),
  seek: seekTo,
  checks: () => showChecks(seekTo),
  plainPitch: () => {
    if (state.transpose) setTranspose(0);
  },
});
initShortcuts();
el.play.addEventListener("click", () => audioCtx(), { capture: true });
await Promise.all([loadHealth(), loadSamples().catch(() => undefined), initSaved((meta) => loadScore(meta))]);
addEventListener("hashchange", () => void openFromHash());
await openFromHash();
initScans((meta) => loadScore(meta)); // after the open score is known, so a finished scan doesn't replace it
