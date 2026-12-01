// Every saved score, with its first page.

import { isAdmin } from "../core/access";
import { confirm, askText } from "../core/dialogs";
import { el, h, setStatus } from "../core/dom";
import { icon } from "../core/icons";
import { KINDS, SORTS, query, type Kind, type Sort } from "../core/library-query";
import { openMenu } from "../core/menus";
import { go, route } from "../core/router";
import { store } from "../core/store";
import { state } from "../core/state";
import { library, opened, refreshLibrary, removeScore, renameScore, shareScore, thumbUrl } from "../services/library";
import { openSaved } from "../services/open";
import type { SavedScore } from "../services/types";

const FORMATS: Record<string, string> = { musicxml: "MusicXML", mxl: "MusicXML", abc: "ABC", mei: "MEI", humdrum: "Humdrum" };
const when = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
let layout: "grid" | "list" = store.get("projects") === "list" ? "list" : "grid";
let find = "";

function describe(r: SavedScore): string {
  if (r.status === "reading") return "Being read now";
  if (r.status === "unread") return r.error ? "Couldn't be read. Open it to try again." : "Not read yet. Open it to read it.";
  if (!isAdmin()) return when.format(new Date(r.created));
  const kind = r.scan ? `Scan (${r.scan.split(".").pop()?.toUpperCase() ?? ""})` : FORMATS[r.format] ?? r.format;
  return `${kind}, ${when.format(new Date(r.created))}${r.shared === false ? ", hidden from guests" : ""}`;
}

async function attempt(task: Promise<void>, failed: string): Promise<boolean> {
  try {
    await task;
    return true;
  } catch (e) {
    setStatus(`${failed}: ${(e as Error).message}`, "error");
    return false;
  }
}

async function rename(r: SavedScore): Promise<void> {
  const name = await askText("Rename", `New name for ${r.name}`, r.name, "Rename");
  if (name) await attempt(renameScore(r.id, name), "It couldn't be renamed");
}

async function remove(r: SavedScore): Promise<void> {
  const sure = await confirm(`Delete ${r.name}?`, r.scan ? "The score and its uploaded file are deleted. This can't be undone." : "This can't be undone.", "Delete");
  if (!sure || !(await attempt(removeScore(r.id), "It couldn't be deleted"))) return;
  if (state.id === r.id) location.reload(); // it was open; start clean
}

async function share(r: SavedScore): Promise<void> {
  if (!(await attempt(shareScore(r.id, r.shared === false), "That couldn't be changed"))) return;
  setStatus(r.shared === false ? `Guests can now play ${r.name}.` : `Guests no longer see ${r.name}.`, "ok");
}

function menuFor(r: SavedScore): HTMLElement {
  document.getElementById("menu-project")?.remove();
  const item = (name: string, label: string, act: () => void) => {
    const b = h("button", { type: "button", class: "menu-item" }, icon(name), label);
    b.addEventListener("click", act);
    return b;
  };
  const menu = h("div", { class: "menu", id: "menu-project", popover: "auto" }, item("pencil", "Rename…", () => void rename(r)));
  if (r.status === "ready") menu.append(item("people", r.shared === false ? "Show to guests" : "Hide from guests", () => void share(r)));
  if (r.status !== "reading") menu.append(item("bin", "Delete…", () => void remove(r)));
  menu.addEventListener("toggle", (e) => (e as ToggleEvent).newState === "closed" && setTimeout(() => menu.remove()));
  document.body.append(menu);
  return menu;
}

function card(r: SavedScore): HTMLElement {
  const pic = h("span", { class: "project-pic" });
  if (r.status === "ready") {
    const img = h("img", { src: thumbUrl(r), alt: "", loading: "lazy", decoding: "async" });
    img.addEventListener("error", () => img.replaceWith(icon("doc")));
    pic.append(img);
  } else pic.append(icon(r.status === "reading" ? "refresh" : "camera"));
  const about = h("span", { class: "project-about" }, describe(r));
  if (r.status === "unread") about.dataset.bad = "";
  const open = h("button", { type: "button", class: "project-open", title: r.error ?? r.name, disabled: r.status === "reading" },
    pic, h("span", { class: "project-text grid gap-0.5 min-w-0" }, h("span", { class: "project-name" }, r.name), about));
  open.addEventListener("click", () => void openSaved(r));
  if (!isAdmin()) return h("li", { class: "project" }, open);
  const more = h("button", { type: "button", class: "ghost-btn project-more", title: "More" }, icon("dots"));
  more.setAttribute("aria-label", `More for ${r.name}`);
  more.setAttribute("aria-haspopup", "menu");
  more.addEventListener("click", () => openMenu(menuFor(r), more));
  return h("li", { class: "project" }, open, more);
}

function draw(): void {
  if (route.get().screen !== "projects") return;
  const { rows, loading, problem } = library.get();
  const found = query(rows, { find, kind: el.kind.value as Kind, sort: el.sort.value as Sort }, opened.get());
  el.cards.dataset.as = layout;
  el.cards.replaceChildren(...found.map(card));
  el.asGrid.setAttribute("aria-pressed", String(layout === "grid"));
  el.asList.setAttribute("aria-pressed", String(layout === "list"));
  el.projectsCount.textContent = found.length === rows.length ? `${rows.length} ${isAdmin() ? "project" : "piece"}${rows.length === 1 ? "" : "s"}` : `${found.length} of ${rows.length}`;
  const nothing = problem || (loading ? "Looking for your scores…" : rows.length ? "Nothing matches." : isAdmin() ? "What you open is kept here, so you can open it again." : "There is no music here yet. Try one of the samples on the first page.");
  el.projectsEmpty.textContent = nothing;
  el.projectsEmpty.hidden = found.length > 0 && !problem;
}

function choose(as: typeof layout): void {
  layout = as;
  store.set("projects", as);
  draw();
}

const options = (list: Record<string, string>) => Object.entries(list).map(([value, text]) => new Option(text, value));

export function initProjects(): void {
  el.kind.append(...options(KINDS));
  el.sort.append(...options(SORTS));
  const sort = store.get("projects-sort");
  if (sort && sort in SORTS) el.sort.value = sort;
  el.kind.addEventListener("change", draw);
  el.sort.addEventListener("change", () => {
    store.set("projects-sort", el.sort.value);
    draw();
  });
  el.asGrid.addEventListener("click", () => choose("grid"));
  el.asList.addEventListener("click", () => choose("list"));
  el.find.addEventListener("input", () => {
    find = el.find.value;
    go({ screen: "projects", find }, { replace: true });
    draw();
  });
  library.watch(draw);
  opened.watch(draw);
  route.watch((r) => {
    if (r.screen !== "projects") return;
    find = r.find;
    if (document.activeElement !== el.find) el.find.value = find;
    draw();
    if (!find) void refreshLibrary();
  });
}

export function searchProjects(): void {
  if (route.get().screen !== "projects") go({ screen: "projects", find: "" });
  el.find.focus();
  el.find.select();
}
