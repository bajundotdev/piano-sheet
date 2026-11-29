import type { AiWorkerStatus, PartColour, ScoreInfo, ScoreMeta, Staff, TimemapEntry } from "./types";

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

  // Mix and layout
  muted: new Set<number>(),
  solo: null as number | null,
  clefs: {} as Record<number, string>,
  colour: {} as Record<number, PartColour>,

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

export const audibleStaff = (n: number): boolean => (state.solo != null ? n === state.solo : !state.muted.has(n));
export const mutedList = (): number[] => state.staves.map((s) => s.n).filter((n) => !audibleStaff(n));

export const mixParams = (extra: { download?: boolean } = {}) => ({
  transpose: state.transpose,
  mute: mutedList(),
  expressive: state.expressive,
  ...extra,
});

/** Query string for audio/MIDI: transpose, current mute set, and expressive mode. */
export function mixQuery(extra: Record<string, string> = {}): string {
  const p = new URLSearchParams();
  if (state.transpose) p.set("transpose", String(state.transpose));
  const muted = mutedList();
  if (muted.length) p.set("mute", muted.join(","));
  if (!state.expressive) p.set("expressive", "false");
  for (const [k, v] of Object.entries(extra)) p.set(k, v);
  const s = p.toString();
  return s ? `?${s}` : "";
}

export const isPianoLabel = (s: Staff): boolean => /pian|pno|keyboard|\b[rl]h\b/i.test(s.label ?? "");

/**
 * Voices get their own colours top to bottom and piano staves under a choir share one.
 * A piano-only score colours its hands like a practice app: right hand violet, left hand amber.
 */
export function assignColours(): void {
  state.colour = {};
  const choir = state.staves.some((s) => s.label && !isPianoLabel(s)) && state.staves.length > 2;
  if (!choir) {
    state.staves.forEach((s, i) => (state.colour[s.n] = i % 2 === 0 ? "c1" : "c2"));
    return;
  }
  let v = 0;
  for (const s of state.staves) state.colour[s.n] = isPianoLabel(s) ? "cp" : (`c${(v++ % 4) + 1}` as PartColour);
}

export const colourVar = (n: number): string => {
  const c = state.colour[n] ?? "c1";
  return `var(--color-${c === "cp" ? "pp" : c.replace("c", "p")})`;
};

export function labelFor(n: number, short = false): string {
  const s = state.staves.find((x) => x.n === n);
  if (!s) return "";
  // A two-staff piano score (one "Piano" label, or none) reads as right and left hand.
  const pianoPair = state.staves.length === 2 && state.staves.every((x) => !x.label || isPianoLabel(x));
  if (!short && pianoPair) return n === state.staves[0]?.n ? "Right hand" : "Left hand";
  if (!short) return s.label || `Staff ${n}`;
  if (!s.label || state.staves.length <= 2) return "";
  const l = s.label.replace(/\s*\(.*\)$/, "");
  const hand = /^piano\s+(rh|lh)/i.exec(l);
  return (hand?.[1] ? `Pno ${hand[1].toUpperCase()}` : (l.split(/\s+/)[0] ?? l)) + " ";
}
