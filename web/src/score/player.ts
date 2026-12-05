// Playback: the <audio> element plays the server-rendered stems (or a mix, or the user's recording) and the playhead
// is mapped back to Verovio's timemap to highlight notes, the current bar, the keys and the falling notes.

import { api } from "../services/api";
import { el, h, setStatus, statusIs } from "../core/dom";
import { activeKeyList, drawFalling, paintKeys } from "./keyboard";
import { followKeys } from "./keysize";
import { showBar } from "./bars";
import { initLoop, isLooping, loopJump } from "./loop";
import { noteName } from "../core/music";
import { moving, playhead } from "../core/playhead";
import { colourVar, labelFor, mixParams, shownStaff, state } from "../core/state";
import { noteMarkup, noteWords } from "../core/notesign";
import { applyMix, attach, hooked, playingStems, stemsPlayable } from "./stems";
import { cancelHandover, handOver } from "./handover";
import { onAudio } from "../core/audioel";

const TEMPO_STEPS = [50, 60, 70, 75, 80, 85, 90, 95, 100, 105, 110, 120, 135, 150, 175];
let rate = 100;
/** How fast the score is played: 1 as written. */
export const speed = (): number => rate / 100;
let scrubbing = false;
let rafId = 0;

const fmt = (s: number): string => {
  if (!Number.isFinite(s)) s = 0;
  return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
};

function setEnabled(on: boolean): void {
  el.play.disabled = el.restart.disabled = el.scrub.disabled = !on;
}

export const pianoSourceText = (): string =>
  state.expressive ? "Grand piano, rendered from the score" : "Grand piano, straight tempo";

export function setAudio(
  opts: { keepPosition?: boolean; resumeAt?: number; wasPlaying?: boolean; mixOnly?: boolean } = {},
): void {
  if (state.source !== "piano" || !state.id) return;
  // With the stems, a change to the mix is only a change of gains: it is heard at once and nothing stops
  if (opts.mixOnly && playingStems()) {
    applyMix();
    return;
  }
  // Mixed by the server (Safari): the old mix plays on until the new one takes over
  if (opts.mixOnly && !hooked() && state.audioReady && !el.audio.paused) {
    const mix = mixParams();
    setStatus(
      Object.keys(mix.levels).length
        ? "Re-rendering the piano at the new volumes; it plays on meanwhile…"
        : "Re-rendering the piano without the muted parts; it plays on meanwhile…",
      "busy",
    );
    handOver(api.audioUrl(state.id, mix), () => new Audio(), (ok) => {
      if (!ok) {
        setAudio({ keepPosition: true }); // as before: stop, load, go on
        return;
      }
      if (statusIs("busy")) setStatus("");
      tick(true);
    });
    return;
  }
  cancelHandover();
  const keep = Boolean(opts.keepPosition);
  const prev = keep && !state.audioReady ? state.pending : null;
  const resumeAt = opts.resumeAt ?? (prev ? prev.resumeAt : keep ? el.audio.currentTime : 0);
  const wasPlaying = opts.wasPlaying ?? (prev ? prev.wasPlaying : keep && !el.audio.paused);
  state.audioReady = false;
  setEnabled(false);
  if (!state.soundfont) return;
  if (!el.audio.paused) el.audio.pause();
  const mix = mixParams();
  const stems = stemsPlayable();
  el.audio.src = stems
    ? api.stemsUrl(state.id, { transpose: mix.transpose, expressive: mix.expressive })
    : api.audioUrl(state.id, mix);
  applyMix(false);
  setStatus(
    stems
      ? "Preparing the piano…"
      : Object.keys(mix.levels).length
        ? "Re-rendering the piano at the new volumes…"
        : mix.mute.length
          ? "Re-rendering the piano without the muted parts…"
          : "Preparing the piano…",
    "busy",
  );
  el.audio.load();
  state.pending = { resumeAt, wasPlaying };
}

/** This browser hears the stems mixed down: from now on the server mixes, as before. */
function mixOnServer(): void {
  if (state.source === "piano" && playingStems()) setAudio({ keepPosition: true });
}

export function initPlayer(): void {
  el.audio.preservesPitch = true;
  onAudio("canplay", () => {
    if (state.audioReady) return;
    state.audioReady = true;
    setEnabled(true);
    el.audio.playbackRate = rate / 100;
    if (statusIs("busy") && /^(Preparing|Re-rendering|Loading)/.test(el.status.textContent ?? "")) setStatus("");
    const p = state.pending;
    state.pending = null;
    if (p?.resumeAt) el.audio.currentTime = Math.min(p.resumeAt, el.audio.duration || p.resumeAt);
    tick(true);
    if (p?.wasPlaying) play();
  });
  onAudio("error", async () => {
    if (!el.audio.src) return;
    if (state.source !== "piano") {
      setStatus("This browser can't play that recording. Try WAV or MP3.", "error");
      return;
    }
    const res = await fetch(el.audio.src).catch(() => null);
    let msg = "Couldn't load the piano audio.";
    if (res && !res.ok) {
      try {
        msg = ((await res.json()) as { detail: string }).detail;
      } catch {
        /* keep the default */
      }
    }
    setStatus(msg, "error");
  });
  onAudio("play", () => {
    showPlaying(true);
    startLoop();
  });
  onAudio("pause", () => {
    stopLoop();
    showPlaying(false);
    tick();
  });
  // Frames stop in a background tab, so the loop is also kept here
  onAudio("timeupdate", keepInLoop);
  initLoop((ms) => seekTo(ms));
  onAudio("ended", () => {
    if (isLooping()) {
      keepInLoop(true);
      play();
      return;
    }
    stopLoop();
    showPlaying(false);
    tick(true);
  });

  el.play.addEventListener("click", () => (el.audio.paused ? play() : pause()));
  el.restart.addEventListener("click", () => {
    pause();
    el.audio.currentTime = 0;
    tick(true);
    el.desk.scrollTo({ top: 0 });
  });
  el.scrub.addEventListener("input", () => {
    scrubbing = true;
    if (el.audio.duration) el.audio.currentTime = (Number(el.scrub.value) / 1000) * el.audio.duration;
    tick(true);
  });
  const stopScrub = () => {
    scrubbing = false;
  };
  el.scrub.addEventListener("change", stopScrub);
  el.scrub.addEventListener("pointerup", stopScrub);
  el.scrub.addEventListener("blur", stopScrub);
  el.tempoDown.addEventListener("click", () => stepTempo(-1));
  el.tempoUp.addEventListener("click", () => stepTempo(1));
  showTempo();

  el.recording.addEventListener("change", () => {
    const f = el.recording.files?.[0];
    el.recording.value = "";
    if (!f) return;
    pause();
    if (state.recordingUrl) URL.revokeObjectURL(state.recordingUrl);
    state.recordingUrl = URL.createObjectURL(f);
    state.source = "file";
    state.audioReady = false;
    setEnabled(false);
    el.audio.src = state.recordingUrl;
    applyMix(false);
    el.audio.load();
    setStatus(`Loading ${f.name}…`, "busy");
    el.sourceLabel.textContent = `Your recording: ${f.name}`;
    el.sourcePiano.hidden = false;
  });
  el.sourcePiano.addEventListener("click", () => usePiano());
  addEventListener("resize", () => drawFalling(playhead(), shownStaff));
}

export function usePiano(reload = true): void {
  pause();
  if (state.recordingUrl) {
    URL.revokeObjectURL(state.recordingUrl);
    state.recordingUrl = null;
  }
  state.source = "piano";
  el.sourceLabel.textContent = pianoSourceText();
  el.sourcePiano.hidden = true;
  if (reload && state.id) setAudio();
}

function showPlaying(on: boolean): void {
  el.play.setAttribute("aria-label", on ? "Pause" : "Play");
  el.play.title = on ? "Pause (Space)" : "Play (Space)";
  el.play.querySelector(".i-play")?.classList.toggle("hidden", on);
  el.play.querySelector(".i-pause")?.classList.toggle("hidden", !on);
}

function startLoop(): void {
  cancelAnimationFrame(rafId);
  rafId = requestAnimationFrame(loop);
}

function stopLoop(): void {
  cancelAnimationFrame(rafId);
  rafId = 0;
}

export function play(): void {
  if (!state.audioReady) return;
  attach(mixOnServer);
  keepInLoop(true);
  el.audio.play().catch(() => {
    stopLoop();
    showPlaying(false);
  });
}

export function pause(): void {
  el.audio.pause();
  stopLoop();
  showPlaying(false);
}

export const togglePlay = (): void => (el.audio.paused ? play() : pause());

export function seekBy(seconds: number): void {
  if (!state.audioReady) return;
  const max = Number.isFinite(el.audio.duration) ? el.audio.duration : Infinity;
  el.audio.currentTime = Math.min(max, Math.max(0, el.audio.currentTime + seconds));
  tick(true);
}

export function seekTo(ms: number): void {
  if (!state.audioReady) return;
  const max = Number.isFinite(el.audio.duration) ? el.audio.duration : Infinity;
  el.audio.currentTime = Math.min(max, Math.max(0, ms / 1000 + 0.001));
  tick(true);
}

/** Back to the start of the looped passage once playback has left it. */
function keepInLoop(now: unknown = false): void {
  if ((el.audio.paused && now !== true) || el.audio.seeking || scrubbing) return;
  const to = loopJump(el.audio.currentTime * 1000);
  if (to !== null) seekTo(to);
}

function loop(): void {
  keepInLoop();
  tick();
  if (!el.audio.paused) rafId = requestAnimationFrame(loop);
  else rafId = 0;
}

// ---------- tempo ----------

function stepTempo(dir: number): void {
  const i = TEMPO_STEPS.indexOf(rate);
  rate = TEMPO_STEPS[Math.max(0, Math.min(TEMPO_STEPS.length - 1, (i < 0 ? 8 : i) + dir))] ?? 100;
  el.audio.playbackRate = rate / 100;
  showTempo();
}

export function showTempo(): void {
  const beat = state.info?.beat;
  const written = beat ? noteWords(beat.unit, beat.dots) : "";
  if (beat) {
    const played = Math.round((beat.bpm * rate) / 100);
    // At 100% the score's own tempo; at another speed the tempo heard, and the speed
    el.tempoVal.innerHTML = `${noteMarkup(beat.unit, beat.dots)}<span> = ${rate === 100 ? beat.bpm : `${played} · ${rate}%`}</span>`;
    el.tempoVal.title =
      `${rate}% of the ${beat.marked ? "written" : "usual"} tempo: ${played} ${written}s a minute` +
      (rate === 100 ? "" : `, where the score has ${beat.bpm}`);
    el.tempoVal.setAttribute("aria-label", `Speed ${rate}%, ${played} ${written}s a minute`);
  } else {
    el.tempoVal.textContent = `${rate}%`;
    el.tempoVal.title = `${rate}% of the written tempo`;
    el.tempoVal.setAttribute("aria-label", `Speed ${rate}%`);
  }
  el.tempoDown.disabled = rate <= TEMPO_STEPS[0]!;
  el.tempoUp.disabled = rate >= TEMPO_STEPS[TEMPO_STEPS.length - 1]!;
}

// ---------- playhead ----------

/** Index of the last timemap entry at or before t (ms). */
function entryAt(t: number): number {
  const tm = state.timemap;
  let lo = 0;
  let hi = tm.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (tm[mid]!.tstamp <= t) {
      ans = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  return ans;
}

export function tick(force = false): void {
  const t = playhead();
  const dur = el.audio.duration || 0;
  el.clock.textContent = `${fmt(t / 1000)} / ${fmt(dur)}`;
  if (!scrubbing && dur) el.scrub.value = String(Math.round((t / 1000 / dur) * 1000));
  el.scrub.style.setProperty("--at", `${Number(el.scrub.value) / 10}%`);
  drawFalling(t, shownStaff);

  const idx = entryAt(t);
  if (idx === state.activeIdx && !force) return;
  const incremental = idx > state.activeIdx && !force;
  const next = incremental ? new Set(state.active) : new Set<string>();
  let measure = incremental ? state.currentMeasure : null;
  for (let i = incremental ? state.activeIdx + 1 : 0; i <= idx; i++) {
    const e = state.timemap[i]!;
    for (const id of e.off ?? []) next.delete(id);
    for (const id of e.on ?? []) if (shownStaff(state.noteStaff[id] ?? 1)) next.add(id);
    if (e.measureOn) measure = e.measureOn;
  }
  for (const id of state.active) if (!next.has(id)) state.nodes.get(id)?.classList.remove("playing");
  for (const id of next) {
    const node = state.nodes.get(id);
    if (!node) continue;
    node.classList.add("playing");
    (node as SVGElement).style.setProperty("--part", colourVar(state.noteStaff[id] ?? 1));
  }
  state.active = next;
  state.activeIdx = idx;
  paintKeys(activeKeyList());
  followKeys(activeKeyList().map((k) => k.pitch));
  showNowPlaying();
  if (measure !== state.currentMeasure || force) {
    state.currentMeasure = measure;
    showMeasure(measure);
  }
}

export function showNowPlaying(): void {
  const items = [...state.active]
    .map((id) => ({ staff: state.noteStaff[id] ?? 1, pitch: state.pitches[id] ?? -1 }))
    .filter((x) => x.pitch >= 0)
    .sort((a, b) => a.staff - b.staff || b.pitch - a.pitch);
  el.now.replaceChildren(...items.slice(0, 8).map((x) => h("span", {}, labelFor(x.staff, true) + noteName(x.pitch))));
}

// ---------- current bar ----------

let band: HTMLDivElement | null = null;

export function showMeasure(id: string | null): void {
  const n = id ? state.measureNo.get(id) : undefined;
  el.measureLabel.textContent = n ? `Bar ${n}` : "";
  showBar(id);
  const node = id ? state.nodes.get(id) : undefined;
  const page = node?.closest<HTMLElement>(".page");
  if (!node || !page || !el.band.checked) {
    band?.remove();
    band = null;
    return;
  }
  band ??= h("div", { class: "measure-band" });
  if (band.parentElement !== page) page.prepend(band);
  // The staff lines of every staff in the bar: the measure's own box, which skips lyrics and dynamics.
  const staves = node.querySelectorAll<SVGGElement>(":scope > g.staff");
  const boxes = [...(staves.length ? staves : [node])].map((s) => s.getBoundingClientRect());
  const p = page.getBoundingClientRect();
  const left = Math.min(...boxes.map((b) => b.left));
  const right = Math.max(...boxes.map((b) => b.right));
  const top = Math.min(...boxes.map((b) => b.top));
  const bottom = Math.max(...boxes.map((b) => b.bottom));
  Object.assign(band.style, {
    left: `${left - p.left - 2}px`,
    top: `${top - p.top - 4}px`,
    width: `${right - left + 4}px`,
    height: `${bottom - top + 8}px`,
  });
  follow(node);
}

function follow(node: Element): void {
  if (!el.follow.checked || !moving()) return;
  const r = node.getBoundingClientRect();
  const d = el.desk.getBoundingClientRect();
  const down = r.top < d.top + 24 || r.bottom > d.bottom - 24;
  const along = r.left < d.left || r.right > d.right - 24;
  if (!down && !along) return;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  el.desk.scrollBy({ top: down ? r.top - d.top - 64 : 0, left: along ? r.left - d.left - 64 : 0, behavior: reduce ? "auto" : "smooth" });
}
