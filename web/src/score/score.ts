// Opening, engraving and arranging a score: render, parts mixer, clefs, key, info and exports.

import { isAdmin } from "../core/access";
import { api, postJson } from "../services/api";
import { playNotes } from "./audition";
import { el, h, setStatus, statusIs } from "../core/dom";
import { activeKeyList, markRange, paintKeys } from "./keyboard";
import { showChecks } from "./check";
import { editScoreChanged } from "./edit";
import { refreshLoop } from "./loop";
import { mode } from "../core/layout";
import { colourInput, loadTints, resetTints, tinted } from "./colours";
import { go } from "../core/router";
import { event } from "../core/signal";
import { status } from "../services/health";
import { markOpened } from "../services/library";
import { CLEF_NAMES, keyAfterTranspose, keyChoices, noteName, parseKey } from "../core/music";
import { pause, pianoSourceText, seekTo, setAudio, showMeasure, showNowPlaying, showTempo, tick, usePiano } from "./player";
import {
  assignColours, audibleStaff, colourVar, isPianoLabel, labelFor, levelOf, mixParams, shownStaff, state, switchedOn,
} from "../core/state";
import { current, layout } from "./layouts";
import { playingStems } from "./stems";
import { setTarget } from "./tuner";
import type { Rendered, ScoreInfo, ScoreMeta, TimemapEntry } from "../services/types";

const debounce = <A extends unknown[]>(fn: (...a: A) => void, ms: number) => {
  let t: ReturnType<typeof setTimeout> | undefined;
  return (...a: A) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...a), ms);
  };
};

/** The sheet was drawn. */
export const drawn = event();

// ---------- opening ----------

export async function loadScore(meta: ScoreMeta, { keepTranspose = false } = {}): Promise<void> {
  pause();
  state.id = meta.id;
  state.audioStale = false;
  state.meta = meta;
  state.info = null;
  showChecks(seekTo);
  renderAnnotations();
  state.muted = new Set();
  state.solo = null;
  state.levels = {};
  state.clefs = {};
  el.clefLayout.value = "";
  if (!keepTranspose) {
    state.transpose = 0;
    showTranspose();
  }
  if (state.source !== "piano") usePiano(false);
  go({ screen: "score", id: meta.id });
  markOpened(meta.id);
  el.title.textContent = meta.name;
  document.title = `${meta.name} · Piano Sheet`;
  el.facts.textContent = meta.origin === "omr" ? "Read from a scan with homr. Check it against the original." : "";
  el.tabAbc.hidden = meta.format !== "abc" || !isAdmin();
  if (meta.format === "abc" && isAdmin()) {
    el.editor.value = (await api<{ text: string }>(`/api/scores/${meta.id}/text`)).text;
  } else {
    el.editor.value = "";
    if (el.tabAbc.getAttribute("aria-selected") === "true") document.getElementById("tab-parts")?.click();
  }
  el.exportBtn.disabled = false;
  el.gameBtn.disabled = false;
  editScoreChanged();
  mode.set("view");
  await render({ newScore: true });
  void loadInfo();
}

export async function loadInfo(): Promise<void> {
  const id = state.id;
  if (!id || !state.meta) return;
  const info = await api<ScoreInfo>(`/api/scores/${id}/info`).catch((): ScoreInfo => ({}));
  if (id !== state.id) return;
  state.info = info;
  applyInfo();
}

export function renderAnnotations(): void {
  const list = state.info?.annotations?.filter(Boolean) ?? [];
  if (!list.length) {
    el.annotations.replaceChildren();
    el.annotationsBox.hidden = true;
    return;
  }
  el.annotationsLabel.textContent = state.expressive ? "Interpreting markings" : "Detected markings (straight mode)";
  el.annotations.classList.toggle("opacity-50", !state.expressive);
  el.annotations.replaceChildren(...list.map((m) => h("li", { class: "annotation-pill" }, m)));
  el.annotationsBox.hidden = false;
}

function applyInfo(): void {
  const info = state.info;
  if (!info || !state.meta) return;
  showChecks(seekTo);
  if (info.title && state.meta.origin === "omr" && !state.meta.renamed) {
    el.title.textContent = info.title;
    document.title = `${info.title} · Piano Sheet`;
  }
  const facts: string[] = [];
  if (info.composer) facts.push(info.composer);
  if (info.key) facts.push(keyAfterTranspose(info.key, state.transpose));
  if (info.time) facts.push(info.time);
  if (info.measures) facts.push(`${info.measures} bars`);
  if (state.meta.origin === "omr") facts.push("read from a scan");
  const markings = info.annotations?.filter(Boolean) ?? [];
  if (!state.expressive) {
    facts.push("straight tempo");
  } else if (markings.length) {
    const preview = markings.slice(0, 4).join(", ");
    facts.push(markings.length > 4 ? `${preview} +${markings.length - 4}` : preview);
  }
  el.facts.textContent = facts.join("  ·  ");
  el.facts.title = markings.length && state.expressive
    ? [...facts.slice(0, -1), `Markings: ${markings.join(", ")}`].join("  ·  ")
    : facts.join("  ·  ");
  renderAnnotations();
  if (info.range) markRange(info.range.lowMidi + state.transpose, info.range.highMidi + state.transpose);
  else markRange(null);
  buildKeySelect();
  showTempo();
}

// ---------- engraving ----------

let renderAbort: AbortController | null = null;
let lastRenderWidth = 0;
let pendingResizeRender = false;

/** Map a playhead position (ms) across straight/expressive timemaps via quarter-note qstamp. */
function mapTimemapMs(from: TimemapEntry[], to: TimemapEntry[], ms: number): number {
  if (ms <= 0 || !from.length || !to.length) return Math.max(0, ms);
  let i = -1;
  for (let idx = 0; idx < from.length; idx++) {
    if (from[idx]!.tstamp <= ms) i = idx;
    else break;
  }
  let q: number;
  let tailMs = 0;
  if (i < 0) {
    const first = from[0]!;
    if (first.qstamp == null) return ms;
    q = first.tstamp > 0 ? first.qstamp * (ms / first.tstamp) : first.qstamp;
  } else {
    const cur = from[i]!;
    if (cur.qstamp == null) return ms;
    let next: TimemapEntry | undefined;
    for (let j = i + 1; j < from.length; j++) {
      const cand = from[j]!;
      if (cand.tstamp > cur.tstamp && cand.qstamp != null) {
        next = cand;
        break;
      }
    }
    if (next?.qstamp != null) {
      const frac = (ms - cur.tstamp) / (next.tstamp - cur.tstamp);
      q = cur.qstamp + frac * (next.qstamp - cur.qstamp);
    } else {
      q = cur.qstamp;
      tailMs = Math.max(0, ms - cur.tstamp);
    }
  }
  let k = -1;
  for (let idx = 0; idx < to.length; idx++) {
    const cq = to[idx]!.qstamp;
    if (cq == null) return ms;
    if (cq <= q) k = idx;
    else break;
  }
  if (k < 0) {
    const first = to[0]!;
    if (first.qstamp == null) return ms;
    return first.qstamp > 0 ? first.tstamp * (q / first.qstamp) : first.tstamp;
  }
  if (tailMs > 0) return to[to.length - 1]!.tstamp + tailMs;
  const curTo = to[k]!;
  const curQ = curTo.qstamp!;
  for (let m = k + 1; m < to.length; m++) {
    const cand = to[m]!;
    if (cand.qstamp != null && cand.qstamp > curQ) {
      const frac = (q - curQ) / (cand.qstamp - curQ);
      return curTo.tstamp + frac * (cand.tstamp - curTo.tstamp);
    }
  }
  return curTo.tstamp;
}

export async function render({ newScore = false, reloadAudio = true, keepPosition = false } = {}): Promise<void> {
  if (!state.id) return;
  renderAbort?.abort();
  const ctrl = new AbortController();
  renderAbort = ctrl;
  const seq = ++state.renderSeq;
  const containerWidth = el.score.clientWidth;
  if (!containerWidth) return; // not on screen; it is drawn when it is shown again
  lastRenderWidth = containerWidth;
  pendingResizeRender = false;
  const name = layout.get();
  const asked = current().request(available(), state.zoom);
  const clefs = Object.entries(state.clefs).map(([n, c]) => `${n}:${c}`).join(",");
  const prevTimemap = state.timemap;
  try {
    const r = await api.render(
      state.id,
      {
        transpose: state.transpose,
        ...asked,
        layout: name,
        clefs,
        // While correcting, the plain timing is enough and much quicker
        expressive: state.expressive && !state.audioStale,
      },
      ctrl.signal,
    );
    if (seq !== state.renderSeq) return;
    const prevPending = keepPosition && !state.audioReady ? state.pending : null;
    const rawSec = prevPending ? prevPending.resumeAt : keepPosition ? el.audio.currentTime : 0;
    const wasPlaying = prevPending ? prevPending.wasPlaying : keepPosition && !el.audio.paused;
    const resumeAt = keepPosition ? mapTimemapMs(prevTimemap, r.timemap, rawSec * 1000) / 1000 : 0;
    const scoreTitle = state.info?.title || state.meta?.name || "Engraved score";
    el.score.dataset.layout = name;
    el.score.replaceChildren(
      ...r.pages.map((svg, i) => {
        const page = h("div", { class: "page" });
        page.innerHTML = svg; // Verovio's own SVG output for the user's own score (localhost tool)
        const svgEl = page.querySelector("svg");
        if (svgEl) {
          svgEl.setAttribute("role", "img");
          svgEl.setAttribute("aria-label", r.pages.length > 1 ? `${scoreTitle}, page ${i + 1} of ${r.pages.length}` : scoreTitle);
        }
        return page;
      }),
    );
    fitPages();
    indexScore(r);
    refreshLoop();
    showChecks(seekTo);
    if (newScore) buildParts();
    dimMutedStaves();
    drawn.emit();
    if (!statusIs("busy", "SoundFont")) setStatus("");
    if (state.source === "piano" && reloadAudio) {
      setAudio(keepPosition ? { keepPosition: true, resumeAt, wasPlaying } : {});
    } else {
      tick(true);
    }
    state.pageCount = r.pages.length;
    updateExportLinks();
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") return;
    if (seq === state.renderSeq) setStatus(e instanceof Error ? e.message : String(e), "error");
  }
}

// ---------- the size of the pages ----------

/** The width there is for music. */
function available(): number {
  const { paddingLeft, paddingRight } = getComputedStyle(el.score);
  const room = layout.get() === "tall" ? el.score.clientWidth : el.desk.clientWidth - 2 * parseFloat(getComputedStyle(el.paperSpace).paddingLeft);
  return room - (layout.get() === "tall" ? parseFloat(paddingLeft) + parseFloat(paddingRight) : 0);
}

function fitPages(): void {
  const l = current();
  const room = available();
  for (const page of el.score.querySelectorAll<HTMLElement>(".page")) {
    const drawn = page.querySelector("svg")?.viewBox.baseVal.width ?? 0;
    page.style.width = l.reflows ? "" : `${l.pageWidth(drawn, room, state.zoom)}px`;
  }
}

/** The pages have another size: what lies on them follows. */
function refit(): void {
  const before = el.score.scrollWidth || 1;
  const [x, y] = [el.desk.scrollLeft + el.desk.clientWidth / 2, el.desk.scrollTop + el.desk.clientHeight / 2];
  fitPages();
  const by = el.score.scrollWidth / before;
  el.desk.scrollTo(x * by - el.desk.clientWidth / 2, y * by - el.desk.clientHeight / 2);
  refreshLoop();
  showChecks(seekTo);
  showMeasure(state.currentMeasure);
  drawn.emit();
}

/** Bring the bar at the playhead into view. */
function showPlace(): void {
  const node = state.currentMeasure ? state.nodes.get(state.currentMeasure) : undefined;
  if (node && el.audio.currentTime > 0) node.scrollIntoView({ block: "center", inline: "center" });
  else el.desk.scrollTo(0, 0);
}

async function relayout(): Promise<void> {
  if (!state.id) return;
  await render({ reloadAudio: false, keepPosition: true });
  showPlace();
  drawn.emit(); // a chosen note is brought into view instead
}

export function setExpressive(on: boolean): void {
  state.expressive = on;
  el.expressive.checked = on;
  el.expressive.setAttribute("aria-checked", String(on));
  if (state.source === "piano") el.sourceLabel.textContent = pianoSourceText();
  renderAnnotations();
  applyInfo();
  updateExportLinks();
  if (!state.id) return;
  if (state.source === "piano") {
    setStatus(on ? "Re-rendering expressive piano…" : "Re-rendering straight tempo…", "busy");
  }
  void render({ reloadAudio: state.source === "piano", keepPosition: true });
}

function indexScore(r: Rendered): void {
  state.timemap = r.timemap;
  state.pitches = r.pitches;
  state.noteStaff = r.noteStaff;
  state.staves = r.staves;
  state.held = new Set(r.held ?? []);
  state.graces = new Set(r.graces ?? []);
  state.onTime = new Map();
  state.offTime = new Map();
  state.nodes = new Map();
  state.measureNo = new Map();
  const open = new Map<string, number>();
  const notes: typeof state.notes = [];
  for (const entry of r.timemap) {
    for (const id of entry.off ?? []) {
      if (!state.offTime.has(id)) state.offTime.set(id, entry.tstamp);
      const on = open.get(id);
      if (on != null) {
        open.delete(id);
        const pitch = r.pitches[id] ?? -1;
        if (pitch >= 0) notes.push({ on, off: entry.tstamp, pitch, staff: r.noteStaff[id] ?? 1 });
      }
    }
    for (const id of entry.on ?? []) {
      if (!state.onTime.has(id)) state.onTime.set(id, entry.tstamp);
      open.set(id, entry.tstamp);
    }
  }
  for (const [id, on] of open) {
    const pitch = r.pitches[id] ?? -1;
    if (pitch >= 0) notes.push({ on, off: on + 400, pitch, staff: r.noteStaff[id] ?? 1 });
  }
  for (const node of el.score.querySelectorAll<HTMLElement | SVGElement>("[data-id]")) {
    const id = node.dataset.id;
    if (id) state.nodes.set(id, node);
  }
  el.score.querySelectorAll<SVGGElement>("g.measure").forEach((m, i) => {
    if (m.dataset.id) state.measureNo.set(m.dataset.id, Number(m.dataset.n) || i + 1);
  });
  // A repeated section is played under ids of its own (…-rend2), but printed once
  for (const entry of r.timemap) {
    for (const id of [...(entry.on ?? []), entry.measureOn ?? ""]) {
      const printed = id.replace(/-rend\d+$/, "");
      if (printed === id) continue;
      const node = state.nodes.get(printed);
      const no = state.measureNo.get(printed);
      const staff = state.noteStaff[printed];
      if (node) state.nodes.set(id, node);
      if (no !== undefined) state.measureNo.set(id, no);
      if (staff !== undefined) state.noteStaff[id] ??= staff;
    }
  }
  state.notes = notes.sort((a, b) => a.on - b.on);
  assignColours();
  loadTints();
  state.active.clear();
  state.activeIdx = -1;
  state.currentMeasure = null;
  paintKeys([]);
}

// ---------- parts mixer ----------

function buildParts(): void {
  const staves = state.staves;
  el.tunerStaff.replaceChildren(
    new Option("Highest sounding note", "auto"),
    ...staves.map((s) => new Option(labelFor(s.n), String(s.n))),
  );
  const many = staves.length >= 1;
  el.partsTools.hidden = !many;
  el.partsEmpty.hidden = many;
  if (!many) return;
  const voices = staves.filter((s) => !isPianoLabel(s));
  const piano = staves.filter(isPianoLabel);
  el.partPresets.hidden = !(voices.length && piano.length);
  el.clefLayoutField.hidden = voices.length < 4;

  el.parts.replaceChildren(
    ...staves.map((s) => {
      const name = labelFor(s.n);
      const clef = h("select", { class: "select h-8 w-[5.5rem] px-1.5", title: "Clef" });
      clef.setAttribute("aria-label", `Clef for ${name}`);
      clef.append(...Object.entries(CLEF_NAMES).map(([v, t]) => new Option(t, v)));
      clef.value = s.clef ?? "treble";
      clef.addEventListener("change", () => {
        state.clefs[s.n] = clef.value;
        el.clefLayout.value = "";
        void render({ reloadAudio: false });
      });
      const toggle = (label: string, title: string, onClick: () => void) => {
        const b = h("button", { type: "button", class: "chip h-8 w-8 justify-center px-0 text-xs", title, textContent: label });
        b.setAttribute("aria-label", `${title} ${name}`);
        b.addEventListener("click", onClick);
        return b;
      };
      const mute = toggle("M", "Mute", () => {
        state.solo = null;
        if (state.muted.has(s.n)) state.muted.delete(s.n);
        else state.muted.add(s.n);
        mixChanged();
      });
      const solo = toggle("S", "Solo", () => {
        state.solo = state.solo === s.n ? null : s.n;
        if (state.solo != null) el.tunerStaff.value = String(s.n);
        mixChanged();
      });
      const volume = h("input", { type: "range", min: "0", max: "100", step: "5", class: "min-w-0 flex-1 accent-accent" });
      volume.value = String(levelOf(s.n));
      volume.setAttribute("aria-label", `Volume of ${name}`);
      volume.title = "Volume. Double-click for 100%";
      const shown = h("output", { class: "w-10 text-right text-xs text-ink-soft tabular-nums" });
      const setVolume = (percent: number) => {
        if (percent < 100) state.levels[s.n] = percent;
        else delete state.levels[s.n];
        syncPartButtons();
      };
      volume.addEventListener("input", () => {
        setVolume(Number(volume.value));
        if (playingStems()) mixChanged(); // heard while it moves
      });
      volume.addEventListener("change", () => mixChanged()); // a mix from the server waits for the slider to be let go
      volume.addEventListener("dblclick", () => {
        setVolume(100);
        mixChanged();
      });
      const dot = colourInput(s.n, name);
      const li = h(
        "li",
        { class: "grid grid-cols-1 gap-1.5 px-3 py-2 transition-opacity" },
        h(
          "div",
          { class: "flex min-w-0 items-center gap-2" },
          dot,
          nameButton(s.n, name),
          mute,
          solo,
        ),
        h("div", { class: "flex items-center gap-2" }, clef, volume, shown),
      );
      li.dataset.n = String(s.n);
      return li;
    }),
  );
  syncPartButtons();
}

/** The name of a staff; a click turns it into a field. */
function nameButton(n: number, name: string): HTMLElement {
  const plain = state.staves.find((s) => s.n === n)?.name ?? name.replace(/\s*\(.*\)$/, "");
  if (!isAdmin()) return h("span", { class: "staff-name", title: name }, plain);
  const b = h("button", { type: "button", class: "staff-name", title: `${name}. Click to rename` }, plain);
  b.setAttribute("aria-label", `Rename ${name}`);
  b.addEventListener("click", () => {
    const input = h("input", { type: "text", class: "input staff-field", value: plain, maxLength: 60, placeholder: "As it was" });
    input.setAttribute("aria-label", `New name for ${name}`);
    let done = false;
    const end = (save: boolean) => {
      if (done) return;
      done = true;
      const text = input.value.trim();
      input.replaceWith(b);
      if (save && text !== plain) void renameStaff(n, text);
      else b.focus();
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") end(true);
      else if (e.key === "Escape") end(false);
      else return;
      e.preventDefault();
      e.stopPropagation();
    });
    input.addEventListener("blur", () => end(true));
    b.replaceWith(input);
    input.focus();
    input.select();
  });
  return b;
}

/** An empty name gives the one back that was read. */
async function renameStaff(n: number, name: string): Promise<void> {
  const id = state.id;
  if (!id) return;
  try {
    await postJson(`/api/scores/${id}/staves`, { names: { [n]: name } }, "PATCH");
    if (id !== state.id) return;
    await render({ reloadAudio: false, keepPosition: true });
    buildParts();
    el.parts.querySelector<HTMLElement>(`[data-n="${n}"] .staff-name`)?.focus();
  } catch (e) {
    setStatus(`It couldn't be renamed: ${(e as Error).message}`, "error");
  }
}

function syncPartButtons(): void {
  for (const li of el.parts.children) {
    const n = Number((li as HTMLElement).dataset.n);
    const [mute, solo] = li.querySelectorAll("button.chip");
    mute?.setAttribute("aria-pressed", String(state.muted.has(n)));
    solo?.setAttribute("aria-pressed", String(state.solo === n));
    li.classList.toggle("opacity-45", !audibleStaff(n));
    const volume = li.querySelector<HTMLInputElement>("input[type=range]");
    const shown = li.querySelector("output");
    if (volume) volume.value = String(levelOf(n));
    if (shown) shown.value = `${levelOf(n)}%`;
  }
  el.resetVolumes.hidden = !Object.keys(state.levels).length;
  el.resetColours.hidden = !Object.keys(state.tints).length;
  const muted = state.staves.map((s) => s.n).filter((n) => !switchedOn(n));
  for (const b of el.partPresets.querySelectorAll<HTMLButtonElement>("button")) {
    const want = state.staves.filter((s) =>
      b.dataset.preset === "voices" ? isPianoLabel(s) : b.dataset.preset === "piano" ? !isPianoLabel(s) : false,
    ).map((s) => s.n);
    b.setAttribute("aria-pressed", String(want.length === muted.length && want.every((n) => muted.includes(n))));
  }
}

export function dimMutedStaves(): void {
  for (const measure of el.score.querySelectorAll("g.measure")) {
    [...measure.children]
      .filter((c) => c.classList.contains("staff"))
      .forEach((staff, i) => staff.classList.toggle("muted", !shownStaff(state.staves[i]?.n ?? i + 1)));
  }
}

const remix = debounce(() => {
  if (state.source === "piano") setAudio({ keepPosition: true, mixOnly: true });
  setExports();
}, 450);

function mixChanged(): void {
  // Only gains: set first, so the sound changes before the page is redrawn, not after the pause for a server mix
  if (playingStems()) setAudio({ mixOnly: true });
  syncPartButtons();
  dimMutedStaves();
  tick(true);
  remix();
}

export function initParts(): void {
  el.partPresets.addEventListener("click", (e) => {
    const preset = (e.target as HTMLElement).closest<HTMLElement>("[data-preset]")?.dataset.preset;
    if (!preset) return;
    state.solo = null;
    state.muted = new Set(
      state.staves
        .filter((s) => (preset === "voices" ? isPianoLabel(s) : preset === "piano" ? !isPianoLabel(s) : false))
        .map((s) => s.n),
    );
    mixChanged();
  });
  el.resetColours.addEventListener("click", resetTints);
  tinted.on(() => {
    el.resetColours.hidden = !Object.keys(state.tints).length;
    tick(true);
  });
  el.resetVolumes.addEventListener("click", () => {
    state.levels = {};
    mixChanged();
  });
  el.clefLayout.addEventListener("change", () => {
    const layout = el.clefLayout.value ? el.clefLayout.value.split(",") : null;
    state.clefs = {};
    if (layout) state.staves.filter((s) => !isPianoLabel(s)).slice(0, 4).forEach((s, i) => (state.clefs[s.n] = layout[i] ?? "treble"));
    for (const li of el.parts.children) {
      const n = Number((li as HTMLElement).dataset.n);
      const select = li.querySelector("select");
      if (select) select.value = state.clefs[n] ?? state.staves.find((s) => s.n === n)?.clef ?? "treble";
    }
    void render({ reloadAudio: false });
  });
  el.tunerStaff.addEventListener("change", showNowPlaying);
  el.score.addEventListener("click", onScoreClick);

  const resizeRender = debounce(() => {
    if (!state.id) return;
    if (el.audio.paused) void render({ reloadAudio: false });
    else pendingResizeRender = true;
  }, 220);
  new ResizeObserver(() => {
    if (!state.id || !el.desk.clientWidth) return;
    if (!current().reflows) {
      refit();
      return;
    }
    if (state.currentMeasure) showMeasure(state.currentMeasure);
    const w = el.score.clientWidth;
    if (w > 0 && Math.abs(w - lastRenderWidth) > 32) resizeRender();
  }).observe(el.desk);
  let first = true;
  layout.watch(() => {
    if (!first) void relayout();
    first = false;
  });
  el.audio.addEventListener("pause", () => {
    if (pendingResizeRender && state.id) void render({ reloadAudio: false });
  });
}

// ---------- transpose and key ----------

export function showTranspose(): void {
  el.tVal.value = (state.transpose > 0 ? "+" : "") + state.transpose;
  showKey();
}

/** The key as it sounds, on the transport. */
function showKey(): void {
  const key = state.info?.key;
  const by = state.transpose ? ` (${state.transpose > 0 ? "+" : ""}${state.transpose})` : "";
  el.keyText.textContent = `${key ? keyAfterTranspose(key, state.transpose) : "Key"}${by}`;
}

export function setTranspose(v: number): void {
  state.transpose = Math.max(-12, Math.min(12, v));
  showTranspose();
  pause();
  applyInfo();
  void render();
}

function buildKeySelect(): void {
  const k = parseKey(state.info?.key);
  el.keyField.hidden = !k;
  showKey();
  if (!k) return;
  const current = (k.pc + state.transpose + 120) % 12;
  el.keyTarget.replaceChildren(
    ...keyChoices(k).map((c) => {
      const o = new Option(c.label, String(c.shift));
      o.selected = c.pc === current;
      return o;
    }),
  );
}

export function setZoom(z: number): void {
  state.zoom = Math.max(24, Math.min(80, z));
  el.zoom.value = String(state.zoom);
  el.zoomVal.value = `${Math.round((state.zoom / 40) * 100)}%`;
  if (current().reflows) rerender();
  else if (state.id) refit();
}
const rerender = debounce(() => void render({ reloadAudio: false }), 200);

// ---------- hearing notes from the sheet ----------

function onScoreClick(e: MouseEvent): void {
  const node = (e.target as Element).closest<SVGGElement>("g.note, g.chord");
  if (!node) return;
  const chord = node.classList.contains("chord") ? node : node.closest<SVGGElement>("g.chord");
  const noteIds = chord
    ? [...chord.querySelectorAll<SVGGElement>("g.note")].map((n) => n.dataset.id ?? "")
    : [node.dataset.id ?? ""];
  const firstId = noteIds.find((n) => state.onTime.has(n));
  const t = firstId ? state.onTime.get(firstId) : undefined;
  let ids = noteIds;
  if (e.shiftKey && t != null) {
    ids = [...state.onTime].filter(([nid, on]) => Math.abs(on - t) < 25 && audibleStaff(state.noteStaff[nid] ?? 1)).map(([nid]) => nid);
  }
  const entries = ids.map((nid) => ({ pitch: state.pitches[nid] ?? -1, staff: state.noteStaff[nid] ?? 1 })).filter((x) => x.pitch >= 0);
  const len = t != null ? ((state.offTime.get(ids[0] ?? "") ?? t + 600) - t) / 1000 : 0.8;
  hear(entries, Math.max(0.35, Math.min(1.2, len)));
  for (const nid of ids) {
    const n = state.nodes.get(nid);
    if (!n) continue;
    n.classList.add("heard");
    setTimeout(() => n.classList.remove("heard"), 600);
  }
  if (t != null) seekTo(t);
}

let flash: ReturnType<typeof setTimeout> | undefined;

/** Sound notes (from the sheet or the keys), light their keys while paused, and set the tuner target. */
export function hear(entries: { pitch: number; staff?: number }[], seconds = 0.9): void {
  if (!entries.length) return;
  // Until the app has answered it isn't known, so it is tried
  if (status.get()?.soundfont === false) {
    setStatus("The grand piano SoundFont is still downloading.", "busy");
    return;
  }
  // Several parts together sound as they are mixed; a single part is heard in full
  const mixed = new Set(entries.map((x) => x.staff)).size > 1;
  void playNotes(entries.map((x) => x.pitch), seconds, mixed ? entries.map((x) => (x.staff ? levelOf(x.staff) : 100)) : []).then((ok) => {
    if (!ok) setStatus("This note couldn't be loaded from the app. Is it running?", "error");
  });
  if (el.audio.paused) {
    paintKeys(entries.map((x) => ({ pitch: x.pitch, colour: x.staff ? colourVar(x.staff) : undefined })));
    clearTimeout(flash);
    flash = setTimeout(() => el.audio.paused && paintKeys(activeKeyList()), seconds * 1000);
    el.now.replaceChildren(...entries.map((x) => h("span", {}, (x.staff ? labelFor(x.staff, true) : "") + noteName(x.pitch))));
  }
  setTarget(entries.reduce((a, b) => (a.pitch > b.pitch ? a : b)).pitch);
}

// ---------- exports ----------

export function updateExportLinks(): void {
  if (!state.id || !state.meta || !isAdmin()) return;
  const base = `/api/scores/${state.id}`;
  const t = state.transpose ? ` (${state.transpose > 0 ? "+" : ""}${state.transpose})` : "";
  const { mute, levels } = mixParams();
  const mix = (mute.length ? ", without muted parts" : "") + (Object.keys(levels).length ? ", at your volumes" : "");
  const mode = state.expressive ? "" : ", straight tempo";
  const item = (href: string, label: string, hint: string) =>
    h("a", { class: "menu-item flex-col items-start gap-0", href, download: "" }, h("span", { class: "font-semibold" }, label), h("span", { class: "text-xs text-ink-soft" }, hint));
  const svg = h(
    "button",
    { type: "button", class: "menu-item flex-col items-start gap-0" },
    h("span", { class: "font-semibold" }, "Sheet as SVG"),
    h("span", { class: "text-xs text-ink-soft" }, state.pageCount > 1 ? `${state.pageCount} pages` : "Vector image of the engraving"),
  );
  svg.addEventListener("click", downloadSvgs);
  const items: Node[] = [
    item(api.audioUrl(state.id, mixParams({ download: true })), "Grand piano audio", `WAV${t}${mix}${mode}`),
    item(api.midiUrl(state.id, mixParams()), "MIDI", `For a DAW or vocal tuning${t}${mix}${mode}`),
    item(`${base}/score.musicxml${state.transpose ? `?transpose=${state.transpose}` : ""}`, "MusicXML", `Opens in MuseScore${t}`),
    svg,
  ];
  if (state.meta.scan) {
    const a = h("a", { class: "menu-item", href: `${base}/scan`, target: "_blank", rel: "noopener" }, "Original scan");
    items.push(h("hr"), a);
  }
  el.exportList.replaceChildren(...items);
}

export const setExports = updateExportLinks;

function downloadSvgs(): void {
  const name = state.meta?.name ?? "score";
  const serializer = new XMLSerializer();
  el.score.querySelectorAll(".page svg").forEach((svg, i, all) => {
    const clone = svg.cloneNode(true) as SVGElement;
    if (!clone.getAttribute("xmlns")) clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    clone.querySelectorAll(".playing, .heard, .muted").forEach((n) => n.classList.remove("playing", "heard", "muted"));
    const a = h("a", {
      href: URL.createObjectURL(new Blob([serializer.serializeToString(clone)], { type: "image/svg+xml;charset=utf-8" })),
      download: `${name}${all.length > 1 ? `_page_${i + 1}` : ""}.svg`,
    });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
}

export { debounce };
