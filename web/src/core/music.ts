// Pitch names, keys and clefs: pure helpers with no DOM.

const NOTE_NAMES = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"] as const;
const LETTERS = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"] as const;

export const pc = (midi: number): number => ((midi % 12) + 12) % 12;
export const octave = (midi: number): number => Math.floor(midi / 12) - 1;
export const noteName = (midi: number): string => `${NOTE_NAMES[pc(midi)]}${octave(midi)}`;
/** Key-cap label: letter for white keys, sharp name for black keys. */
export const keyLetter = (midi: number): string => LETTERS[pc(midi)] ?? "";
export const midiHz = (midi: number): number => 440 * 2 ** ((midi - 69) / 12);
export const isBlack = (midi: number): boolean => [1, 3, 6, 8, 10].includes(pc(midi));

export const CLEF_NAMES: Record<string, string> = {
  treble: "Treble",
  treble8vb: "Treble 8vb",
  soprano: "Soprano (C1)",
  mezzo: "Mezzo (C2)",
  alto: "Alto (C3)",
  tenor: "Tenor (C4)",
  baritone: "Baritone (C5)",
  bass: "Bass",
};

const TONIC_PC: Record<string, number> = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
const MAJOR_KEYS = ["C", "D♭", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"];
const MINOR_KEYS = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "G♯", "A", "B♭", "B"];

export interface Key {
  pc: number;
  mode: "major" | "minor";
}

export function parseKey(text: string | null | undefined): Key | null {
  const m = /^([A-G])([♯#♭b-]?)\s+(major|minor)/.exec(text ?? "");
  if (!m?.[1] || !m[3]) return null;
  const shift = m[2] === "♯" || m[2] === "#" ? 1 : m[2] ? -1 : 0;
  return { pc: ((TONIC_PC[m[1]] ?? 0) + shift + 12) % 12, mode: m[3] as Key["mode"] };
}

export const keyName = (k: Key, pcValue: number): string =>
  `${(k.mode === "major" ? MAJOR_KEYS : MINOR_KEYS)[pc(pcValue)]} ${k.mode}`;

export function keyAfterTranspose(text: string, semitones: number): string {
  const k = parseKey(text);
  return k && semitones ? keyName(k, k.pc + semitones) : text;
}

/** Each key of the same mode, with the transpose (−5..+6) that reaches it from the original. */
export function keyChoices(k: Key): { label: string; shift: number; pc: number }[] {
  return Array.from({ length: 12 }, (_, p) => {
    let shift = (p - k.pc + 12) % 12;
    if (shift > 6) shift -= 12;
    return { label: keyName(k, p) + (p === k.pc ? " (original)" : ""), shift, pc: p };
  });
}

export const NEW_ABC = `X:1
T:New tune
M:4/4
L:1/8
Q:1/4=96
K:C
V:RH clef=treble name="Piano"
V:LH clef=bass
[V:RH] C2 E2 G2 c2 | B2 G2 A4 | F2 A2 G2 E2 | D8 |]
[V:LH] C,4 G,,4 | E,4 F,4 | D,4 C,4 | G,,8 |]
`;
