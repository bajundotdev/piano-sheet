// Play along: the score waits for each note of the chosen staves until it is played, and then until it has sounded
// for as long as it is written: on the on-screen keys, on a piano the microphone hears, or sung. The sheet, the keys
// and the falling notes follow, and a held note fills as it sounds.

import { register } from "../core/commands";
import { el, h, setStatus } from "../core/dom";
import { icon } from "../core/icons";
import { mode, scoreOnly } from "../core/layout";
import { noteName } from "../core/music";
import { route } from "../core/router";
import { colourVar, labelFor, state } from "../core/state";
import { store } from "../core/store";
import { colourInput } from "./colours";
import { Game, accuracy, stars, stepsOf, times, type Input, type Outcome } from "./game-engine";
import { holdKey, markKey, setHolding } from "./keyboard";
import { listen, reason, type Heard, type Listener } from "./listen";
import { pause, speed, tick } from "./player";
import { offBy } from "./voice";
import { onAudio } from "../core/audioel";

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
/** The longest an on-screen key sounds while it is held, in seconds. */
const LONGEST_SOUND = 8;

const INPUTS: { input: Input; icon: string; name: string; text: string }[] = [
  { input: "keys", icon: "keys", name: "Keys on screen", text: "Click or tap them under the sheet, and keep them down" },
  { input: "piano", icon: "music", name: "My piano", text: "The microphone hears what you play and how long it rings" },
  { input: "voice", icon: "voice", name: "My voice", text: "Sing the notes, in any octave, and hold them" },
];

let hooks: Hooks;
let game: Game | null = null;
let phase: "off" | "setup" | "play" | "done" = "off";
let staves = new Set<number>();
let input: Input = (["keys", "piano", "voice"] as const).find((x) => x === store.get("game-input")) ?? "keys";
let mic: Listener | null = null;
let opening = 0;
let level = 0;
let sung: number | null = null;
let hints = store.get("game-hints") !== "0";
let frame = 0;
let move: { from: number; to: number; start: number; length: number } | null = null;
let marked: number[] = [];
let shown: Element[] = [];
let filled = new Map<number, Element[]>();
let problem = "";
let before: Best | null = null;
/** When a note was last let go too soon. */
let shortAt = -Infinity;
/** On-screen keys down now, and the notes struck on them, whose sound is the key's. */
const down = new Set<number>();
const byKey = new Set<number>();
/** What the microphone hears still sounding. */
let ringing = new Set<number>();

export const isPlaying = (): boolean => phase === "play";

// ---------- starting and ending ----------

function setup(): void {
  if (!state.id || !state.timemap.length) return;
  scoreOnly.set(false); // the keys have to be seen
  pause();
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

function stopMic(): void {
  opening++;
  mic?.stop();
  mic = null;
  ringing = new Set();
  sung = null;
  level = 0;
}

/** Stops playing, whatever comes next. */
function halt(): void {
  stopMic();
  cancelAnimationFrame(frame);
  frame = 0;
  move = null;
  clearMarks();
  clearFills();
  game = null;
  down.clear();
  byKey.clear();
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

const continued = (): Set<string> => new Set([...state.held, ...Object.values(state.joins)]);

/** The note one is held into, also when a repeat plays it under an id of its own. */
function follow(id: string): string | undefined {
  const base = id.replace(/-rend\d+$/, "");
  const next = state.joins[base];
  if (!next) return undefined;
  const there = next + id.slice(base.length);
  return state.offTime.has(there) ? there : state.offTime.has(next) ? next : undefined;
}

const steps = () =>
  stepsOf(state.timemap, staves, {
    pitchOf: (id) => (state.pitches[id] !== undefined && state.pitches[id] >= 0 ? state.pitches[id] : undefined),
    staffOf: (id) => state.noteStaff[id] ?? 1,
    held: continued(),
    follow,
    offOf: (id) => state.offTime.get(id),
  });

/** Opens the microphone for the input, or closes it. Returns whether it worked. */
async function useInput(to: Input): Promise<boolean> {
  input = to;
  store.set("game-input", to);
  stopMic();
  problem = "";
  if (to === "keys") return true;
  const mine = opening;
  setStatus("Waiting for the microphone…", "busy");
  try {
    const opened = await listen(to, () => game?.waiting ?? [], () => heldByEar(), heard, () => {
      setStatus("The microphone was switched off.", "error");
      stopMic();
      draw();
    });
    if (mine !== opening || phase === "off") {
      opened.stop();
      return false;
    }
    mic = opened;
    setStatus("");
    return true;
  } catch (e) {
    setStatus("");
    if (mine !== opening) return false;
    problem = reason(e);
    if (phase === "play") input = "keys"; // the keys on screen go on working
    return false;
  }
}

/** What the microphone is asked to hear on sounding. */
const heldByEar = (): number[] => (game ? [...game.holding.keys()].filter((p) => !byKey.has(p)) : []);

async function begin(): Promise<void> {
  const list = steps();
  problem = "";
  if (!list.length) {
    problem = "There is nothing to play in the chosen staves.";
    draw();
    return;
  }
  if (!(await useInput(input))) {
    draw();
    return;
  }
  store.set(`game-staves:${state.id}`, [...staves].join());
  start(list);
}

function start(list: ReturnType<typeof steps>): void {
  before = best();
  game = new Game(list);
  game.speed = speed();
  phase = "play";
  down.clear();
  byKey.clear();
  clearFills();
  for (const node of el.score.querySelectorAll(".game-done")) node.classList.remove("game-done");
  state.game = new Set(staves);
  state.at = 0;
  hooks.dim();
  draw();
  moveTo(list[0]!.time, true);
  cancelAnimationFrame(frame);
  frame = requestAnimationFrame(run);
}

/** From the first note, the same way. */
function startOver(): void {
  if (phase === "play" && game) start(steps());
  else void begin();
}

// ---------- playing ----------

/** Go on from a time. Returns whether a game is being played. */
export function gameGoTo(time: number): boolean {
  if (phase !== "play" || !game) return false;
  goTo(game.indexAt(time));
  return true;
}

/**
 * An on-screen key went down. Returns how long it is to sound, in seconds, or null if the game didn't take it: a note
 * that has to be held sounds as long as it is written.
 */
export function gameKey(pitch: number): number | null {
  if (phase !== "play" || !game) return null;
  mic?.deafen(900); // what the page sounds isn't the player's
  down.add(pitch);
  played(pitch, "keys");
  const h = game?.holding.get(pitch);
  if (!h) return 0.8;
  byKey.add(pitch);
  return Math.min(LONGEST_SOUND, (h.end - game!.pos) / game!.speed / 1000 + 0.3);
}

/** An on-screen key went up. */
export function gameKeyUp(pitch: number): void {
  down.delete(pitch);
}

function heard(d: Heard): void {
  level = Math.max(d.level, level * 0.85);
  sung = d.pitch;
  ringing = new Set(d.sounding);
  drawEar();
  if (phase !== "play") return;
  for (const p of d.right) played(p, input);
  if (d.wrong !== null) played(d.wrong, input);
}

/** Whether a note that has to be held still sounds. */
const sounds = (pitch: number): boolean => (byKey.has(pitch) || !mic ? down.has(pitch) : ringing.has(pitch));

function played(pitch: number, by: Input): void {
  if (!game?.step) return;
  if (by !== "keys") byKey.delete(pitch);
  const ids = game.step.notes;
  const outcome = game.play(pitch, performance.now(), by);
  if (outcome === "ignored") return;
  flash(pitch, outcome === "wrong" ? "miss" : "hit");
  after(outcome, ids.map((n) => n.id));
}

/** What follows what happened. `ids` are the notes of the step it happened in. */
function after(outcome: Outcome, ids: string[]): void {
  if (outcome === "wrong" || outcome === "short") {
    shake();
    if (outcome === "short") {
      shortAt = performance.now();
      if (game && !game.held) {
        moveTo(game.step!.time);
        down.clear(); // a new stroke is needed
      }
    }
    drawScore();
  } else if (outcome === "part") mark();
  else if (outcome === "held") {
    clearMarks();
    drawScore();
  } else if (outcome === "right" || outcome === "finished") passed(ids, outcome === "finished");
}

function passed(ids: string[], end: boolean): void {
  shortAt = -Infinity;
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
  clearFills();
  if (outcome === "finished") finish();
  else if (game.step) moveTo(game.step.time);
  drawScore();
}

function goTo(index: number): void {
  if (!game || phase !== "play" || !game.steps.length) return;
  game.goTo(index, performance.now());
  clearFills();
  moveTo(game.step!.time);
  drawScore();
}

/** Where the playhead stands for a time of the score. */
const placeOf = (time: number): number => Math.max(0, hints ? time + JUST_BEFORE : time - JUST_BEFORE);

/** Lets the notes fall until the next ones lie on their keys. */
function moveTo(time: number, atOnce = false): void {
  clearMarks();
  const to = placeOf(time);
  const from = state.at ?? 0;
  const slow = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const length = atOnce || slow || Math.abs(to - from) > 8000 ? 0 : Math.min(MOVE_MS, Math.max(90, Math.abs(to - from)));
  move = { from, to, start: performance.now(), length };
  if (!length) step(performance.now());
}

/** Every frame while playing: time goes on for held notes, and the playhead follows. */
function run(now: number): void {
  frame = requestAnimationFrame(run);
  if (!game || phase !== "play") return;
  game.speed = speed();
  const ids = game.step?.notes.map((n) => n.id) ?? [];
  const holdingBefore = new Map(game.holding);
  const outcome = game.update(now, sounds);
  for (const [pitch, h] of holdingBefore) {
    if (!game.holding.has(pitch) && outcome !== "short") for (const id of h.chain) state.nodes.get(id)?.classList.add("game-done");
  }
  if (outcome !== "ignored") after(outcome, ids);
  if (phase !== "play" || !game) return;
  step(now);
  drawFills();
}

function step(now: number): void {
  if (move) {
    const part = move.length ? Math.min(1, (now - move.start) / move.length) : 1;
    state.at = move.from + (move.to - move.from) * (1 - (1 - part) ** 2);
    tick(part === 1);
    if (part === 1) {
      move = null;
      mark();
    }
    return;
  }
  if (game?.held) {
    state.at = placeOf(game.pos);
    tick();
  }
}

function finish(): void {
  if (!game) return;
  cancelAnimationFrame(frame);
  frame = 0;
  clearMarks();
  clearFills();
  stopMic();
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
  if (!game || !step || game.held) return;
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

function clearFills(): void {
  for (const [pitch, nodes] of filled) {
    holdKey(pitch, null);
    for (const node of nodes) {
      node.classList.remove("game-hold");
      (node as SVGElement).style.removeProperty("--hold");
    }
  }
  filled = new Map();
  setHolding(new Map());
  const bar = el.game.querySelector<HTMLElement>(".game-hold-bar");
  if (bar) bar.hidden = true;
}

/** Held notes fill as they sound: on the sheet, on their keys, in the falling notes and in the panel. */
function drawFills(): void {
  if (!game) return;
  const now = new Map<number, Element[]>();
  const lane = new Map<number, number>();
  let most: { pitch: number; part: number; left: number } | null = null;
  for (const [pitch, h] of game.holding) {
    const part = game.progress(h);
    const colour = colourVar(state.noteStaff[h.id] ?? 1);
    const nodes = h.chain.map((id) => state.nodes.get(id)).filter((n): n is Element => Boolean(n));
    for (const node of nodes) {
      node.classList.add("game-hold");
      (node as SVGElement).style.setProperty("--hold", part.toFixed(3));
      (node as SVGElement).style.setProperty("--part", colour);
    }
    holdKey(pitch, part, colour);
    lane.set(pitch, part);
    now.set(pitch, nodes);
    const left = (h.end - game.pos) / game.speed;
    if (!most || left > most.left) most = { pitch, part, left };
  }
  for (const [pitch, nodes] of filled) {
    if (now.has(pitch)) continue;
    holdKey(pitch, null);
    for (const node of nodes) {
      node.classList.remove("game-hold");
      (node as SVGElement).style.removeProperty("--hold");
    }
  }
  filled = now;
  setHolding(lane);
  const bar = el.game.querySelector<HTMLElement>(".game-hold-bar");
  if (bar) {
    bar.hidden = !most;
    if (most) {
      bar.querySelector("i")!.style.width = `${Math.round(most.part * 100)}%`;
      bar.querySelector("span")!.textContent = `Hold ${noteName(most.pitch)}`;
      bar.setAttribute("aria-valuenow", String(Math.round(most.part * 100)));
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
  game.goTo(game.at, performance.now()); // what was held has other ids now
  clearFills();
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

/** How the notes are played: one choice, the same in setting up and in playing. */
function inputChoice(compact: boolean): HTMLElement {
  const group = h("div", { class: compact ? "game-inputs compact" : "game-inputs" });
  group.setAttribute("role", "radiogroup");
  group.setAttribute("aria-label", "Play with");
  for (const x of INPUTS) {
    const b = h("button", { type: "button", class: "game-input" }, icon(x.icon), h("b", {}, x.name), ...(compact ? [] : [h("small", {}, x.text)]));
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", String(x.input === input));
    b.title = x.text;
    b.addEventListener("pointerdown", (e) => e.preventDefault());
    b.addEventListener("click", () => {
      if (x.input === input && (x.input === "keys" || mic)) return;
      if (phase === "play") {
        input = x.input;
        draw();
        void useInput(x.input).then(() => draw());
      } else {
        input = x.input;
        store.set("game-input", input);
        problem = "";
        draw();
      }
    });
    group.append(b);
  }
  return group;
}

function setHints(to: boolean): void {
  hints = to;
  store.set("game-hints", hints ? "1" : "0");
  if (phase === "play" && game?.step) moveTo(game.held ? game.pos : game.step.time, true);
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

const micText = (): string =>
  input === "voice" ? "What the microphone hears stays in this page. Any octave counts." : input === "piano" ? "What the microphone hears stays in this page." : "Hold a key down for as long as its note is written.";

function drawSetup(): Node[] {
  const b = best();
  return [
    h("div", { class: "game-head" },
      h("strong", {}, "Play along"),
      ...(b ? [h("span", { class: "game-best" }, `Best ${b.points.toLocaleString()}`, starRow(b.stars))] : []),
      h("span", { class: "game-space" }), leaveButton("Close")),
    ...(state.staves.length > 1 ? [h("p", { class: "game-label" }, "Your part"), staffChoice()] : []),
    h("p", { class: "game-label" }, "Play with"),
    inputChoice(false),
    h("div", { class: "game-row" },
      button("Start", () => void begin(), "btn btn-primary", "game"),
      problem ? h("p", { class: "game-text game-problem" }, problem) : h("p", { class: "game-text" }, micText())),
  ];
}

const stat = (name: string, label: string): HTMLElement =>
  h("span", { class: "game-stat" }, h("b", { class: `game-${name}` }, ""), h("small", {}, label));

/** What the microphone hears: how loud, or the note sung and how far from the one asked for. */
function earView(): HTMLElement | null {
  if (!mic) return null;
  if (input === "voice") {
    const view = h("span", { class: "game-sung", title: "What you sing, and how far from the note" },
      icon("voice"), h("b", { class: "game-sung-note" }, "–"), h("span", { class: "meter" }, h("span", { class: "meter-needle" })));
    return view;
  }
  return h("span", { class: "game-level", title: "What the microphone hears" }, icon("mic"), h("span", {}, h("i")));
}

function drawEar(): void {
  const bar = el.game.querySelector<HTMLElement>(".game-level i");
  if (bar) bar.style.width = `${Math.round(level * 100)}%`;
  const note = el.game.querySelector<HTMLElement>(".game-sung-note");
  if (!note) return;
  const view = note.parentElement!;
  const needle = view.querySelector<HTMLElement>(".meter-needle")!;
  if (sung === null) {
    note.textContent = "–";
    needle.style.left = "50%";
    view.classList.remove("in-tune", "live");
    return;
  }
  const want = [...(game?.holding.keys() ?? []), ...(game?.waiting ?? [])];
  const target = want.length ? want.reduce((a, b) => (Math.abs(offBy(sung!, a)) <= Math.abs(offBy(sung!, b)) ? a : b)) : Math.round(sung);
  const cents = Math.round(offBy(sung, target) * 100);
  note.textContent = `${noteName(Math.round(sung))} ${cents > 0 ? "+" : ""}${cents}¢`;
  needle.style.left = `${50 + Math.max(-50, Math.min(50, cents / 2))}%`;
  view.classList.add("live");
  view.classList.toggle("in-tune", Math.abs(cents) <= 25);
}

function drawPlay(): Node[] {
  const bar = h("div", { class: "game-bar" }, h("i"));
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-label", "How far you are");
  const hold = h("div", { class: "game-hold-bar" }, h("span", {}, ""), h("span", { class: "game-hold-track" }, h("i")));
  hold.setAttribute("role", "progressbar");
  hold.setAttribute("aria-label", "How long the note has sounded");
  hold.hidden = true;
  const ear = earView();
  return [
    h("div", { class: "game-row" },
      h("span", { class: "game-notes" }),
      stat("points", "points"), stat("times", "streak"), stat("right", "right"),
      ...(ear ? [ear] : []),
    ),
    h("div", { class: "game-row game-meters" }, bar, hold),
    h("div", { class: "game-row game-controls" },
      button("Back", () => game && goTo(game.at - 1), "btn", "prev"),
      button("Skip", skip, "btn", "skip"),
      hintButton(),
      button("Start over", startOver, "btn", "again"),
      inputChoice(true),
      h("span", { class: "game-space" }),
      button("Change part", setup, "btn", "gear"),
      leaveButton("Stop", "btn btn-primary"),
    ),
    ...(problem ? [h("p", { class: "game-text game-problem" }, problem)] : []),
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
    h("p", { class: "game-text" },
      `${Math.round(accuracy(s) * 100)}% right, ${s.wrong} wrong, ${s.short} let go too soon, ${s.skipped} skipped. Longest streak ${s.best}, ${s.quick} quick.`),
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
  const verb = input === "voice" ? "sing" : "play";
  const again = performance.now() - shortAt < 2500 ? "Too short. " : "";
  set("notes", game.held ? "Hold it…" : game.waiting.length ? `${again}Now ${verb} ${game.waiting.map((p) => noteName(p)).join(" ")}` : "");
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
  drawEar();
}

export function initGame(h_: Hooks): void {
  hooks = h_;
  el.gameBtn.addEventListener("click", () => (phase === "off" ? setup() : undefined));
  el.viewBtn.addEventListener("click", () => phase !== "off" && mode.set("view"));
  mode.watch((m) => m !== "game" && leave());
  onAudio("play", () => phase !== "off" && mode.set("view"));
  addEventListener("pagehide", () => phase !== "off" && mode.set("view"));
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
