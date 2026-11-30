// Typed element lookups. A missing id is a build bug, so fail loudly at start-up.

function byId<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing #${id} in index.html`);
  return node as T;
}

export const el = {
  top: byId<HTMLDivElement>("top"),
  resetVolumes: byId<HTMLButtonElement>("reset-volumes"),
  scans: byId<HTMLUListElement>("scans"),
  title: byId<HTMLHeadingElement>("title"),
  facts: byId<HTMLParagraphElement>("facts"),
  status: byId<HTMLParagraphElement>("status"),
  file: byId<HTMLInputElement>("file"),
  newAbc: byId<HTMLButtonElement>("new-abc"),
  sampleList: byId<HTMLDivElement>("sample-list"),
  emptySamples: byId<HTMLDivElement>("empty-samples"),
  savedMenu: byId<HTMLDivElement>("menu-saved"),
  savedSearch: byId<HTMLInputElement>("saved-search"),
  savedNote: byId<HTMLParagraphElement>("saved-note"),
  savedList: byId<HTMLDivElement>("saved-list"),
  emptySaved: byId<HTMLDivElement>("empty-saved"),
  emptySavedBox: byId<HTMLDivElement>("empty-saved-box"),
  exportBtn: byId<HTMLButtonElement>("export-btn"),
  exportList: byId<HTMLDivElement>("export-list"),
  themeBtn: byId<HTMLButtonElement>("theme-btn"),
  sidebarBtn: byId<HTMLButtonElement>("sidebar-btn"),
  sidebar: byId<HTMLElement>("sidebar"),
  printed: byId<HTMLElement>("printed"),
  printedLabel: byId<HTMLParagraphElement>("printed-label"),
  printedAll: byId<HTMLButtonElement>("printed-all"),
  printedOut: byId<HTMLButtonElement>("printed-out"),
  printedIn: byId<HTMLButtonElement>("printed-in"),
  printedView: byId<HTMLDivElement>("printed-view"),
  printedPage: byId<HTMLDivElement>("printed-page"),
  printedImg: byId<HTMLImageElement>("printed-img"),
  printedBand: byId<HTMLDivElement>("printed-band"),
  tabs: byId<HTMLDivElement>("tabs"),
  tabAbc: byId<HTMLButtonElement>("tab-abc"),

  desk: byId<HTMLElement>("desk"),
  score: byId<HTMLDivElement>("score"),
  empty: byId<HTMLDivElement>("empty"),
  zoomIn: byId<HTMLButtonElement>("zoom-in"),
  zoomOut: byId<HTMLButtonElement>("zoom-out"),
  follow: byId<HTMLInputElement>("follow"),
  band: byId<HTMLInputElement>("band"),

  checkBox: byId<HTMLDivElement>("check-box"),
  checkLabel: byId<HTMLParagraphElement>("check-label"),
  checkBars: byId<HTMLUListElement>("check-bars"),
  partsEmpty: byId<HTMLParagraphElement>("parts-empty"),
  partsTools: byId<HTMLDivElement>("parts-tools"),
  parts: byId<HTMLUListElement>("parts"),
  partPresets: byId<HTMLDivElement>("part-presets"),
  clefLayoutField: byId<HTMLLabelElement>("clef-layout-field"),
  clefLayout: byId<HTMLSelectElement>("clef-layout"),

  tDown: byId<HTMLButtonElement>("t-down"),
  tUp: byId<HTMLButtonElement>("t-up"),
  tVal: byId<HTMLOutputElement>("t-val"),
  keyField: byId<HTMLLabelElement>("key-field"),
  keyTarget: byId<HTMLSelectElement>("key-target"),
  zoom: byId<HTMLInputElement>("zoom"),
  zoomVal: byId<HTMLOutputElement>("zoom-val"),

  tunerStaff: byId<HTMLSelectElement>("tuner-staff"),
  tuner: byId<HTMLDivElement>("tuner"),
  tunerTarget: byId<HTMLParagraphElement>("tuner-target"),
  tunerTargetHz: byId<HTMLParagraphElement>("tuner-target-hz"),
  tunerYou: byId<HTMLParagraphElement>("tuner-you"),
  tunerCents: byId<HTMLParagraphElement>("tuner-cents"),
  tunerNeedle: byId<HTMLSpanElement>("tuner-needle"),
  mic: byId<HTMLButtonElement>("mic"),

  sourceLabel: byId<HTMLParagraphElement>("source-label"),
  expressive: byId<HTMLInputElement>("expressive"),
  aiDot: byId<HTMLSpanElement>("ai-dot"),
  aiBadge: byId<HTMLParagraphElement>("ai-badge"),
  aiDetail: byId<HTMLParagraphElement>("ai-detail"),
  aiRefresh: byId<HTMLButtonElement>("ai-refresh"),
  annotationsBox: byId<HTMLDivElement>("annotations-box"),
  annotationsLabel: byId<HTMLParagraphElement>("annotations-label"),
  annotations: byId<HTMLUListElement>("annotations"),
  recording: byId<HTMLInputElement>("recording"),
  sourcePiano: byId<HTMLButtonElement>("source-piano"),
  editor: byId<HTMLTextAreaElement>("editor"),

  dock: byId<HTMLElement>("dock"),
  play: byId<HTMLButtonElement>("play"),
  restart: byId<HTMLButtonElement>("restart"),
  editBtn: byId<HTMLButtonElement>("edit-btn"),
  editBar: byId<HTMLDivElement>("edit-bar"),
  loopBtn: byId<HTMLButtonElement>("loop-btn"),
  loopMenu: byId<HTMLDivElement>("menu-loop"),
  loopOn: byId<HTMLInputElement>("loop-on"),
  loopFrom: byId<HTMLInputElement>("loop-from"),
  loopTo: byId<HTMLInputElement>("loop-to"),
  loopFromHere: byId<HTMLButtonElement>("loop-from-here"),
  loopToHere: byId<HTMLButtonElement>("loop-to-here"),
  loopChoose: byId<HTMLButtonElement>("loop-choose"),
  scrubLoop: byId<HTMLSpanElement>("scrub-loop"),
  clock: byId<HTMLSpanElement>("clock"),
  scrub: byId<HTMLInputElement>("scrub"),
  tempoDown: byId<HTMLButtonElement>("tempo-down"),
  tempoUp: byId<HTMLButtonElement>("tempo-up"),
  tempoVal: byId<HTMLOutputElement>("tempo-val"),
  keysBtn: byId<HTMLButtonElement>("keys-btn"),
  keyboard: byId<HTMLDivElement>("keyboard"),
  keysGrip: byId<HTMLDivElement>("keys-grip"),
  keysPan: byId<HTMLDivElement>("keys-pan"),
  keysThumb: byId<HTMLSpanElement>("keys-thumb"),
  keysScroll: byId<HTMLDivElement>("keys-scroll"),
  keysStage: byId<HTMLDivElement>("keys-stage"),
  keyHeight: byId<HTMLInputElement>("key-height"),
  keyHeightVal: byId<HTMLOutputElement>("key-height-val"),
  keyCount: byId<HTMLInputElement>("key-count"),
  keysFewer: byId<HTMLButtonElement>("keys-fewer"),
  keysMore: byId<HTMLButtonElement>("keys-more"),
  keyPresets: byId<HTMLDivElement>("key-presets"),
  keysFinger: byId<HTMLButtonElement>("keys-finger"),
  keysReset: byId<HTMLButtonElement>("keys-reset"),
  falling: byId<HTMLCanvasElement>("falling"),
  measureLabel: byId<HTMLSpanElement>("measure-label"),
  now: byId<HTMLSpanElement>("now"),
  keys: byId<HTMLDivElement>("keys"),
  audio: byId<HTMLAudioElement>("audio"),
};

export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Partial<HTMLElementTagNameMap[K]> & { class?: string } = {},
  ...children: (Node | string)[]
): HTMLElementTagNameMap[K] {
  const { class: cls, ...rest } = props;
  const node = Object.assign(document.createElement(tag), rest);
  if (cls) node.className = cls;
  node.append(...children);
  return node;
}

export type StatusKind = "" | "busy" | "error" | "ok";

export function setStatus(msg: string, kind: StatusKind = ""): void {
  el.status.textContent = msg;
  el.status.className = `hidden max-w-xs truncate rounded-full px-3 py-1 text-xs font-semibold sm:block ${kind ? `status-${kind}` : "text-ink-soft"}`;
  el.status.hidden = !msg;
  el.status.title = msg;
}

export const statusIs = (kind: StatusKind, text?: string): boolean =>
  el.status.classList.contains(`status-${kind}`) && (text === undefined || (el.status.textContent ?? "").includes(text));
