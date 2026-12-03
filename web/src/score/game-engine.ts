// The rules of the game: the notes of the chosen staves one after the other, waiting for each until it is played,
// and then until it has sounded for as long as it is written.

/** A note to strike, with how long it sounds: through its ties, and through a slur over the same pitch. */
export interface Note {
  id: string;
  pitch: number;
  /** When it starts and stops sounding, in ms of the score. */
  on: number;
  end: number;
  /** It and the notes it is held into. */
  chain: string[];
}

/** What has to be played together. */
export interface Step {
  /** When, in ms of the score. */
  time: number;
  pitches: number[];
  ids: string[];
  notes: Note[];
  /** Until when what sounds now has to be held: the next step, or the end of the last note before a rest. */
  until: number;
}

export interface Entry {
  tstamp: number;
  on?: string[];
}

export interface Lookup {
  pitchOf: (id: string) => number | undefined;
  staffOf: (id: string) => number;
  /** Notes that are held on from another one, which aren't struck. */
  held: ReadonlySet<string>;
  /** The note one is held into. */
  follow?: (id: string) => string | undefined;
  /** When a note stops sounding. */
  offOf?: (id: string) => number | undefined;
}

/** A note and those it is held into. */
export function chainOf(id: string, follow: (id: string) => string | undefined = () => undefined): string[] {
  const chain = [id];
  for (let next = follow(id); next && chain.length < 64 && !chain.includes(next); next = follow(next)) chain.push(next);
  return chain;
}

/** The steps of some staves: what starts together, without notes that are only held on. */
export function stepsOf(timemap: readonly Entry[], staves: ReadonlySet<number>, k: Lookup): Step[] {
  const steps: Step[] = [];
  for (const e of timemap) {
    const ids = (e.on ?? []).filter((id) => staves.has(k.staffOf(id)) && !k.held.has(id.replace(/-rend\d+$/, "")) && k.pitchOf(id) !== undefined);
    if (!ids.length) continue;
    const notes = ids.map((id): Note => {
      const chain = chainOf(id, k.follow);
      const end = k.offOf?.(chain.at(-1)!) ?? e.tstamp;
      return { id, pitch: k.pitchOf(id)!, on: e.tstamp, end: Math.max(e.tstamp, end), chain };
    });
    const pitches = [...new Set(notes.map((n) => n.pitch))].sort((a, b) => a - b);
    steps.push({ time: e.tstamp, pitches, ids, notes, until: e.tstamp });
  }
  // What sounds at a step, struck there or before, decides how long it is held
  let last = -Infinity;
  steps.forEach((s, i) => {
    last = Math.max(last, ...s.notes.map((n) => n.end));
    const next = steps[i + 1]?.time ?? Infinity;
    s.until = Math.max(s.time, Math.min(next, last));
  });
  return steps;
}

/** Where the notes come from. Keys are the on-screen ones; a piano or a voice is heard by the microphone. */
export type Input = "keys" | "piano" | "voice";

/**
 * How many notes of a chord have to be heard: a microphone may miss one of a piano's chord that others cover, and a
 * voice sings one of them.
 */
export const enough = (count: number, by: Input | boolean): number =>
  by === "voice" ? 1 : (by === true || by === "piano") && count > 2 ? Math.ceil((count * 2) / 3) : count;

/**
 * How much sooner than written a note may stop, in ms as played: a short note need not be held at all, a long one
 * a tenth less, and what a microphone hears a little less again, as it hears a note stop a little late.
 */
export const leeway = (ms: number, by: Input = "keys"): number =>
  Math.max(Math.min(ms, 250), 150 + ms / 10) + (by === "keys" ? 0 : 100);

export interface Score {
  points: number;
  streak: number;
  best: number;
  right: number;
  wrong: number;
  skipped: number;
  quick: number;
  /** Notes let go before their time. */
  short: number;
}

const POINTS = 100;
const QUICK = 50;
/** A step is quick if it takes no longer than this much of its written time, and never less than this. */
const QUICK_SHARE = 1.4;
const QUICK_MS = 700;
const MAX_TIMES = 4;

/** Every ten right notes in a row count for more. */
export const times = (streak: number): number => Math.min(MAX_TIMES, 1 + Math.floor(streak / 10));

export const accuracy = (s: Score): number => {
  const all = s.right + s.wrong + s.skipped + (s.short ?? 0);
  return all ? s.right / all : 1;
};

export const stars = (s: Score): number => {
  const a = accuracy(s);
  return a >= 0.95 ? 3 : a >= 0.8 ? 2 : a >= 0.5 ? 1 : 0;
};

/** `held`: all is struck and now has to sound. `short`: a note was let go too soon. */
export type Outcome = "right" | "part" | "held" | "short" | "wrong" | "ignored" | "finished";

/** A struck note that has to go on sounding. */
export interface Holding extends Note {
  /** The step it was struck in. */
  from: number;
}

export class Game {
  steps: readonly Step[];
  at = 0;
  score: Score = { points: 0, streak: 0, best: 0, right: 0, wrong: 0, skipped: 0, quick: 0, short: 0 };
  /** How fast the score goes: 1 as written. */
  speed = 1;
  /** Where the score is while notes are held, in ms of the score. */
  pos = 0;
  /** The notes that have to go on sounding, by pitch. */
  readonly holding = new Map<number, Holding>();
  private got = new Set<number>();
  private since = 0;
  private holdingNow = false;
  private by: Input = "keys";
  private last = 0;

  constructor(steps: readonly Step[]) {
    this.steps = steps;
    this.pos = steps[0]?.time ?? 0;
  }

  get step(): Step | undefined {
    return this.steps[this.at];
  }

  get finished(): boolean {
    return this.at >= this.steps.length;
  }

  /** All of the step is struck and is being held. */
  get held(): boolean {
    return this.holdingNow;
  }

  /** What is still to be struck now. */
  get waiting(): number[] {
    return this.holdingNow ? [] : (this.step?.pitches.filter((p) => !this.got.has(p)) ?? []);
  }

  isGot(pitch: number): boolean {
    return this.got.has(pitch);
  }

  /** How far a held note has sounded, 0 to 1. */
  progress(note: Note): number {
    return note.end > note.on ? Math.max(0, Math.min(1, (this.pos - note.on) / (note.end - note.on))) : 1;
  }

  /** Real ms for score ms. */
  private real(ms: number): number {
    return ms / (this.speed || 1);
  }

  /** A key went down. `by` is how it was played: the microphone may miss a note of a chord. */
  play(pitch: number, now: number, by: Input | boolean = "keys"): Outcome {
    const step = this.step;
    if (!step) return "ignored";
    this.by = by === true ? "piano" : by === false ? "keys" : by;
    const sounding = this.holding.get(pitch);
    if (sounding) {
      // Struck again where it is asked for again: the old one is done with
      if (this.holdingNow || sounding.from === this.at || !step.pitches.includes(pitch) || this.got.has(pitch)) return "ignored";
      this.holding.delete(pitch);
    }
    if (this.holdingNow || !step.pitches.includes(pitch)) return this.miss();
    if (this.got.has(pitch)) return "ignored";
    this.got.add(pitch);
    for (const n of step.notes) {
      if (n.pitch === pitch && this.real(n.end - step.time) > leeway(this.real(n.end - n.on), this.by)) this.holding.set(pitch, { ...n, from: this.at });
    }
    if (this.got.size < enough(step.pitches.length, this.by)) return "part";
    this.holdingNow = true;
    this.pos = step.time;
    this.last = now;
    const outcome = this.update(now, () => true);
    return outcome === "ignored" ? "held" : outcome;
  }

  /**
   * Time goes on while what has to sound is held. `sounds` says whether a pitch still sounds: its key is down, or the
   * microphone hears it. Returns what happened, or `ignored` if nothing did.
   */
  update(now: number, sounds: (pitch: number) => boolean): Outcome {
    const dt = Math.max(0, now - this.last);
    this.last = now;
    const step = this.step;
    if (!step) return "ignored";
    // A note let go: in time, or too soon
    for (const [pitch, h] of this.holding) {
      if (sounds(pitch)) continue;
      const left = this.real(h.end - this.pos);
      this.holding.delete(pitch);
      if (left <= leeway(this.real(h.end - h.on), this.by)) continue;
      this.score.short++;
      this.score.streak = 0;
      if (h.from === this.at) this.again();
      return "short";
    }
    if (!this.holdingNow) return "ignored";
    this.pos = Math.min(step.until, this.pos + dt * (this.speed || 1));
    if (this.real(step.until - this.pos) > leeway(this.real(step.until - step.time), this.by)) return "ignored";
    this.credit(step, now);
    return this.next(now);
  }

  /** The step is to be played again: what of it sounds no longer counts. */
  private again(): void {
    for (const [pitch, h] of this.holding) if (h.from === this.at) this.holding.delete(pitch);
    this.got.clear();
    this.holdingNow = false;
    this.pos = this.step?.time ?? this.pos;
  }

  private miss(): Outcome {
    this.score.wrong++;
    this.score.streak = 0;
    return "wrong";
  }

  private credit(step: Step, now: number): void {
    const s = this.score;
    const before = this.steps[this.at - 1];
    const written = before ? step.time - before.time : 0;
    const quick = this.since > 0 && now - this.since <= Math.max(QUICK_MS, written * QUICK_SHARE);
    s.right++;
    s.streak++;
    s.best = Math.max(s.best, s.streak);
    if (quick) s.quick++;
    s.points += (POINTS + (quick ? QUICK : 0)) * times(s.streak);
  }

  private next(now: number): Outcome {
    this.at++;
    this.got.clear();
    this.holdingNow = false;
    this.since = now;
    const step = this.step;
    if (step) {
      this.pos = step.time;
      // What sounds on into the next step goes on being held there, and what is done with is let go
      for (const [pitch, h] of this.holding) if (this.real(h.end - this.pos) <= leeway(this.real(h.end - h.on), this.by)) this.holding.delete(pitch);
    } else this.holding.clear();
    return this.finished ? "finished" : "right";
  }

  /** Go on without playing it. */
  skip(now: number): Outcome {
    if (this.finished) return "ignored";
    this.score.skipped++;
    this.score.streak = 0;
    this.holding.clear();
    return this.next(now);
  }

  /** Go on from another place; nothing is counted. */
  goTo(index: number, now: number): void {
    this.at = Math.max(0, Math.min(this.steps.length - 1, index));
    this.got.clear();
    this.holding.clear();
    this.holdingNow = false;
    this.pos = this.step?.time ?? 0;
    this.since = now;
    this.last = now;
  }

  /** The step at or after a time. */
  indexAt(time: number): number {
    const i = this.steps.findIndex((s) => s.time >= time - 20);
    return i < 0 ? this.steps.length - 1 : i;
  }
}
