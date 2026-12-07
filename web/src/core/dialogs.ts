// Questions asked in a dialog, answered as a promise.

import { h } from "./dom";

function ask<T>(title: string, build: (done: (value: T) => void) => Node[], cancelled: T): Promise<T> {
  return new Promise((resolve) => {
    const box = h("dialog", { class: "dialog" });
    let answer = cancelled;
    const done = (value: T) => {
      answer = value;
      box.close();
    };
    box.append(h("h2", { class: "dialog-title" }, title), ...build(done));
    box.setAttribute("aria-label", title);
    box.addEventListener("close", () => {
      box.remove();
      resolve(answer);
    });
    box.addEventListener("click", (e) => e.target === box && box.close());
    document.body.append(box);
    box.showModal();
  });
}

const buttons = (...list: HTMLButtonElement[]) => h("div", { class: "dialog-buttons" }, ...list);

function cancelButton<T>(done: (v: T) => void, value: T): HTMLButtonElement {
  const b = h("button", { type: "button", class: "btn" }, "Cancel");
  b.addEventListener("click", () => done(value));
  return b;
}

/** A text, or null if it was cancelled or left as it was. */
export function askText(title: string, label: string, value: string, action: string): Promise<string | null> {
  return ask<string | null>(title, (done) => {
    const input = h("input", { type: "text", class: "input", value, maxLength: 120, required: true, autofocus: true });
    input.setAttribute("aria-label", label);
    const form = h("form", { class: "grid gap-4" }, input, buttons(cancelButton(done, null), h("button", { type: "submit", class: "btn btn-primary" }, action)));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const text = input.value.trim();
      done(text && text !== value ? text : null);
    });
    requestAnimationFrame(() => input.select());
    return [form];
  }, null);
}

export function confirm(title: string, text: string, action: string): Promise<boolean> {
  return ask<boolean>(title, (done) => {
    const yes = h("button", { type: "button", class: "btn btn-danger" }, action);
    yes.addEventListener("click", () => done(true));
    return [h("p", { class: "text-sm text-ink-soft" }, text), buttons(cancelButton(done, false), yes)];
  }, false);
}

const BEATS = ["whole", "half", "quarter", "eighth", "16th", "32nd"];

/** A time signature, or null if it was cancelled. `bar` counts from 1. */
export function askMeter(bar: number): Promise<{ beats: number; beatType: number } | null> {
  return ask<{ beats: number; beatType: number } | null>("Time signature", (done) => {
    const beats = h("input", { type: "number", class: "input", min: "1", max: "32", step: "1", value: "4", required: true, autofocus: true });
    beats.setAttribute("aria-label", "Beats");
    const beat = h("select", { class: "select" }, ...BEATS.map((name, i) => h("option", { value: String(2 ** i), selected: i === 2 }, name)));
    beat.setAttribute("aria-label", "Beat");
    const field = (label: string, input: HTMLElement) => h("label", { class: "block space-y-1.5" }, h("span", { class: "field-label" }, label), input);
    const form = h(
      "form", { class: "grid gap-4" },
      field("Beats", beats), field("Beat", beat), h("p", { class: "text-sm text-ink-soft" }, `From bar ${bar} on.`),
      buttons(cancelButton(done, null), h("button", { type: "submit", class: "btn btn-primary" }, "Set time signature")),
    );
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      done({ beats: Number(beats.value), beatType: Number(beat.value) });
    });
    return [form];
  }, null);
}
