import type { AiWorkerStatus, ScoreInfo, ScoreMeta, Staff, TimemapEntry } from "../services/types";

export const state = {
  id: null as string | null,
  meta: null as ScoreMeta | null,
  info: null as ScoreInfo | null,
  transpose: 0,
  zoom: 40,

  // From the last render (one Verovio load, so ids line up across all of these)
  timemap: [] as TimemapEntry[],
  pitches: {} as Record<string, number>,
  noteStaff: {} as Record<string, number>,
  /** Notes that a tie holds on, which aren't struck. */
  held: new Set<string>(),
  /** Each note that is held into another one, by a tie or by a slur over the same pitch, to that note. */
  joins: {} as Record<string, string>,
  graces: new Set<string>(),
  staves: [] as Staff[],
  onTime: new Map<string, number>(),
  offTime: new Map<string, number>(),
  nodes: new Map<string, Element>(),
  measureNo: new Map<string, number>(),
  /** Sorted notes for the falling-notes lane. */
  notes: [] as { on: number; off: number; pitch: number; staff: number }[],

  // Playhead
  active: new Set<string>(),
  activeIdx: -1,
  currentMeasure: null as string | null,
  /** Where the playhead is while a game moves it, in ms. */
  at: null as number | null,
  /** The staves that are played in a game. */
  game: null as ReadonlySet<number> | null,

  // Mix and layout
  muted: new Set<number>(),
  solo: null as number | null,
  /** Volume of a staff in percent; a staff not in here plays at 100. */
  levels: {} as Record<number, number>,
  clefs: {} as Record<number, string>,
  /** The colour of each staff by itself: p1 to p4 for voices or hands, pp for piano under a choir. */
  colour: {} as Record<number, string>,
  /** The colours chosen instead, as #rrggbb. */
  tints: {} as Record<number, string>,

  // Audio
  source: "piano" as "piano" | "file",
  expressive: true,
  aiWorker: null as AiWorkerStatus | null,
  recordingUrl: null as string | null,
  audioReady: false,
  soundfont: false,
  /** Corrections were made which the audio doesn't have yet. */
  audioStale: false,
  pending: null as { resumeAt: number; wasPlaying: boolean } | null,
  renderSeq: 0,
  pageCount: 1,
};

export const levelOf = (n: number): number => state.levels[n] ?? 100;
/** Not muted by M, S or a preset. */
export const switchedOn = (n: number): boolean => (state.solo != null ? n === state.solo : !state.muted.has(n));
export const audibleStaff = (n: number): boolean => switchedOn(n) && levelOf(n) > 0;
/** The staves that light up and fall: what sounds, or what is played in a game. */
export const shownStaff = (n: number): boolean => (state.game ? state.game.has(n) : audibleStaff(n));
const mutedList = (): number[] => state.staves.map((s) => s.n).filter((n) => !audibleStaff(n));

export const mixParams = (extra: { download?: boolean } = {}) => ({
  transpose: state.transpose,
  mute: mutedList(),
  levels: Object.fromEntries(
    state.staves.filter((s) => audibleStaff(s.n) && levelOf(s.n) < 100).map((s) => [s.n, levelOf(s.n)]),
  ) as Record<number, number>,
  expressive: state.expressive,
  ...extra,
});

export const isPianoLabel = (s: Staff): boolean => /pian|pno|keyboard|\b[rl]h\b/i.test(s.label ?? "");

/**
 * Voices get their own colours top to bottom and piano staves under a choir share one.
 * A piano-only score colours its hands like a practice app: right hand violet, left hand amber.
 */
export function assignColours(): void {
  state.colour = {};
  const choir = state.staves.some((s) => s.label && !isPianoLabel(s)) && state.staves.length > 2;
  if (!choir) {
    state.staves.forEach((s, i) => (state.colour[s.n] = i % 2 === 0 ? "p1" : "p2"));
    return;
  }
  let v = 0;
  for (const s of state.staves) state.colour[s.n] = isPianoLabel(s) ? "pp" : `p${(v++ % 4) + 1}`;
}

/** The colour of a staff, for CSS. */
export const colourVar = (n: number): string => state.tints[n] ?? `var(--color-${state.colour[n] ?? "p1"})`;

/** Tenor 1 is T1, as on the sheet's later lines. */
export const initials = (name: string): string =>
  (name.match(/\d+|\p{L}+/gu) ?? []).map((w) => (/^\d/.test(w) ? w : w[0]!.toUpperCase())).join("").slice(0, 4);

export function labelFor(n: number, short = false): string {
  const s = state.staves.find((x) => x.n === n);
  if (!s) return "";
  if (s.name) return short ? `${initials(s.name)} ` : s.name;
  // A two-staff piano score (one "Piano" label, or none) reads as right and left hand.
  const pianoPair = state.staves.length === 2 && state.staves.every((x) => !x.label || isPianoLabel(x));
  if (!short && pianoPair) return n === state.staves[0]?.n ? "Right hand" : "Left hand";
  if (!short) return s.label || `Staff ${n}`;
  if (!s.label || state.staves.length <= 2) return "";
  const l = s.label.replace(/\s*\(.*\)$/, "");
  const hand = /^piano\s+(rh|lh)/i.exec(l);
  return (hand?.[1] ? `Pno ${hand[1].toUpperCase()}` : (l.split(/\s+/)[0] ?? l)) + " ";
}
