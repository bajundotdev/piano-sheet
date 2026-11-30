// Typed element lookups. A missing id is a build bug, so fail loudly at start-up.

function byId<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing #${id} in index.html`);
  return node as T;
}

export const el = {
  frame: byId<HTMLDivElement>("screens"),
  rail: byId<HTMLElement>("rail"),
  railScrim: byId<HTMLDivElement>("rail-scrim"),
  railClose: byId<HTMLButtonElement>("rail-close"),
  railNew: byId<HTMLAnchorElement>("rail-new"),
  railSearch: byId<HTMLButtonElement>("rail-search"),
  railKeys: byId<HTMLButtonElement>("rail-keys"),
  railDot: byId<HTMLSpanElement>("rail-dot"),
  railEngine: byId<HTMLDivElement>("rail-engine"),
  railEngineText: byId<HTMLSpanElement>("rail-engine-text"),
  recents: byId<HTMLUListElement>("recents"),
  recentsBox: byId<HTMLDivElement>("recents-box"),

  homeTitle: byId<HTMLHeadingElement>("home-title"),
  drop: byId<HTMLLabelElement>("drop"),
  file: byId<HTMLInputElement>("file"),
  photo: byId<HTMLInputElement>("photo"),
  newAbc: byId<HTMLButtonElement>("new-abc"),
  sampleList: byId<HTMLDivElement>("sample-list"),

  find: byId<HTMLInputElement>("find"),
  kind: byId<HTMLSelectElement>("kind"),
  sort: byId<HTMLSelectElement>("sort"),
  asGrid: byId<HTMLButtonElement>("as-grid"),
  asList: byId<HTMLButtonElement>("as-list"),
  cards: byId<HTMLUListElement>("cards"),
  projectsCount: byId<HTMLParagraphElement>("projects-count"),
  projectsEmpty: byId<HTMLParagraphElement>("projects-empty"),

  viewBtn: byId<HTMLButtonElement>("view-btn"),
  editHistory: byId<HTMLDivElement>("edit-history"),
  editNote: byId<HTMLParagraphElement>("edit-note"),
  mixerBtn: byId<HTMLButtonElement>("mixer-btn"),
  keyText: byId<HTMLSpanElement>("key-text"),
  sidebarClose: byId<HTMLButtonElement>("sidebar-close"),
  fullBtn: byId<HTMLButtonElement>("full-btn"),
  strip: byId<HTMLDivElement>("strip"),

  resetColours: byId<HTMLButtonElement>("reset-colours"),
  resetVolumes: byId<HTMLButtonElement>("reset-volumes"),
  scans: byId<HTMLUListElement>("scans"),
  title: byId<HTMLHeadingElement>("title"),
  facts: byId<HTMLParagraphElement>("facts"),
  status: byId<HTMLParagraphElement>("status"),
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

  paperSpace: byId<HTMLDivElement>("paper-space"),
  game: byId<HTMLElement>("game"),
  gameBtn: byId<HTMLButtonElement>("game-btn"),
  onlyBtn: byId<HTMLButtonElement>("only-btn"),
  onlyPlay: byId<HTMLButtonElement>("only-play"),
  menuOnly: byId<HTMLButtonElement>("menu-only"),
  desk: byId<HTMLElement>("desk"),
  score: byId<HTMLDivElement>("score"),
  zoomIn: byId<HTMLButtonElement>("zoom-in"),
  zoomOut: byId<HTMLButtonElement>("zoom-out"),
  barForm: byId<HTMLFormElement>("bar-form"),
  barFind: byId<HTMLInputElement>("bar-find"),
  barTotal: byId<HTMLSpanElement>("bar-total"),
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

let fade: ReturnType<typeof setTimeout> | undefined;

export function setStatus(msg: string, kind: StatusKind = ""): void {
  clearTimeout(fade);
  el.status.textContent = msg;
  el.status.className = `status ${kind ? `status-${kind}` : ""}`;
  el.status.hidden = !msg;
  el.status.title = msg;
  // Good news leaves by itself, an error after there was time to read it
  if (msg && kind !== "busy") fade = setTimeout(() => setStatus(""), kind === "error" ? 9000 : 3500);
}

export const statusIs = (kind: StatusKind, text?: string): boolean =>
  el.status.classList.contains(`status-${kind}`) && (text === undefined || (el.status.textContent ?? "").includes(text));
