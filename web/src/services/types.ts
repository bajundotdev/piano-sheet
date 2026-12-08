// Shapes of the FastAPI responses (see app/main.py and app/engrave.py).

export interface AiWorkerStatus {
  configured: boolean;
  online: boolean;
  url?: string | null;
  gpu?: string | null;
  models?: string[];
  latencyMs?: number | null;
  error?: string | null;
}

export interface Health {
  ok: boolean;
  soundfont: { ready: boolean; file: string };
  omr: boolean;
  expressive?: boolean;
  aiWorker?: AiWorkerStatus;
  formats: string[];
  clefs: string[];
}

export interface Sample {
  file: string;
  name: string;
  format: string;
}

export interface ScoreMeta {
  id: string;
  name: string;
  format: string;
  origin: "sample" | "upload" | "editor" | "omr";
  source: string;
  scan?: string;
  /** The user chose this name, so it wins over the engraved title. */
  renamed?: boolean;
}

/** A row of the Saved menu. */
export interface SavedScore {
  id: string;
  name: string;
  format: string;
  origin: ScoreMeta["origin"];
  scan?: string;
  error?: string;
  /** Guests may see it. */
  shared?: boolean;
  created: string;
  status: "ready" | "reading" | "unread";
}

export interface ScoreInfo {
  title?: string | null;
  composer?: string | null;
  parts?: number;
  key?: string | null;
  time?: string | null;
  measures?: number;
  range?: { low: string; high: string; lowMidi: number; highMidi: number };
  bpm?: number | null;
  /** The tempo as written (a dotted quarter = 54), or the one it is played at when nothing is written. */
  beat?: { unit: "whole" | "half" | "quarter" | "eighth" | "16th" | "32nd"; dots: number; bpm: number; marked: boolean };
  annotations?: string[];
  /** Bars of a scan that don't add up to their meter. */
  checkBars?: { index: number; bar: string; parts: { part: number; got: string; want: string }[] }[];
  /** The reader that read it as handwriting. */
  reader?: string;
  /** What the reader was unsure of, for the admin: bar and part count from 1, index from 0. */
  guesses?: Guess[];
  error?: string;
}

export interface Guess {
  /** The note, once the editor is open; none for a time signature. */
  id: string | null;
  bar: number;
  index: number;
  part: number;
  reason: "meter" | "stem" | "unsure";
  suggest: { type: string; dots: number; fits?: boolean } | null;
}

export interface TimemapEntry {
  tstamp: number;
  qstamp?: number;
  on?: string[];
  off?: string[];
  measureOn?: string;
  tempo?: number;
}

export interface Staff {
  n: number;
  label: string | null;
  /** A name of one's own, instead of the label. */
  name?: string;
  clef: string | null;
}

export interface Rendered {
  pages: string[];
  timemap: TimemapEntry[];
  pitches: Record<string, number>;
  staves: Staff[];
  noteStaff: Record<string, number>;
  /** Notes that a tie holds on. */
  held?: string[];
  /** Notes held into the next one, by a tie or by a slur over the same pitch. */
  joins?: Record<string, string>;
  /** Grace notes. */
  graces?: string[];
  durationMs: number;
}
