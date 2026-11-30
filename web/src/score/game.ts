// The game: the score waits for each note of the chosen staves until it is played on a piano the microphone hears, or on
// the on-screen keys, and moves on. The sheet, the keys and the falling notes follow.

import { register } from "../core/commands";
import { el, h, setStatus } from "../core/dom";
import { icon } from "../core/icons";
import { mode, scoreOnly } from "../core/layout";
import { noteName } from "../core/music";
import { route } from "../core/router";
import { colourVar, labelFor, state } from "../core/state";
import { store } from "../core/store";
import { colourInput } from "./colours";
import { Game, accuracy, stars, stepsOf, times } from "./game-engine";
import { markKey } from "./keyboard";
import { listen, reason, type Listener } from "./listen";
import { pause, tick } from "./player";
import { stopMic } from "./tuner";

interface Hooks {
  /** The piano roll and the falling notes have to be seen. */
  showRoll: () => void;
  /** Show on the sheet which staves are played. */
  dim: () => void;
}

interface Best {
  points: number;
  stars: number;
}

const MOVE_MS = 320;
/** Where the playhead waits, so that a note lies on its key before it is played. */
const JUST_BEFORE = 2;

let hooks: Hooks;
let game: Game | null = null;
let phase: "off" | "setup" | "play" | "done" = "off";
let staves = new Set<number>();
let mic: Listener | null = null;
let level = 0;
let hints = store.get("game-hints") !== "0";
let frame = 0;
let marked: number[] = [];
let shown: Element[] = [];
let problem = "";
let byMic = false;
let before: Best | null = null;

export const isPlaying = (): boolean => phase === "play";

// ---------- starting and ending ----------

function setup(): void {
  if (!state.id || !state.timemap.length) return;
  scoreOnly.set(false); // the keys have to be seen
  pause();
  stopMic(); // the tuner's
  halt();
  if (phase === "off") {
    const names = state.staves.map((s) => s.n);
    const kept = (store.get(`game-staves:${state.id}`) ?? "").split(",").map(Number).filter((n) => names.includes(n));
    staves = new Set(kept.length ? kept : names.slice(0, 1));
  }
  phase = "setup";
  mode.set("game");
  hooks.showRoll();
  draw();
}

/** Takes the game off the score. */
function leave(): void {
  if (phase === "off") return;
  halt();
  phase = "off";
  draw();
}

/** Stops playing, whatever comes next. */
function halt(): void {
  mic?.stop();
  mic = null;
  cancelAnimationFrame(frame);
  clearMarks();
  game = null;
  for (const node of el.score.querySelectorAll(".game-done")) node.classList.remove("game-done");
  const at = state.at;
  state.at = null;
  state.game = null;
  if (at !== null) {
    if (el.audio.duration) el.audio.currentTime = Math.min(at / 1000, el.audio.duration);
    hooks.dim();
    tick(true);
  }
}

const steps = () =>
  stepsOf(state.timemap, (id) => (state.pitches[id] !== undefined && state.pitches[id] >= 0 ? state.pitches[id] : undefined), (id) => state.noteStaff[id] ?? 1, staves, state.held);

async function begin(withMic: boolean): Promise<void> {
  const list = steps();
  problem = "";
  if (!list.length) {
    problem = "There is nothing to play in the chosen staves.";
    draw();
    return;
  }
  if (withMic) {
    setStatus("Waiting for the microphone…", "busy");
    try {
      const opened = await listen(() => game?.waiting ?? [], heard, () => setStatus("The microphone was switched off.", "error"));
      if (phase !== "setup" && phase !== "done") {
        opened.stop();
        return;
      }
      mic = opened;
      setStatus("");
    } catch (e) {
      setStatus("");
      problem = reason(e);
      phase = "setup";
      draw();
      return;
    }
  }
  byMic = withMic;
  store.set(`game-staves:${state.id}`, [...staves].join());
  start(list);
}

function start(list: ReturnType<typeof steps>): void {
  before = best();
  game = new Game(list);
  phase = "play";
  for (const node of el.score.querySelectorAll(".game-done")) node.classList.remove("game-done");
  state.game = new Set(staves);
  state.at = 0;
  hooks.dim();
  draw();
  moveTo(list[0]!.time, true);
}

/** From the first note, the same way. */
function startOver(): void {
  if (phase === "play" && game) start(steps());
  else void begin(byMic);
}

// ---------- playing ----------

/** Go on from a time. Returns whether a game is being played. */
export function gameGoTo(time: number): boolean {
  if (phase !== "play" || !game) return false;
  goTo(game.indexAt(time));
  return true;
}

/** An on-screen key. Returns whether the game took it. */
export function gameKey(pitch: number): boolean {
  if (phase !== "play" || !game) return false;
  mic?.deafen(900); // what the page sounds isn't the player's
  played(pitch, false);
  return true;
}

function heard(d: { right: number[]; wrong: number | null; level: number }): void {
  level = Math.max(d.level, level * 0.85);
  const bar = el.game.querySelector<HTMLElement>(".game-level i");
  if (bar) bar.style.width = `${Math.round(level * 100)}%`;
  if (phase !== "play") return;
  for (const p of d.right) played(p, true);
  if (d.wrong !== null) played(d.wrong, true);
}

function played(pitch: number, byEar: boolean): void {
  const step = game?.step;
  if (!game || !step) return;
  const outcome = game.play(pitch, performance.now(), byEar);
  if (outcome === "ignored") return;
  flash(pitch, outcome === "wrong" ? "miss" : "hit");
  if (outcome === "wrong") {
    shake();
    drawScore();
  } else if (outcome === "part") mark();
  else passed(step.ids, outcome === "finished");
}

function passed(ids: string[], end: boolean): void {
  for (const id of ids) state.nodes.get(id)?.classList.add("game-done");
  if (end) finish();
  else if (game?.step) {
    moveTo(game.step.time);
    drawScore();
  }
}

function skip(): void {
  const step = game?.step;
  if (!game || !step || phase !== "play") return;
  const outcome = game.skip(performance.now());
  if (outcome === "finished") finish();
  else if (game.step) moveTo(game.step.time);
  drawScore();
}

function goTo(index: number): void {
  if (!game || phase !== "play" || !game.steps.length) return;
  game.goTo(index, performance.now());
  moveTo(game.step!.time);
  drawScore();
}

/** Lets the notes fall until the next ones lie on their keys. */
function moveTo(time: number, atOnce = false): void {
  cancelAnimationFrame(frame);
  clearMarks();
  const to = Math.max(0, hints ? time + JUST_BEFORE : time - JUST_BEFORE);
  const from = state.at ?? 0;
  const slow = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const length = atOnce || slow || Math.abs(to - from) > 8000 ? 0 : Math.min(MOVE_MS, Math.max(90, Math.abs(to - from)));
  const start = performance.now();
  const step = (now: number) => {
    const part = length ? Math.min(1, (now - start) / length) : 1;
    state.at = from + (to - from) * (1 - (1 - part) ** 2);
    tick(part === 1);
    if (part < 1) frame = requestAnimationFrame(step);
    else mark();
  };
  step(start);
}

function finish(): void {
  if (!game) return;
  cancelAnimationFrame(frame);
  clearMarks();
  mic?.stop();
  mic = null;
  const now: Best = { points: game.score.points, stars: stars(game.score) };
  if (!before || now.points > before.points) store.set(bestKey(), JSON.stringify(now));
  phase = "done";
  draw();
}

// ---------- what is shown on the score ----------

function clearMarks(): void {
  for (const p of marked) markKey(p, "next", false);
  marked = [];
  for (const node of shown) node.classList.remove("game-next");
  shown = [];
}

/** The notes that are waited for. */
function mark(): void {
  clearMarks();
  const step = game?.step;
  if (!game || !step) return;
  for (const id of step.ids) {
    const node = state.nodes.get(id);
    if (!node) continue;
    node.classList.remove("game-done");
    (node as SVGElement).style.setProperty("--part", colourVar(state.noteStaff[id] ?? 1));
    node.classList.add("game-next");
    shown.push(node);
    const pitch = state.pitches[id];
    if (hints && pitch !== undefined && !game.isGot(pitch)) {
      markKey(pitch, "next", true, colourVar(state.noteStaff[id] ?? 1));
      marked.push(pitch);
    }
  }
}

function flash(pitch: number, kind: "hit" | "miss"): void {
  markKey(pitch, kind, true);
  setTimeout(() => markKey(pitch, kind, false), kind === "hit" ? 260 : 420);
}

function shake(): void {
  el.game.classList.remove("shake");
  void el.game.offsetWidth; // starts it again
  el.game.classList.add("shake");
}

/** The sheet was drawn again: its notes may have other ids and times. */
export function gameRedrawn(): void {
  if (phase !== "play" || !game) return;
  const list = steps();
  if (list.length !== game.steps.length) {
    setup();
    return;
  }
  game.steps = list;
  hooks.dim();
  if (game.step) moveTo(game.step.time, true);
}

// ---------- the panel ----------

const bestKey = (): string => `game-best:${state.id}:${[...staves].sort((a, b) => a - b).join()}`;

function best(): Best | null {
  try {
    const b = JSON.parse(store.get(bestKey()) ?? "null") as Best | null;
    return b && Number.isFinite(b.points) ? b : null;
  } catch {
    return null;
  }
}

function button(text: string, act: () => void, cls = "btn", name?: string): HTMLButtonElement {
  const b = h("button", { type: "button", class: cls }, ...(name ? [icon(name)] : []), text);
  // Keeps the focus, so that keys go on being shortcuts
  b.addEventListener("pointerdown", (e) => e.preventDefault());
  b.addEventListener("click", act);
  return b;
}

function starRow(count: number): HTMLElement {
  const row = h("span", { class: "game-stars" }, ...[1, 2, 3].map((n) => h("span", { class: n <= count ? "on" : "" }, "★")));
  row.setAttribute("role", "img");
  row.setAttribute("aria-label", `${count} of 3 stars`);
  return row;
}

function staffChoice(): HTMLElement {
  const list = h("div", { class: "game-staves" });
  list.setAttribute("role", "group");
  list.setAttribute("aria-label", "Staves to play");
  list.append(
    ...state.staves.map((s) => {
      const name = labelFor(s.n).replace(/\s*\(.*\)$/, "");
      const same = state.staves.filter((x) => labelFor(x.n) === labelFor(s.n));
      const text = same.length > 1 ? `${name} ${same.findIndex((x) => x.n === s.n) + 1}` : name;
      const b = h("button", { type: "button", class: "chip" }, ...(staves.has(s.n) ? [icon("check")] : []), text);
      b.setAttribute("aria-pressed", String(staves.has(s.n)));
      b.addEventListener("click", () => {
        if (staves.has(s.n)) staves.delete(s.n);
        else staves.add(s.n);
        if (!staves.size) staves.add(s.n); // one at least
        draw();
      });
      return h("span", { class: "game-staff" }, colourInput(s.n, text), b);
    }),
  );
  return list;
}

function setHints(to: boolean): void {
  hints = to;
  store.set("game-hints", hints ? "1" : "0");
  if (phase === "play" && game?.step) moveTo(game.step.time, true);
}

/** Shows the keys to play, or leaves finding them to the player. */
function hintButton(): HTMLButtonElement {
  const b = button("Show keys", () => {
    setHints(!hints);
    b.setAttribute("aria-pressed", String(hints));
  }, "btn", "bulb");
  b.setAttribute("aria-pressed", String(hints));
  b.title = "Light up the keys to play next";
  return b;
}

const leaveButton = (text: string, cls = "btn"): HTMLButtonElement => button(text, () => mode.set("view"), cls, "close");

/** A way to play: what it is, and what it does. */
function way(name: string, title: string, text: string, act: () => void): HTMLButtonElement {
  const b = h("button", { type: "button", class: "game-way" }, icon(name), h("b", {}, title), h("small", {}, text));
  b.addEventListener("click", act);
  return b;
}

function drawSetup(): Node[] {
  const b = best();
  return [
    h("div", { class: "game-head" },
      h("strong", {}, "Play along"),
      ...(b ? [h("span", { class: "game-best" }, `Best ${b.points.toLocaleString()}`, starRow(b.stars))] : []),
      h("span", { class: "game-space" }), leaveButton("Close")),
    ...(state.staves.length > 1 ? [h("p", { class: "game-label" }, "Your part"), staffChoice()] : []),
    h("p", { class: "game-label" }, "Start with"),
    h("div", { class: "game-ways" },
      way("mic", "My piano", "The microphone listens, and the score waits for you", () => void begin(true)),
      way("keys", "The keys on screen", "Click or tap them under the sheet", () => void begin(false))),
    problem
      ? h("p", { class: "game-text game-problem" }, problem)
      : h("p", { class: "game-text" }, "What the microphone hears stays in this page."),
  ];
}

const stat = (name: string, label: string): HTMLElement =>
  h("span", { class: "game-stat" }, h("b", { class: `game-${name}` }, ""), h("small", {}, label));

function drawPlay(): Node[] {
  const bar = h("div", { class: "game-bar" }, h("i"));
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-label", "How far you are");
  const meter = h("span", { class: "game-level", title: "What the microphone hears" }, icon("mic"), h("span", {}, h("i")));
  return [
    h("div", { class: "game-row" },
      h("span", { class: "game-notes" }),
      stat("points", "points"), stat("times", "streak"), stat("right", "right"),
      ...(mic ? [meter] : []),
    ),
    bar,
    h("div", { class: "game-row game-controls" },
      button("Back", () => game && goTo(game.at - 1), "btn", "prev"),
      button("Skip", skip, "btn", "skip"),
      hintButton(),
      button("Start over", startOver, "btn", "again"),
      h("span", { class: "game-space" }),
      button("Change part", setup, "btn", "gear"),
      leaveButton("Stop", "btn btn-primary"),
    ),
  ];
}

function drawDone(): Node[] {
  const s = game!.score;
  const record = !before || s.points > before.points;
  return [
    h("div", { class: "game-row game-result" },
      starRow(stars(s)),
      h("strong", { class: "game-total" }, `${s.points.toLocaleString()} points`),
      ...(record ? [h("span", { class: "game-record" }, before ? "Your best so far" : "Your first score")] : [h("span", { class: "game-best" }, `Best ${before!.points.toLocaleString()}`)]),
    ),
    h("p", { class: "game-text" }, `${Math.round(accuracy(s) * 100)}% right, ${s.wrong} wrong, ${s.skipped} skipped. Longest streak ${s.best}, ${s.quick} quick.`),
    h("div", { class: "game-row" },
      button("Play again", startOver, "btn btn-primary", "again"),
      button("Change part", setup, "btn", "gear"),
      leaveButton("Close"),
    ),
  ];
}

/** The numbers, which change with every note. */
function drawScore(): void {
  if (phase !== "play" || !game) return;
  const s = game.score;
  const set = (name: string, text: string) => {
    const node = el.game.querySelector(`.game-${name}`);
    if (node) node.textContent = text;
  };
  set("points", s.points.toLocaleString());
  set("times", times(s.streak) > 1 ? `${s.streak} ×${times(s.streak)}` : String(s.streak));
  set("right", `${Math.round(accuracy(s) * 100)}%`);
  set("notes", game.waiting.length ? `Now play ${game.waiting.map((p) => noteName(p)).join(" ")}` : "");
  const bar = el.game.querySelector<HTMLElement>(".game-bar");
  const part = Math.round((game.at / game.steps.length) * 100);
  bar?.setAttribute("aria-valuenow", String(part));
  const fill = bar?.querySelector("i");
  if (fill) fill.style.width = `${part}%`;
}

function draw(): void {
  el.game.hidden = phase === "off";
  el.game.dataset.phase = phase;
  el.game.replaceChildren(...(phase === "setup" ? drawSetup() : phase === "play" ? drawPlay() : phase === "done" ? drawDone() : []));
  drawScore();
}

export function initGame(h_: Hooks): void {
  hooks = h_;
  el.gameBtn.addEventListener("click", () => (phase === "off" ? setup() : undefined));
  el.viewBtn.addEventListener("click", () => phase !== "off" && mode.set("view"));
  mode.watch((m) => m !== "game" && leave());
  el.audio.addEventListener("play", () => phase !== "off" && mode.set("view"));
  // A click on the sheet goes on from there
  el.score.addEventListener("click", (e) => {
    if (phase !== "play" || !game) return;
    e.stopImmediatePropagation();
    const id = (e.target as Element).closest<SVGGElement>("g.note")?.dataset.id;
    const time = id ? state.onTime.get(id) : undefined;
    if (time !== undefined) goTo(game.indexAt(time));
  }, true);
  const when = () => phase === "play" && route.get().screen === "score";
  register(
    { id: "game", title: "Play along", group: "Score", keys: ["g"], when: () => route.get().screen === "score" && state.id !== null && phase === "off", run: setup },
    { id: "game-skip", title: "Skip a note", group: "Play along", keys: ["ArrowRight"], when, run: skip },
    { id: "game-back", title: "Back a note", group: "Play along", keys: ["ArrowLeft"], when, run: () => game && goTo(game.at - 1) },
    { id: "game-leave", title: "Leave", group: "Play along", keys: ["Escape"], when: () => phase !== "off", run: () => mode.set("view") },
  );
}
