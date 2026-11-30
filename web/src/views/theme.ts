// Light or dark: the system's until one is chosen.

import { event } from "../core/signal";
import { store } from "../core/store";

export const themeChanged = event();

function apply(next: "light" | "dark"): void {
  document.documentElement.dataset.theme = next;
  themeChanged.emit();
}

/** The other one. */
export function setTheme(): void {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  store.set("theme", next);
  apply(next);
}

export function initTheme(): void {
  const scheme = matchMedia("(prefers-color-scheme: dark)");
  scheme.addEventListener("change", () => {
    const saved = store.get("theme");
    if (saved !== "dark" && saved !== "light") apply(scheme.matches ? "dark" : "light");
  });
}
