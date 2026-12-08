// What the handwriting reader was unsure of: listed in the Parts tab, drawn in the guess colour, each with its one-click fix.

import { el, h } from "../core/dom";
import { markGuessed } from "./colours";
import { state } from "../core/state";
import type { Guess } from "../services/types";

export type { Guess };

/** What the editor does for a guess; set once it exists. */
interface Actions {
  /** Note ids exist only while the editor is open. */
  editing: () => boolean;
  select: (id: string) => void;
  makeType: (id: string, type: string) => void;
  setMeter: (g: Guess) => void;
}

let act: Actions | null = null;
let shown: Guess | null = null;

export const initGuesses = (a: Actions): void => {
  act = a;
};

const ORDER = { meter: 0, stem: 1, unsure: 2 } as const;

/** The time signature first, then missing stems, then doubtful notes; each by bar. */
export const sortGuesses = (list: Guess[]): Guess[] => [...list].sort((a, b) => ORDER[a.reason] - ORDER[b.reason] || a.bar - b.bar);

/** "a quarter", "an eighth". */
export const aType = (type: string): string => `${/^[aeiou]/.test(type) ? "an" : "a"} ${type}`;

export function describeGuess(g: Guess): string {
  if (g.reason === "meter") return "The time signature may be misread. Check it.";
  if (g.reason === "stem")
    return g.suggest && g.suggest.fits !== false
      ? `Bar ${g.bar}: no stem. ${aType(g.suggest.type).replace(/^./, (c) => c.toUpperCase())} fills the bar.`
      : `Bar ${g.bar}: no stem. Nothing fills the bar, so it's a quarter for now.`;
  return `Bar ${g.bar}: the reader wasn't sure of this note.`;
}

const same = (a: Guess, b: Guess): boolean => a.reason === b.reason && a.index === b.index && a.id === b.id;

/** Choose a note by its id, or a bar by its index. */
function reveal(g: Guess): void {
  const node = g.id ? el.score.querySelector(`[data-id="${CSS.escape(g.id)}"]`) : el.score.querySelectorAll("g.measure")[g.index];
  node?.scrollIntoView({ block: "center" });
}

function pick(g: Guess): void {
  shown = g;
  reveal(g);
  if (g.id && act?.editing()) act.select(g.id);
  showGuesses();
}

/** The button of the chosen guess: only where it can be applied. */
function buttonFor(g: Guess): { label: string; run: () => void } | null {
  if (!act?.editing()) return null;
  if (g.reason === "meter") return { label: "Set time signature", run: () => act?.setMeter(g) };
  if (g.reason === "stem" && g.id && g.suggest) {
    const { id, suggest } = g;
    return { label: `Make it ${aType(suggest.type)}`, run: () => act?.makeType(id, suggest.type) };
  }
  return null;
}

export function showGuesses(): void {
  const list = sortGuesses(state.info?.guesses ?? []);
  el.guessBox.hidden = list.length === 0;
  el.guessLabel.textContent = list.length === 1 ? "Check 1 guess" : `Check ${list.length} guesses`;
  const now = shown ? list.find((g) => same(g, shown!)) ?? null : null;
  shown = now;
  markGuessed(list.flatMap((g) => (g.id ? [g.id] : [])));
  el.guessList.replaceChildren(
    ...list.map((g) => {
      const b = h("button", { type: "button", class: "chip guess-chip", title: describeGuess(g) }, g.reason === "meter" ? "Time signature" : `Bar ${g.bar}`);
      b.setAttribute("aria-label", describeGuess(g));
      b.setAttribute("aria-pressed", String(now === g));
      b.addEventListener("click", () => pick(g));
      return h("li", {}, b);
    }),
  );
  el.guessNote.hidden = !now;
  el.guessNote.textContent = now ? describeGuess(now) : "";
  const button = now ? buttonFor(now) : null;
  el.guessAct.hidden = !button;
  el.guessAct.textContent = button?.label ?? "";
  el.guessAct.onclick = button ? button.run : null;
}
