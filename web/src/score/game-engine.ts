// The rules of the game: the notes of the chosen staves one after the other, waiting for each until it is played.

/** What has to be played together. */
export interface Step {
  /** When, in ms of the score. */
  time: number;
  pitches: number[];
  ids: string[];
}

export interface Entry {
  tstamp: number;
  on?: string[];
}

/** The steps of some staves: what starts together, without notes that are only held on. */
export function stepsOf(
  timemap: readonly Entry[],
  pitchOf: (id: string) => number | undefined,
  staffOf: (id: string) => number,
  staves: ReadonlySet<number>,
  held: ReadonlySet<string>,
): Step[] {
  const steps: Step[] = [];
  for (const e of timemap) {
    const ids = (e.on ?? []).filter((id) => staves.has(staffOf(id)) && !held.has(id.replace(/-rend\d+$/, "")) && pitchOf(id) !== undefined);
    if (!ids.length) continue;
    const pitches = [...new Set(ids.map((id) => pitchOf(id)!))].sort((a, b) => a - b);
    steps.push({ time: e.tstamp, pitches, ids });
  }
  return steps;
}

/** How many notes of a chord have to be heard: a microphone may miss one that others cover. */
export const enough = (count: number, heard: boolean): number => (heard && count > 2 ? Math.ceil((count * 2) / 3) : count);

export interface Score {
  points: number;
  streak: number;
  best: number;
  right: number;
  wrong: number;
  skipped: number;
  quick: number;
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
  const all = s.right + s.wrong + s.skipped;
  return all ? s.right / all : 1;
};

export const stars = (s: Score): number => {
  const a = accuracy(s);
  return a >= 0.95 ? 3 : a >= 0.8 ? 2 : a >= 0.5 ? 1 : 0;
};

export type Outcome = "right" | "part" | "wrong" | "ignored" | "finished";

export class Game {
  steps: readonly Step[];
  at = 0;
  score: Score = { points: 0, streak: 0, best: 0, right: 0, wrong: 0, skipped: 0, quick: 0 };
  private got = new Set<number>();
  private since = 0;

  constructor(steps: readonly Step[]) {
    this.steps = steps;
  }

  get step(): Step | undefined {
    return this.steps[this.at];
  }

  get finished(): boolean {
    return this.at >= this.steps.length;
  }

  /** What is still to be played now. */
  get waiting(): number[] {
    return this.step?.pitches.filter((p) => !this.got.has(p)) ?? [];
  }

  isGot(pitch: number): boolean {
    return this.got.has(pitch);
  }

  /** A key went down. `heard` is by the microphone, which may miss a note of a chord. */
  play(pitch: number, now: number, heard = false): Outcome {
    const step = this.step;
    if (!step) return "ignored";
    if (!step.pitches.includes(pitch)) return this.miss();
    if (this.got.has(pitch)) return "ignored";
    this.got.add(pitch);
    if (this.got.size < enough(step.pitches.length, heard)) return "part";
    this.credit(step, now);
    return this.next(now);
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
    this.since = now;
    return this.finished ? "finished" : "right";
  }

  /** Go on without playing it. */
  skip(now: number): Outcome {
    if (this.finished) return "ignored";
    this.score.skipped++;
    this.score.streak = 0;
    return this.next(now);
  }

  /** Go on from another place; nothing is counted. */
  goTo(index: number, now: number): void {
    this.at = Math.max(0, Math.min(this.steps.length - 1, index));
    this.got.clear();
    this.since = now;
  }

  /** The step at or after a time. */
  indexAt(time: number): number {
    const i = this.steps.findIndex((s) => s.time >= time - 20);
    return i < 0 ? this.steps.length - 1 : i;
  }
}
