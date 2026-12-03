// A note value drawn as SVG, for "♩ = 84": the music font glyphs aren't in every font, and showed as a box once.

export type NoteUnit = "whole" | "half" | "quarter" | "eighth" | "16th" | "32nd";

const FLAGS: Record<NoteUnit, number> = { whole: 0, half: 0, quarter: 0, eighth: 1, "16th": 2, "32nd": 3 };
const SVG = "http://www.w3.org/2000/svg";

/** The drawing of a note value with its dots, in a viewBox 18 high, as SVG markup. */
export function noteMarkup(unit: NoteUnit, dots = 0): string {
  const hollow = unit === "whole" || unit === "half";
  const head = `<ellipse cx="4.2" cy="14.6" rx="3.6" ry="2.5" transform="rotate(-22 4.2 14.6)" ${
    hollow ? `fill="none" stroke="currentColor" stroke-width="1.3"` : `fill="currentColor"`
  }/>`;
  const stem = unit === "whole" ? "" : `<path d="M7.3 13.8V1.2" stroke="currentColor" stroke-width="1.2"/>`;
  const flags = Array.from(
    { length: FLAGS[unit] },
    (_, i) => `<path d="M7.3 ${1.2 + i * 3.2}c.4 2.6 4.2 3.6 3.2 7.6c-.3-2.6-1.6-3.8-3.2-4.3z" fill="currentColor"/>`,
  ).join("");
  const width = 12 + dots * 3;
  const dotted = Array.from({ length: dots }, (_, i) => `<circle cx="${10.8 + i * 3}" cy="14.2" r="1.1" fill="currentColor"/>`).join("");
  return `<svg xmlns="${SVG}" viewBox="0 0 ${width} 18" width="${width * (0.95 / 18)}em" height="0.95em" class="note-sign" aria-hidden="true">${head}${stem}${flags}${dotted}</svg>`;
}

/** What is read out for it: "dotted quarter note". */
export const noteWords = (unit: NoteUnit, dots = 0): string =>
  `${dots === 2 ? "double-dotted " : dots === 1 ? "dotted " : ""}${unit} note`;
