// The first page: ways to open something.

import { isAdmin } from "../core/access";
import { el, h } from "../core/dom";
import { route } from "../core/router";
import { newTune, openFile, openSample, samples } from "../services/open";

const greeting = (hour: number): string => (hour < 5 ? "Still up" : hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening");

function takeFiles(input: HTMLInputElement, handwritten = false): void {
  input.addEventListener("change", () => {
    const f = input.files?.[0];
    input.value = "";
    if (f) void openFile(f, handwritten);
  });
}

/** A file dropped anywhere is opened. */
function initDrop(): void {
  let depth = 0;
  const hasFiles = (e: DragEvent) => Boolean(e.dataTransfer?.types.includes("Files"));
  const mark = (on: boolean) => {
    el.frame.classList.toggle("drop-target", on && route.get().screen !== "home");
    el.drop.classList.toggle("over", on);
  };
  addEventListener("dragenter", (e) => {
    if (!hasFiles(e)) return;
    depth++;
    mark(true);
  });
  addEventListener("dragover", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
  });
  addEventListener("dragleave", (e) => {
    if (hasFiles(e) && --depth <= 0) {
      depth = 0;
      mark(false);
    }
  });
  addEventListener("drop", (e) => {
    depth = 0;
    mark(false);
    if (!hasFiles(e)) return;
    e.preventDefault();
    const f = e.dataTransfer?.files[0];
    if (f) void openFile(f);
  });
}

const short = (name: string): string => name.replace(/\s*\(.*\)$/, "");

async function listSamples(): Promise<void> {
  el.sampleList.replaceChildren(
    ...(await samples()).map((s) => {
      const b = h("button", { type: "button", class: "menu-item flex-col items-start gap-0" },
        h("span", { class: "font-semibold" }, short(s.name)),
        h("span", { class: "text-xs text-ink-soft" }, /\((.*)\)/.exec(s.name)?.[1] ?? s.format.toUpperCase()));
      b.addEventListener("click", () => void openSample(s.file));
      return b;
    }),
  );
}

export function initHome(tuneWritten: () => void): void {
  route.watch((r) => {
    if (r.screen === "home") el.homeTitle.textContent = `${greeting(new Date().getHours())}. What shall we play?`;
  });
  if (isAdmin()) {
    takeFiles(el.file);
    takeFiles(el.photo);
    takeFiles(el.handwritten, true);
    initDrop();
    el.newAbc.addEventListener("click", async () => {
      if (await newTune()) tuneWritten();
    });
  }
  void listSamples().catch(() => undefined);
}
