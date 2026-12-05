// The parts mixer while it plays. The piano comes as one WAV of stems (app/stems.py): its first stereo pair is the
// whole score and pair i is staff i+1 by itself. The <audio> element plays it, so the clock, the speed and the seeking
// stay what they were; Web Audio splits its channels and gives every pair its own gain. Muting, soloing or a volume
// only moves those gains, at once, with a short ramp against clicks.

import { audioCtx } from "./audition";
import { el } from "../core/dom";
import { levelOf, state, switchedOn } from "../core/state";

/** Pairs of channels in one file, as many as Chrome plays from one. */
export const MAX_STEMS = 16;
/** Seconds a gain takes to move: short enough to be heard at once, long enough not to click. */
const RAMP = 0.015;

type Graph = { ctx: AudioContext; plain: GainNode; stems: GainNode; left: GainNode[]; right: GainNode[] };
let graph: Graph | null = null;
/**
 * Safari, and every browser on iOS, which are Safari underneath: the <audio> element plays, its clock runs, but what it
 * gives Web Audio is silent. There the element is never led through Web Audio and the server mixes, as before.
 */
export const silentThroughWebAudio = (vendor = globalThis.navigator?.vendor ?? ""): boolean => /^Apple/.test(vendor);
/** This browser plays the channels of the file one by one; false sends the mixer back to the server. */
let works = !silentThroughWebAudio();
let probing: Promise<boolean> | null = null;

/** The <audio> element is heard through Web Audio, which can't be undone: it stays the element. */
export const hooked = (): boolean => graph !== null;

/** Whether this score's piano can be mixed here, from stems. */
export const stemsPlayable = (): boolean => works && state.staves.length >= 1 && state.staves.length <= MAX_STEMS;

/** The <audio> element has the stems, so a change to the mix is made here. */
export const playingStems = (): boolean => state.source === "piano" && /\/stems\.wav(\?|$)/.test(el.audio.src);

/**
 * The gain of each pair. A staff sounds at (percent/100)², as FluidSynth makes the volume of a downloaded mix. The first
 * staff isn't in the file by itself: it is the whole less the others, so the whole gets its gain and every other pair
 * the difference between its own and that one.
 */
export function pairGains(): number[] {
  const g = state.staves.map((s) => (switchedOn(s.n) ? (levelOf(s.n) / 100) ** 2 : 0));
  const first = g[0] ?? 1;
  return g.map((x, i) => (i === 0 ? first : x - first));
}

function build(): Graph {
  const ctx = audioCtx();
  const source = ctx.createMediaElementSource(el.audio);
  // Recordings and mixes made by the server, as they are
  const plain = ctx.createGain();
  source.connect(plain).connect(ctx.destination);
  const split = ctx.createChannelSplitter(2 * MAX_STEMS);
  const merge = ctx.createChannelMerger(2);
  const stems = ctx.createGain();
  source.connect(split);
  const left: GainNode[] = [];
  const right: GainNode[] = [];
  for (let i = 0; i < MAX_STEMS; i++) {
    const l = ctx.createGain();
    const r = ctx.createGain();
    l.gain.value = r.gain.value = 0;
    split.connect(l, 2 * i);
    split.connect(r, 2 * i + 1);
    l.connect(merge, 0, 0); // what reaches one input is added up
    r.connect(merge, 0, 1);
    left.push(l);
    right.push(r);
  }
  merge.connect(stems).connect(ctx.destination);
  return { ctx, plain, stems, left, right };
}

function glide(param: AudioParam, value: number, now: number, ramp: boolean): void {
  if (!ramp) {
    param.cancelScheduledValues(0);
    param.value = value;
    return;
  }
  if (Math.abs(param.value - value) < 1e-6) return;
  param.cancelScheduledValues(now);
  param.setValueAtTime(param.value, now);
  param.linearRampToValueAtTime(value, now + RAMP);
}

/** Set the gains to the mix as it is now. Before the first press nothing plays, and nothing is built yet. */
export function applyMix(ramp = true): void {
  if (!graph) return;
  const { ctx, plain, stems, left, right } = graph;
  const now = ctx.currentTime;
  const on = playingStems();
  glide(plain.gain, on ? 0 : 1, now, false);
  glide(stems.gain, on ? 1 : 0, now, false);
  const g = on ? pairGains() : [];
  for (let i = 0; i < MAX_STEMS; i++) {
    glide(left[i]!.gain, g[i] ?? 0, now, ramp && on);
    glide(right[i]!.gain, g[i] ?? 0, now, ramp && on);
  }
}

/**
 * Called as playback starts, within the press: from then on the <audio> element is heard through Web Audio. If this
 * browser turns out to give the channels of the file mixed down, `onUnplayable` is told once.
 */
export function attach(onUnplayable: () => void): void {
  if (!works) return; // the element plays by itself: once led through Web Audio, it can't be led back
  if (!graph) {
    try {
      graph = build();
    } catch {
      works = false; // no Web Audio here: the element plays by itself, and the server mixes
      onUnplayable();
      return;
    }
    applyMix(false);
  }
  if (!probing && playingStems()) {
    probing = channelsKeptApart(graph.ctx);
    void probing.then((ok) => {
      if (ok) return;
      works = false;
      onUnplayable();
    });
  }
}

/** A quarter of a second of four channels, a tone in the third only. */
function probeWav(): Blob {
  const rate = 44100;
  const frames = rate / 4;
  const channels = 4;
  const buf = new DataView(new ArrayBuffer(44 + frames * channels * 2));
  const text = (at: number, s: string) => [...s].forEach((c, i) => buf.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF");
  buf.setUint32(4, 36 + frames * channels * 2, true);
  text(8, "WAVEfmt ");
  buf.setUint32(16, 16, true);
  buf.setUint16(20, 1, true);
  buf.setUint16(22, channels, true);
  buf.setUint32(24, rate, true);
  buf.setUint32(28, rate * channels * 2, true);
  buf.setUint16(32, channels * 2, true);
  buf.setUint16(34, 16, true);
  text(36, "data");
  buf.setUint32(40, frames * channels * 2, true);
  for (let f = 0; f < frames; f++) {
    buf.setInt16(44 + (f * channels + 2) * 2, Math.round(16000 * Math.sin((2 * Math.PI * 440 * f) / rate)), true);
  }
  return new Blob([buf.buffer], { type: "audio/wav" });
}

/** Whether the engine runs, waiting a second for it. */
function running(ctx: AudioContext): Promise<boolean> {
  if (ctx.state === "running") return Promise.resolve(true);
  return new Promise((resolve) => {
    const look = () => {
      if (ctx.state !== "running") return;
      clearTimeout(timer);
      ctx.removeEventListener("statechange", look);
      resolve(true);
    };
    const timer = setTimeout(() => {
      ctx.removeEventListener("statechange", look);
      resolve(ctx.state === "running");
    }, 1000);
    ctx.addEventListener("statechange", look);
  });
}

/**
 * Whether the channels of a file reach Web Audio one by one (Chrome, Firefox), mixed down to two, or not at all. Only
 * the first is good: a tone that isn't heard where it should be sends the mixer back to the server.
 */
async function channelsKeptApart(ctx: AudioContext): Promise<boolean> {
  if (!(await running(ctx))) return false;
  return new Promise((resolve) => {
    const url = URL.createObjectURL(probeWav());
    const a = new Audio(url);
    let done = false;
    const nodes: AudioNode[] = [];
    const finish = (ok: boolean) => {
      if (done) return;
      done = true;
      a.pause();
      nodes.forEach((n) => n.disconnect());
      URL.revokeObjectURL(url);
      resolve(ok);
    };
    try {
      const source = ctx.createMediaElementSource(a);
      const split = ctx.createChannelSplitter(4);
      const third = ctx.createAnalyser();
      const first = ctx.createAnalyser();
      const quiet = ctx.createGain();
      quiet.gain.value = 0;
      source.connect(split);
      split.connect(third, 2);
      split.connect(first, 0);
      third.connect(quiet);
      first.connect(quiet);
      quiet.connect(ctx.destination);
      nodes.push(source, split, third, first, quiet);
      const peak = (x: AnalyserNode) => {
        const d = new Float32Array(x.fftSize);
        x.getFloatTimeDomainData(d);
        return d.reduce((m, v) => Math.max(m, Math.abs(v)), 0);
      };
      let heard = 0;
      let mixed = false;
      const look = setInterval(() => {
        const p3 = peak(third);
        if (p3 > 0.1) heard++;
        if (peak(first) > 0.05) mixed = true;
      }, 30);
      a.addEventListener("ended", () => {
        clearInterval(look);
        finish(heard > 0 && !mixed);
      });
      a.play().catch(() => {
        clearInterval(look);
        finish(false);
      });
      setTimeout(() => {
        clearInterval(look);
        finish(heard > 0 && !mixed);
      }, 2000);
    } catch {
      finish(false);
    }
  });
}
