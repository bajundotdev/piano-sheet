// Every shortcut, listed from the commands themselves.

import { allCommands, keyLabel } from "../core/commands";
import { h } from "../core/dom";

export function showHelp(): void {
  document.querySelector(".help")?.remove();
  const table = h("div", { class: "keys-table" });
  const groups = new Map<string, HTMLElement[]>();
  for (const c of allCommands()) {
    const keys = c.hint ?? c.keys?.slice(0, 1).map(keyLabel).join("");
    if (!keys) continue;
    const row = h("div", { class: "keys-row" }, h("span", {}, c.title), h("kbd", {}, keys));
    groups.set(c.group, [...(groups.get(c.group) ?? []), row]);
  }
  for (const [name, rows] of groups) table.append(h("p", { class: "keys-group" }, name), ...rows);
  const close = h("button", { type: "button", class: "btn", autofocus: true }, "Close");
  const box = h("dialog", { class: "dialog help" }, h("h2", { class: "dialog-title" }, "Shortcuts"), table, h("div", { class: "dialog-buttons" }, close));
  box.style.width = "min(46rem, calc(100vw - 2rem))";
  box.setAttribute("aria-label", "Shortcuts");
  close.addEventListener("click", () => box.close());
  box.addEventListener("click", (e) => e.target === box && box.close());
  box.addEventListener("close", () => box.remove());
  document.body.append(box);
  box.showModal();
}
