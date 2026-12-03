// Puts the app together: the modules below don't know each other, what one does to another is wired here.

import "./styles/index.css";

import { isAdmin } from "./core/access";
import { initShortcuts, register } from "./core/commands";
import { el, setStatus, statusIs } from "./core/dom";
import { inspectorOpen, mode, scoreOnly, setInspector } from "./core/layout";
import { initMenus } from "./core/menus";
import { go, initRouter, route } from "./core/router";
import { playhead } from "./core/playhead";
import { shownStaff, state } from "./core/state";
import { audioCtx, initAudio } from "./score/audition";
import { barsRedrawn, initBars } from "./score/bars";
import { showChecks } from "./score/check";
import { editBar, editPitch, editRedrawn, initEdit } from "./score/edit";
import { gameGoTo, gameKey, gameRedrawn, initGame, isPlaying } from "./score/game";
import { buildKeyboard, drawFalling, invalidatePalette } from "./score/keyboard";
import { initKeySize } from "./score/keysize";
import { setLayout } from "./score/layouts";
import { initPlayer, pause, seekBy, seekTo, setAudio, showMeasure, togglePlay } from "./score/player";
import { initPrinted } from "./score/printed";
import { debounce, dimMutedStaves, drawn, hear, initParts, loadInfo, loadScore, render, setExpressive, setTranspose, setZoom } from "./score/score";
import { stopMic, toggleMic } from "./score/tuner";
import { postJson } from "./services/api";
import { checkWorker, describeWorker, loadHealth, status } from "./services/health";
import { refreshLibrary, renamed } from "./services/library";
import { initOpen, openById } from "./services/open";
import { initScans } from "./services/scans";
import { loadSession } from "./services/session";
import type { ScoreMeta } from "./services/types";
import { showHelp } from "./views/help";
import { initHome } from "./views/home";
import { initProjects, searchProjects } from "./views/projects";
import { initRail } from "./views/rail";
import { initScoreShell, showRoll, showTab, toggleFullScreen, toggleOnly } from "./views/score-shell";
import { initTheme, themeChanged } from "./views/theme";

const onScore = (): boolean => route.get().screen === "score" && state.id !== null;

function showName(meta: ScoreMeta): void {
  if (state.id !== meta.id) return;
  state.meta = meta;
  el.title.textContent = meta.name;
  if (onScore()) document.title = `${meta.name} · Piano Sheet`;
}

// ---------- screens ----------

async function showRoute(): Promise<void> {
  const r = route.get();
  if (r.screen !== "score") {
    pause();
    mode.set("view");
    stopMic();
    document.title = r.screen === "projects" ? "Projects · Piano Sheet" : "Piano Sheet";
    return;
  }
  if (r.id === state.id) {
    document.title = `${el.title.textContent} · Piano Sheet`;
    return;
  }
  if (!(await openById(r.id))) go({ screen: "home" }, { replace: true });
}

// ---------- piano sound and the ROG ----------

function initEngine(): void {
  let online = false;
  let ready: boolean | null = null;
  status.watch((s) => {
    const d = describeWorker(s?.worker ?? null, s?.checking);
    el.aiDot.dataset.tone = d.tone;
    el.aiBadge.textContent = d.text;
    el.aiBadge.title = d.title;
    el.aiDetail.textContent = d.detail;
    el.aiRefresh.disabled = s?.checking ?? false;
    if (!s) return;
    state.aiWorker = s.worker;
    el.expressive.disabled = !s.expressive;
    if (!s.expressive && state.expressive) setExpressive(false);
    // The ROG came: it phrases the open score
    const now = Boolean(s.worker?.online);
    if (now && !online && ready !== null && state.id && state.expressive) void render({ reloadAudio: state.source === "piano", keepPosition: true });
    online = now;
    state.soundfont = s.soundfont;
    if (!s.soundfont) setStatus("The grand piano SoundFont is still downloading. Playback starts once it lands.", "busy");
    else if (ready === false && statusIs("busy", "SoundFont")) {
      setStatus("Grand piano ready.", "ok");
      if (state.id) setAudio();
    }
    ready = s.soundfont;
  });
  el.aiRefresh.addEventListener("click", () => void checkWorker());
}

// ---------- the controls of the score ----------

function initControls(): void {
  el.tDown.addEventListener("click", () => setTranspose(state.transpose - 1));
  el.tUp.addEventListener("click", () => setTranspose(state.transpose + 1));
  el.keyTarget.addEventListener("change", () => setTranspose(Number(el.keyTarget.value)));
  el.zoom.addEventListener("input", () => setZoom(Number(el.zoom.value)));
  el.zoomIn.addEventListener("click", () => setZoom(state.zoom + 6));
  el.zoomOut.addEventListener("click", () => setZoom(state.zoom - 6));
  el.mic.addEventListener("click", () => void toggleMic());
  el.band.addEventListener("change", () => showMeasure(state.currentMeasure));
  el.expressive.checked = state.expressive;
  el.expressive.setAttribute("aria-checked", String(state.expressive));
  el.expressive.addEventListener("change", () => setExpressive(el.expressive.checked));
  el.play.addEventListener("click", () => audioCtx(), { capture: true });
  addEventListener("pagehide", stopMic);
}

function initAbcEditor(): void {
  const save = debounce(async () => {
    if (!state.id || state.meta?.format !== "abc") return;
    try {
      const name = (/^T:(.*)$/m.exec(el.editor.value)?.[1] ?? state.meta.name).trim();
      showName(await postJson<ScoreMeta>(`/api/scores/${state.id}/text`, { text: el.editor.value, format: "abc", name }, "PUT"));
      pause();
      await render({ newScore: true });
      void loadInfo();
      void refreshLibrary();
    } catch (e) {
      setStatus((e as Error).message, "error");
    }
  }, 700);
  el.editor.addEventListener("input", save);
}

function initCommands(): void {
  const playback = { group: "Playback", when: () => onScore() && !isPlaying() };
  register(
    { id: "play", title: "Play or pause", keys: ["Space"], ...playback, run: () => { audioCtx(); togglePlay(); } },
    { id: "forward", title: "Forward 5 seconds", keys: ["ArrowRight"], ...playback, run: () => seekBy(5) },
    { id: "back", title: "Back 5 seconds", keys: ["ArrowLeft"], ...playback, run: () => seekBy(-5) },
    { id: "zoom-in", title: "Larger notes", keys: ["+", "="], group: "Score", when: onScore, run: () => setZoom(state.zoom + 6) },
    { id: "zoom-out", title: "Smaller notes", keys: ["-"], group: "Score", when: onScore, run: () => setZoom(state.zoom - 6) },
    { id: "inspector", title: "Parts, practice and audio", keys: ["\\"], group: "Score", when: onScore, run: () => setInspector(!inspectorOpen.get()) },
    { id: "keys", title: "Piano roll and keys", keys: ["k"], group: "Score", when: onScore, run: () => el.keysBtn.click() },
    { id: "only", title: "Score only", keys: ["o"], group: "Score", when: onScore, run: toggleOnly },
    { id: "everything", title: "Show everything again", keys: ["Escape"], group: "Score", when: () => scoreOnly.get(), run: () => scoreOnly.set(false) },
    { id: "layout-page", title: "A4 pages", keys: ["shift+a"], hint: "Shift A", group: "Score", when: onScore, run: () => setLayout("page") },
    { id: "layout-wide", title: "One line, without end", keys: ["shift+w"], hint: "Shift W", group: "Score", when: onScore, run: () => setLayout("wide") },
    { id: "layout-tall", title: "One page, without end", keys: ["shift+h"], hint: "Shift H", group: "Score", when: onScore, run: () => setLayout("tall") },
    { id: "full", title: "Full screen", keys: ["f"], group: "Score", when: onScore, run: toggleFullScreen },
    { id: "search", title: "Search", keys: ["/"], group: "Everywhere", run: searchProjects },
    { id: "help", title: "Shortcuts", keys: ["?"], group: "Everywhere", run: showHelp },
    ...(isAdmin() ? [
      ["Length, whole to thirty-second", "1–6"], ["Dot", "."], ["Triplet, duplet", "X, Shift X"], ["Place notes", "A"], ["Upper or lower voice", "V"],
      ["Sharp, flat, natural", "# B N"], ["Up, down; by an octave with Shift", "↑ ↓"], ["Rest or note; rests while placing", "R"], ["Whole bar rest", "Shift R"], ["Chord note above, below", "C, Shift C"],
      ["Slur", "U"], ["Fermata, breath mark", "H ,"], ["Staccato, tenuto, accent, marcato", "' _ > ^"], ["Grace note; its stroke", "Q, /"], ["Tie, tie the whole chord", "T, Shift T"], ["Beam", "J"], ["Turn the stem", "S"], ["Add, delete", "Enter, Delete"],
      ["Undo, redo", "Cmd/Ctrl Z, Shift"], ["The printed bar", "P"], ["Next and previous note", "→ ←"],
    ] : []).map(([title, hint]) => ({ id: `edit:${title}`, title: title!, hint: hint!, group: "While editing" })),
  );
}

/** What only the admin does. */
function initCorrecting(): void {
  initAbcEditor();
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
}

// ---------- start ----------

await loadSession(); // what follows depends on who it is
initAudio();
initMenus();
initTheme();
initCommands();
buildKeyboard((p) => {
  hear([{ pitch: p }], 0.8);
  if (!gameKey(p)) editPitch(p);
});
initScoreShell();
initKeySize();
initPlayer();
initParts();
initControls();
if (isAdmin()) initCorrecting();
initBars({
  go: ({ id, time }) => {
    if (editBar(id) || time === null || gameGoTo(time)) return;
    if (state.audioReady) seekTo(time);
    else state.pending = { resumeAt: time / 1000 + 0.001, wasPlaying: state.pending?.wasPlaying ?? false }; // once the piano is there
  },
});
initGame({ showRoll, dim: dimMutedStaves });
drawn.on(barsRedrawn);
drawn.on(editRedrawn);
drawn.on(gameRedrawn);
themeChanged.on(() => {
  invalidatePalette();
  drawFalling(playhead(), shownStaff);
  showMeasure(state.currentMeasure);
});
renamed.watch((meta) => meta && showName(meta));
initOpen((meta) => loadScore(meta));
initRouter();
initRail();
initProjects();
initHome(() => {
  showTab("abc");
  el.editor.focus();
});
initEngine();
initShortcuts();
await Promise.all([loadHealth(), refreshLibrary()]);
let first = true;
route.watch(() => {
  if (first) return;
  void showRoute();
});
first = false;
await showRoute();
if (isAdmin()) initScans((meta) => loadScore(meta)); // after the open score is known, so a finished scan doesn't replace it
