// Sheet Piano UI: engraved score + synced grand-piano playback, parts mixer, note audition, sing-along tuner.
const $ = (id) => document.getElementById(id);
const el = {
  title: $("title"), subtitle: $("subtitle"), facts: $("facts"), status: $("status"),
  file: $("file"), drop: $("drop"), sample: $("sample"), newAbc: $("new-abc"), emptySamples: $("empty-samples"),
  partsSection: $("parts-section"), parts: $("parts"), partPresets: $("part-presets"),
  clefLayoutField: $("clef-layout-field"), clefLayout: $("clef-layout"),
  editorSection: $("editor-section"), editor: $("editor"),
  tDown: $("t-down"), tUp: $("t-up"), tVal: $("t-val"), keyField: $("key-field"), keyTarget: $("key-target"),
  zoom: $("zoom"), follow: $("follow"),
  tunerStaff: $("tuner-staff"), tuner: $("tuner"), tunerTarget: $("tuner-target"), tunerTargetHz: $("tuner-target-hz"),
  tunerYou: $("tuner-you"), tunerCents: $("tuner-cents"), tunerNeedle: $("tuner-needle"), mic: $("mic"),
  sourceLabel: $("source-label"), recording: $("recording"), sourcePiano: $("source-piano"),
  exports: $("exports"), desk: $("desk"), score: $("score"),
  play: $("play"), stop: $("stop"), clock: $("clock"), scrub: $("scrub"), tempo: $("tempo"), tempoVal: $("tempo-val"),
  now: $("now"), keys: $("keys"), audio: $("audio"),
};

const state = {
  id: null, meta: null, info: null, transpose: 0, zoom: 40,
  timemap: [], pitches: {}, noteStaff: {}, staves: [], onTime: new Map(), offTime: new Map(), nodes: new Map(),
  active: new Set(), activeIdx: -1, currentMeasure: null,
  muted: new Set(), solo: null, clefs: {}, colour: {},
  source: "piano", recordingName: null,
  audioReady: false, soundfont: false, renderSeq: 0,
};

const NEW_ABC = `X:1
T:New tune
M:4/4
L:1/8
Q:1/4=96
K:C
V:RH clef=treble
V:LH clef=bass
[V:RH] C2 E2 G2 c2 | B2 G2 A4 | F2 A2 G2 E2 | D8 |]
[V:LH] C,4 G,,4 | E,4 F,4 | D,4 C,4 | G,,8 |]
`;
const CLEF_NAMES = {
  treble: "Treble", treble8vb: "Treble 8vb", soprano: "Soprano (C1)", mezzo: "Mezzo (C2)",
  alto: "Alto (C3)", tenor: "Tenor (C4)", baritone: "Baritone (C5)", bass: "Bass",
};
const NOTE_NAMES = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"];
const noteName = (m) => `${NOTE_NAMES[((m % 12) + 12) % 12]}${Math.floor(m / 12) - 1}`;
const midiHz = (m) => 440 * 2 ** ((m - 69) / 12);

// ---------- helpers ----------
function setStatus(msg, kind = "") {
  el.status.textContent = msg;
  el.status.className = `status ${kind}`;
}
async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try { detail = (await res.json()).detail ?? detail; } catch {}
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json();
}
const fmt = (s) => {
  if (!isFinite(s)) s = 0;
  const m = Math.floor(s / 60), r = Math.floor(s % 60);
  return `${m}:${String(r).padStart(2, "0")}`;
};
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const audibleStaff = (n) => (state.solo != null ? n === state.solo : !state.muted.has(n));
const mutedList = () => state.staves.map((s) => s.n).filter((n) => !audibleStaff(n));
function query(extra = {}) {
  const p = new URLSearchParams();
  if (state.transpose) p.set("transpose", state.transpose);
  const muted = mutedList();
  if (muted.length) p.set("mute", muted.join(","));
  for (const [k, v] of Object.entries(extra)) p.set(k, v);
  const s = p.toString();
  return s ? `?${s}` : "";
}

// ---------- audition: single Salamander notes rendered by the server, played with Web Audio ----------
let actx = null;
const noteBuffers = new Map();
function audioCtx() {
  actx ??= new (window.AudioContext || window.webkitAudioContext)();
  if (actx.state === "suspended") actx.resume();
  return actx;
}
function noteBuffer(p) {
  if (!noteBuffers.has(p)) {
    noteBuffers.set(p, fetch(`/api/note/${p}.wav`)
      .then((r) => { if (!r.ok) throw new Error("note"); return r.arrayBuffer(); })
      .then((b) => audioCtx().decodeAudioData(b))
      .catch((e) => { noteBuffers.delete(p); throw e; }));
  }
  return noteBuffers.get(p);
}
let flashTimer;
async function audition(entries, seconds = 0.9) {
  // entries: [{pitch, staff?}]
  if (!entries.length || !state.soundfont) return;
  const ctx = audioCtx();
  const buffers = await Promise.all(entries.map((e) => noteBuffer(e.pitch).catch(() => null)));
  const t = ctx.currentTime + 0.01;
  const level = Math.min(0.9, 1.6 / Math.sqrt(entries.length + 1));
  buffers.forEach((buf) => {
    if (!buf) return;
    const src = ctx.createBufferSource(); src.buffer = buf;
    const g = ctx.createGain();
    g.gain.setValueAtTime(level, t);
    g.gain.setValueAtTime(level, t + seconds);
    g.gain.exponentialRampToValueAtTime(0.0001, t + seconds + 0.35);
    src.connect(g).connect(ctx.destination);
    src.start(t); src.stop(t + seconds + 0.4);
  });
  if (el.audio.paused) {
    paintKeys(entries.map((e) => ({ pitch: e.pitch, cls: state.colour[e.staff] })));
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => { if (el.audio.paused) paintKeys(activeKeyList()); }, seconds * 1000);
  }
  const top = entries.reduce((a, b) => (a.pitch > b.pitch ? a : b));
  setTarget(top.pitch);
  const heard = document.createElement("span");
  heard.textContent = "Heard";
  el.now.replaceChildren(heard, ...entries.map((e) => {
    const b = document.createElement("b");
    b.textContent = labelFor(e.staff, true) + noteName(e.pitch);
    return b;
  }));
}

// ---------- keyboard ribbon (A0..C8) ----------
const keyEls = new Map();
(function buildKeys() {
  const isBlack = (p) => [1, 3, 6, 8, 10].includes(p % 12);
  const whites = [];
  for (let p = 21; p <= 108; p++) if (!isBlack(p)) whites.push(p);
  const w = 100 / whites.length;
  for (const p of whites) {
    const k = document.createElement("div");
    k.className = "w" + (p === 60 ? " c4" : "");
    k.dataset.p = p; k.title = noteName(p);
    el.keys.appendChild(k); keyEls.set(p, k);
  }
  for (let p = 22; p <= 108; p++) {
    if (!isBlack(p)) continue;
    const left = whites.indexOf(p - 1) + 1;
    const k = document.createElement("div");
    k.className = "b"; k.dataset.p = p; k.title = noteName(p);
    k.style.left = `${left * w - w * 0.3}%`;
    k.style.width = `${w * 0.6}%`;
    el.keys.appendChild(k); keyEls.set(p, k);
  }
})();
el.keys.addEventListener("pointerdown", (e) => {
  const p = Number(e.target.dataset?.p);
  if (p) { e.preventDefault(); audition([{ pitch: p }], 0.8); }
});
function markRange(lo, hi) {
  for (const [p, k] of keyEls) k.classList.toggle("in-range", lo != null && p >= lo && p <= hi);
}
let litKeys = [];
function paintKeys(list) {
  for (const k of litKeys) k.classList.remove("down", "c1", "c2", "c3", "c4", "cp");
  litKeys = [];
  for (const { pitch, cls } of list) {
    const k = keyEls.get(pitch);
    if (!k) continue;
    k.classList.add("down"); if (cls) k.classList.add(cls);
    litKeys.push(k);
  }
}
const activeKeyList = () => [...state.active].map((id) => ({ pitch: state.pitches[id], cls: state.colour[state.noteStaff[id]] })).filter((x) => x.pitch != null);

// ---------- health / samples ----------
async function loadHealth() {
  try {
    const h = await api("/api/health");
    state.soundfont = h.soundfont.ready;
    if (!h.soundfont.ready) {
      setStatus("The grand piano SoundFont is still downloading. Playback starts working once it lands.", "busy");
      setTimeout(loadHealth, 5000);
    } else if (el.status.classList.contains("busy") && el.status.textContent.includes("SoundFont")) {
      setStatus("Grand piano ready.");
      if (state.id) setAudio();
    }
  } catch { setTimeout(loadHealth, 5000); }
}
async function loadSamples() {
  const list = await api("/api/samples");
  for (const s of list) {
    el.sample.add(new Option(s.name, s.file));
    const b = document.createElement("button");
    b.type = "button"; b.textContent = s.name.replace(/\s*\(.*\)$/, "");
    b.title = s.name;
    b.onclick = () => openSample(s.file);
    el.emptySamples.appendChild(b);
  }
}
async function openSample(file) {
  setStatus("Opening sample…", "busy");
  try { await loadScore(await api(`/api/samples/${encodeURIComponent(file)}`, { method: "POST" })); }
  catch (e) { setStatus(e.message, "error"); }
}

// ---------- opening scores ----------
async function upload(file) {
  const scan = /\.(png|jpe?g|pdf)$/i.test(file.name);
  setStatus(scan ? `Reading ${file.name} with homr. A page usually takes 20–60 seconds.` : `Opening ${file.name}…`, "busy");
  const body = new FormData(); body.append("file", file);
  try { await loadScore(await api("/api/scores/upload", { method: "POST", body })); }
  catch (e) { setStatus(e.message, "error"); }
}
async function newAbc() {
  const meta = await api("/api/scores/text", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: NEW_ABC, format: "abc", name: "New tune" }),
  });
  await loadScore(meta);
  el.editor.focus();
}

async function loadScore(meta, { keepTranspose = false } = {}) {
  pause();
  state.id = meta.id; state.meta = meta; state.info = null;
  state.muted = new Set(); state.solo = null; state.clefs = {}; el.clefLayout.value = "";
  if (!keepTranspose) { state.transpose = 0; showTranspose(); }
  if (state.source !== "piano") usePiano(false);
  history.replaceState(null, "", `#${meta.id}`);
  el.title.textContent = meta.name;
  el.subtitle.textContent = meta.origin === "omr" ? "Read from a scan with homr. Check the notes against the original." : "";
  el.editorSection.hidden = meta.format !== "abc";
  if (meta.format === "abc") {
    const { text } = await api(`/api/scores/${meta.id}/text`);
    el.editor.value = text;
  }
  await render({ newScore: true });
  loadInfo();
}

async function loadInfo() {
  const id = state.id;
  const info = await api(`/api/scores/${id}/info`).catch(() => ({}));
  if (id !== state.id) return;
  state.info = info;
  const items = [];
  if (info.title && state.meta.origin === "omr") el.title.textContent = info.title;
  if (info.composer) el.subtitle.textContent = info.composer + (state.meta.origin === "omr" ? ". Read from a scan with homr." : "");
  if (info.key) items.push(["Key", keyAfterTranspose(info.key)]);
  if (info.time) items.push(["Time", info.time]);
  if (info.bpm) items.push(["Tempo", `♩ = ${info.bpm}`]);
  if (info.measures) items.push(["Bars", info.measures]);
  if (info.range) items.push(["Range", `${noteName(info.range.lowMidi + state.transpose)}–${noteName(info.range.highMidi + state.transpose)}`]);
  el.facts.replaceChildren(...items.map(([k, v]) => {
    const d = document.createElement("div");
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = k; dd.textContent = v; d.append(dt, dd);
    return d;
  }));
  el.facts.hidden = items.length === 0;
  if (info.range) markRange(info.range.lowMidi + state.transpose, info.range.highMidi + state.transpose);
  else markRange(null);
  buildKeySelect();
}

// ---------- key: transpose to a chosen key ----------
const TONIC_PC = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
function parseKey(text) {
  const m = /^([A-G])([♯#♭b-]?)\s+(major|minor)/.exec(text || "");
  if (!m) return null;
  const pc = (TONIC_PC[m[1]] + (m[2] === "♯" || m[2] === "#" ? 1 : m[2] ? -1 : 0) + 12) % 12;
  return { pc, mode: m[3] };
}
const MAJOR_KEYS = ["C", "D♭", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"];
const MINOR_KEYS = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "G♯", "A", "B♭", "B"];
function keyAfterTranspose(text) {
  const k = parseKey(text);
  if (!k || !state.transpose) return text;
  const pc = (k.pc + state.transpose + 120) % 12;
  return `${(k.mode === "major" ? MAJOR_KEYS : MINOR_KEYS)[pc]} ${k.mode}`;
}
function buildKeySelect() {
  const k = parseKey(state.info?.key);
  el.keyField.hidden = !k;
  if (!k) return;
  const names = k.mode === "major" ? MAJOR_KEYS : MINOR_KEYS;
  const current = (k.pc + state.transpose + 120) % 12;
  el.keyTarget.replaceChildren(...names.map((n, pc) => {
    let shift = (pc - k.pc + 12) % 12; if (shift > 6) shift -= 12;
    const o = new Option(`${n} ${k.mode}${pc === k.pc ? " (original)" : ""}`, String(shift));
    o.selected = pc === current;
    return o;
  }));
}
el.keyTarget.addEventListener("change", () => setTranspose(Number(el.keyTarget.value)));

// ---------- engraving ----------
async function render({ newScore = false } = {}) {
  if (!state.id) return;
  const seq = ++state.renderSeq;
  const width = Math.max(300, el.score.clientWidth - 56);
  const pageWidth = Math.round((width * 100) / state.zoom);
  const clefs = Object.entries(state.clefs).map(([n, c]) => `${n}:${c}`).join(",");
  const params = new URLSearchParams({ transpose: state.transpose, width: pageWidth, scale: state.zoom });
  if (clefs) params.set("clefs", clefs);
  try {
    const r = await api(`/api/scores/${state.id}/render?${params}`);
    if (seq !== state.renderSeq) return;
    el.score.replaceChildren(...r.pages.map((svg) => {
      const page = document.createElement("div");
      page.className = "page"; page.innerHTML = svg; return page;
    }));
    indexScore(r);
    if (newScore) buildParts();
    dimMutedStaves();
    if (!el.status.classList.contains("busy") || !el.status.textContent.includes("SoundFont")) setStatus("");
    if (state.source === "piano") setAudio(); else tick(true);
    setExports(r.pages.length);
  } catch (e) {
    if (seq === state.renderSeq) setStatus(e.message, "error");
  }
}

function indexScore(r) {
  state.timemap = r.timemap; state.pitches = r.pitches; state.noteStaff = r.noteStaff || {}; state.staves = r.staves || [];
  state.onTime = new Map(); state.offTime = new Map(); state.nodes = new Map();
  for (const entry of r.timemap) {
    for (const id of entry.on ?? []) if (!state.onTime.has(id)) state.onTime.set(id, entry.tstamp);
    for (const id of entry.off ?? []) if (!state.offTime.has(id)) state.offTime.set(id, entry.tstamp);
  }
  for (const node of el.score.querySelectorAll("[data-id], [id]")) {
    const id = node.dataset.id || node.id;
    if (id) state.nodes.set(id, node);
  }
  assignColours();
  state.active.clear(); state.activeIdx = -1; state.currentMeasure = null;
  paintKeys([]);
}

// Voices get their own colours top to bottom; piano staves share one. Solo piano scores keep the felt red.
const isPianoLabel = (s) => /pian|pno|keyboard|\b[rl]h\b/i.test(s.label || "");
function assignColours() {
  state.colour = {};
  if (state.staves.length <= 2 && !state.staves.some((s) => s.label && !isPianoLabel(s))) return;
  let v = 0;
  for (const s of state.staves) state.colour[s.n] = isPianoLabel(s) ? "cp" : `c${(v++ % 4) + 1}`;
}
function labelFor(n, short = false) {
  const s = state.staves.find((x) => x.n === n);
  if (!s) return "";
  if (!short) return s.label || `Staff ${n}`;
  if (!s.label || state.staves.length <= 2) return "";
  const l = s.label.replace(/\s*\(.*\)$/, "");
  return (/^piano\s+(rh|lh)/i.test(l) ? `Pno ${l.split(/\s+/)[1].toUpperCase()}` : l.split(/\s+/)[0]) + " ";
}

// ---------- parts mixer ----------
function buildParts() {
  const staves = state.staves;
  el.partsSection.hidden = staves.length < 2;
  el.tunerStaff.replaceChildren(new Option("Highest sounding note", "auto"),
    ...staves.map((s) => new Option(labelFor(s.n) || `Staff ${s.n}`, String(s.n))));
  if (staves.length < 2) return;
  const voices = staves.filter((s) => !isPianoLabel(s)), piano = staves.filter(isPianoLabel);
  el.partPresets.hidden = !(voices.length && piano.length);
  el.clefLayoutField.hidden = voices.length < 4;
  el.parts.replaceChildren(...staves.map((s) => {
    const li = document.createElement("li");
    li.className = "part"; li.dataset.n = s.n;
    const dot = document.createElement("span");
    dot.className = "dot"; dot.style.setProperty("--c", `var(--${state.colour[s.n] === "cp" ? "pp" : (state.colour[s.n] || "c1").replace("c", "p")})`);
    const name = document.createElement("span");
    name.className = "part-name"; name.textContent = labelFor(s.n).replace(/\s*\(.*\)$/, ""); name.title = labelFor(s.n);
    const clef = document.createElement("select");
    clef.setAttribute("aria-label", `Clef for ${labelFor(s.n)}`);
    clef.append(...Object.entries(CLEF_NAMES).map(([v, t]) => new Option(t, v)));
    clef.value = s.clef || "treble";
    clef.addEventListener("change", () => { state.clefs[s.n] = clef.value; el.clefLayout.value = ""; render(); });
    const mute = document.createElement("button");
    mute.type = "button"; mute.className = "toggle"; mute.textContent = "M";
    mute.setAttribute("aria-label", `Mute ${labelFor(s.n)}`); mute.title = "Mute";
    mute.addEventListener("click", () => {
      state.solo = null;
      state.muted.has(s.n) ? state.muted.delete(s.n) : state.muted.add(s.n);
      mixChanged();
    });
    const solo = document.createElement("button");
    solo.type = "button"; solo.className = "toggle solo"; solo.textContent = "S";
    solo.setAttribute("aria-label", `Solo ${labelFor(s.n)}`); solo.title = "Solo";
    solo.addEventListener("click", () => {
      state.solo = state.solo === s.n ? null : s.n;
      if (state.solo != null) el.tunerStaff.value = String(s.n);
      mixChanged();
    });
    li.append(dot, name, clef, mute, solo);
    return li;
  }));
  syncPartButtons();
}
function syncPartButtons() {
  for (const li of el.parts.children) {
    const n = Number(li.dataset.n);
    const [, , , mute, solo] = li.children;
    mute.setAttribute("aria-pressed", String(state.muted.has(n)));
    solo.setAttribute("aria-pressed", String(state.solo === n));
    li.classList.toggle("off", !audibleStaff(n));
  }
}
function dimMutedStaves() {
  for (const measure of el.score.querySelectorAll("g.measure")) {
    [...measure.children].filter((c) => c.classList?.contains("staff")).forEach((staff, i) => {
      const n = state.staves[i]?.n ?? i + 1;
      staff.classList.toggle("muted", !audibleStaff(n));
    });
  }
}
const remix = debounce(() => { if (state.source === "piano") setAudio({ keepPosition: true }); setExports(); }, 450);
function mixChanged() {
  syncPartButtons(); dimMutedStaves(); tick(true); remix();
}
el.partPresets.addEventListener("click", (e) => {
  const preset = e.target.dataset?.preset;
  if (!preset) return;
  state.solo = null;
  state.muted = new Set(state.staves.filter((s) =>
    preset === "voices" ? isPianoLabel(s) : preset === "piano" ? !isPianoLabel(s) : false).map((s) => s.n));
  mixChanged();
});
el.clefLayout.addEventListener("change", () => {
  const layout = el.clefLayout.value ? el.clefLayout.value.split(",") : null;
  const voices = state.staves.filter((s) => !isPianoLabel(s));
  state.clefs = {};
  if (layout) voices.slice(0, 4).forEach((s, i) => { state.clefs[s.n] = layout[i]; });
  for (const li of el.parts.children) {
    const n = Number(li.dataset.n);
    li.children[2].value = state.clefs[n] || state.staves.find((s) => s.n === n)?.clef || "treble";
  }
  render();
});

// ---------- audio source ----------
function setAudio({ keepPosition = false } = {}) {
  if (state.source !== "piano") return;
  const resumeAt = keepPosition ? el.audio.currentTime : 0;
  const wasPlaying = keepPosition && !el.audio.paused;
  state.audioReady = false;
  el.play.disabled = el.stop.disabled = el.scrub.disabled = true;
  if (!state.soundfont) return;
  if (wasPlaying) el.audio.pause();
  el.audio.src = `/api/scores/${state.id}/audio.wav${query()}`;
  el.audio.playbackRate = Number(el.tempo.value) / 100;
  setStatus(mutedList().length ? "Re-rendering the piano without the muted parts…" : "Preparing the piano…", "busy");
  el.audio.load();
  state.pending = { resumeAt, wasPlaying };
}
el.audio.addEventListener("canplay", () => {
  if (state.audioReady) return;
  state.audioReady = true;
  el.play.disabled = el.stop.disabled = el.scrub.disabled = false;
  el.audio.playbackRate = Number(el.tempo.value) / 100;
  if (/^(Preparing|Re-rendering|Loading)/.test(el.status.textContent)) setStatus("");
  const p = state.pending; state.pending = null;
  if (p?.resumeAt) el.audio.currentTime = Math.min(p.resumeAt, el.audio.duration || p.resumeAt);
  tick(true);
  if (p?.wasPlaying) play();
});
el.audio.addEventListener("error", async () => {
  if (!el.audio.src || state.source !== "piano") {
    if (state.source !== "piano") setStatus("This browser can't play that recording. Try WAV or MP3.", "error");
    return;
  }
  const res = await fetch(el.audio.src).catch(() => null);
  let msg = "Couldn't load the piano audio.";
  if (res && !res.ok) { try { msg = (await res.json()).detail; } catch {} }
  setStatus(msg, "error");
});
el.audio.addEventListener("ended", () => { el.play.classList.remove("on"); el.play.setAttribute("aria-label", "Play"); });

el.recording.addEventListener("change", () => {
  const f = el.recording.files[0];
  el.recording.value = "";
  if (!f) return;
  pause();
  if (state.recordingUrl) URL.revokeObjectURL(state.recordingUrl);
  state.recordingUrl = URL.createObjectURL(f);
  state.source = "file"; state.recordingName = f.name;
  state.audioReady = false;
  el.play.disabled = el.stop.disabled = el.scrub.disabled = true;
  el.audio.src = state.recordingUrl;
  el.audio.load();
  setStatus(`Loading ${f.name}…`, "busy");
  el.sourceLabel.textContent = `Your recording: ${f.name}`;
  el.sourcePiano.hidden = false;
});
function usePiano(reload = true) {
  pause();
  state.source = "piano"; state.recordingName = null;
  el.sourceLabel.textContent = "Grand piano, rendered from the score.";
  el.sourcePiano.hidden = true;
  if (reload && state.id) setAudio();
}
el.sourcePiano.addEventListener("click", () => usePiano());

function play() {
  if (!state.audioReady) return;
  el.audio.play();
  el.play.classList.add("on"); el.play.setAttribute("aria-label", "Pause");
  requestAnimationFrame(loop);
}
function pause() {
  el.audio.pause();
  el.play.classList.remove("on"); el.play.setAttribute("aria-label", "Play");
}
function loop() {
  tick();
  if (!el.audio.paused) requestAnimationFrame(loop);
}

// Index of the last timemap entry at or before t (ms).
function entryAt(t) {
  const tm = state.timemap;
  let lo = 0, hi = tm.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (tm[mid].tstamp <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}

function tick(force = false) {
  const t = el.audio.currentTime * 1000;
  const dur = el.audio.duration || 0;
  el.clock.textContent = `${fmt(el.audio.currentTime)} / ${fmt(dur)}`;
  if (!scrubbing && dur) el.scrub.value = String(Math.round((el.audio.currentTime / dur) * 1000));
  const idx = entryAt(t);
  if (idx === state.activeIdx && !force) return;
  const incremental = idx > state.activeIdx && !force;
  const next = incremental ? new Set(state.active) : new Set();
  let measure = incremental ? state.currentMeasure : null;
  for (let i = incremental ? state.activeIdx + 1 : 0; i <= idx; i++) {
    const e = state.timemap[i];
    for (const id of e.off ?? []) next.delete(id);
    for (const id of e.on ?? []) if (audibleStaff(state.noteStaff[id] ?? 1)) next.add(id);
    if (e.measureOn) measure = e.measureOn;
  }
  for (const id of state.active) {
    if (!next.has(id)) state.nodes.get(id)?.classList.remove("playing", "c1", "c2", "c3", "c4", "cp");
  }
  for (const id of next) {
    const node = state.nodes.get(id);
    if (!node) continue;
    node.classList.add("playing");
    const c = state.colour[state.noteStaff[id]];
    if (c) node.classList.add(c);
  }
  state.active = next; state.activeIdx = idx;
  paintKeys(activeKeyList());
  showNowPlaying();
  if (measure !== state.currentMeasure) { state.currentMeasure = measure; followMeasure(measure); }
}

function showNowPlaying() {
  const items = [...state.active]
    .map((id) => ({ staff: state.noteStaff[id] ?? 1, pitch: state.pitches[id] }))
    .filter((x) => x.pitch != null)
    .sort((a, b) => a.staff - b.staff || b.pitch - a.pitch);
  el.now.replaceChildren(...items.map((x, i) => {
    const b = document.createElement("b");
    b.textContent = labelFor(x.staff, true) + noteName(x.pitch);
    return b;
  }));
  // Sing-along target follows the chosen part (or the top sounding note).
  const want = el.tunerStaff.value;
  const pool = want === "auto" ? items : items.filter((x) => String(x.staff) === want);
  if (pool.length) setTarget(pool.reduce((a, b) => (a.pitch > b.pitch ? a : b)).pitch);
}

function followMeasure(id) {
  if (!el.follow.checked || !id || el.audio.paused) return;
  const node = state.nodes.get(id);
  if (!node) return;
  const r = node.getBoundingClientRect();
  const bottom = window.innerHeight - document.querySelector(".transport").offsetHeight;
  if (r.top < 80 || r.bottom > bottom - 20) {
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollBy({ top: r.top - 120, behavior: reduce ? "auto" : "smooth" });
  }
}

// ---------- sing-along tuner ----------
let target = null;
function setTarget(p) {
  target = p;
  el.tunerTarget.textContent = noteName(p);
  el.tunerTargetHz.textContent = `${midiHz(p).toFixed(1)} Hz`;
}
let mic = null;
el.mic.addEventListener("click", async () => {
  if (mic) { stopMic(); return; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    const ctx = audioCtx();
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 2048;
    ctx.createMediaStreamSource(stream).connect(analyser);
    mic = { stream, analyser, buf: new Float32Array(analyser.fftSize), last: 0, raf: 0 };
    el.mic.textContent = "Stop microphone"; el.mic.setAttribute("aria-pressed", "true");
    el.tuner.classList.add("live");
    mic.raf = requestAnimationFrame(listen);
  } catch {
    setStatus("The microphone is blocked or unavailable. Allow it for this page and try again.", "error");
  }
});
function stopMic() {
  cancelAnimationFrame(mic.raf);
  mic.stream.getTracks().forEach((t) => t.stop());
  mic = null;
  el.mic.textContent = "Start microphone"; el.mic.setAttribute("aria-pressed", "false");
  el.tuner.classList.remove("live", "in-tune");
  el.tunerYou.textContent = "–"; el.tunerCents.textContent = "";
}
function listen(now) {
  if (!mic) return;
  mic.raf = requestAnimationFrame(listen);
  if (now - mic.last < 50) return; // ~20 readings a second is plenty
  mic.last = now;
  mic.analyser.getFloatTimeDomainData(mic.buf);
  const hz = detectPitch(mic.buf, actx.sampleRate);
  if (hz < 0) return;
  const exact = 69 + 12 * Math.log2(hz / 440);
  const ref = target ?? Math.round(exact);
  const cents = Math.round((exact - ref) * 100);
  el.tunerYou.textContent = noteName(Math.round(exact));
  el.tunerCents.textContent = `${hz.toFixed(1)} Hz, ${cents > 0 ? "+" : ""}${cents} cents${target != null ? " from target" : ""}`;
  el.tunerNeedle.style.left = `${50 + Math.max(-50, Math.min(50, cents / 2))}%`;
  el.tuner.classList.toggle("in-tune", Math.abs(cents) <= 15);
}
// YIN pitch detection over the singing range (65–1100 Hz).
function detectPitch(buf, sr) {
  let rms = 0;
  for (let i = 0; i < buf.length; i++) rms += buf[i] * buf[i];
  if (Math.sqrt(rms / buf.length) < 0.01) return -1;
  const minLag = Math.floor(sr / 1100), maxLag = Math.min(Math.floor(sr / 65), buf.length >> 1);
  const W = buf.length - maxLag;
  const d = new Float32Array(maxLag + 1);
  for (let lag = 1; lag <= maxLag; lag++) {
    let s = 0;
    for (let i = 0; i < W; i++) { const x = buf[i] - buf[i + lag]; s += x * x; }
    d[lag] = s;
  }
  // Cumulative mean normalised difference, then the first dip under the threshold (walked to its minimum).
  d[0] = 1;
  let running = 0;
  for (let lag = 1; lag <= maxLag; lag++) {
    running += d[lag];
    d[lag] = running ? (d[lag] * lag) / running : 1;
  }
  let best = -1;
  for (let lag = Math.max(2, minLag); lag < maxLag; lag++) {
    if (d[lag] < 0.15) {
      while (lag + 1 < maxLag && d[lag + 1] < d[lag]) lag++;
      best = lag;
      break;
    }
  }
  if (best < 0) return -1;
  const a = d[best - 1] ?? d[best], b = d[best], c = d[best + 1] ?? d[best];
  const shift = (a - c) / (2 * (a - 2 * b + c) || 1);
  return sr / (best + (isFinite(shift) ? shift : 0));
}

// ---------- exports ----------
let lastPageCount = 1;
function setExports(pageCount = lastPageCount) {
  lastPageCount = pageCount;
  if (!state.id) return;
  const base = `/api/scores/${state.id}`;
  const t = state.transpose ? ` (${state.transpose > 0 ? "+" : ""}${state.transpose})` : "";
  const mix = mutedList().length ? ", muted parts left out" : "";
  const links = [
    [`${base}/audio.wav${query({ download: "true" })}`, `Grand piano WAV${t}${mix}`],
    [`${base}/score.mid${query()}`, `MIDI${t}${mix}`],
    [`${base}/score.musicxml${state.transpose ? `?transpose=${state.transpose}` : ""}`, `MusicXML${t}`],
  ];
  el.exports.replaceChildren(...links.map(([href, label]) => {
    const a = document.createElement("a"); a.href = href; a.textContent = label; a.download = ""; return a;
  }));
  const svgLink = document.createElement("a");
  svgLink.href = "#"; svgLink.textContent = pageCount > 1 ? `Sheet as SVG (${pageCount} pages)` : "Sheet as SVG";
  svgLink.onclick = (ev) => { ev.preventDefault(); downloadSvgs(); };
  el.exports.appendChild(svgLink);
  if (state.meta.scan) {
    const a = document.createElement("a"); a.href = `${base}/scan`; a.target = "_blank"; a.textContent = "Original scan";
    el.exports.appendChild(a);
  }
}
function downloadSvgs() {
  el.score.querySelectorAll(".page svg").forEach((svg, i, all) => {
    const clone = svg.cloneNode(true);
    clone.querySelectorAll(".playing, .heard, .muted").forEach((n) => n.classList.remove("playing", "heard", "muted"));
    const blob = new Blob([clone.outerHTML], { type: "image/svg+xml" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${state.meta.name}${all.length > 1 ? `_page_${i + 1}` : ""}.svg`;
    a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
}

// ---------- events ----------
el.file.addEventListener("change", () => { if (el.file.files[0]) upload(el.file.files[0]); el.file.value = ""; });
for (const ev of ["dragenter", "dragover"]) el.drop.addEventListener(ev, (e) => { e.preventDefault(); el.drop.classList.add("over"); });
for (const ev of ["dragleave", "drop"]) el.drop.addEventListener(ev, () => el.drop.classList.remove("over"));
el.drop.addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });
document.addEventListener("dragover", (e) => e.preventDefault());
document.addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer?.files[0]) upload(e.dataTransfer.files[0]); });

el.sample.addEventListener("change", () => { if (el.sample.value) openSample(el.sample.value); el.sample.value = ""; });
el.newAbc.addEventListener("click", () => newAbc().catch((e) => setStatus(e.message, "error")));

const saveAbc = debounce(async () => {
  if (!state.id || state.meta.format !== "abc") return;
  try {
    const meta = await api(`/api/scores/${state.id}/text`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: el.editor.value, format: "abc", name: (el.editor.value.match(/^T:(.*)$/m)?.[1] ?? state.meta.name).trim() }),
    });
    state.meta = meta; el.title.textContent = meta.name;
    pause();
    await render({ newScore: true }); loadInfo();
  } catch (e) { setStatus(e.message, "error"); }
}, 700);
el.editor.addEventListener("input", saveAbc);

function showTranspose() { el.tVal.value = (state.transpose > 0 ? "+" : "") + state.transpose; }
function setTranspose(v) {
  state.transpose = Math.max(-12, Math.min(12, v));
  showTranspose();
  pause(); render(); loadInfo();
}
el.tDown.addEventListener("click", () => setTranspose(state.transpose - 1));
el.tUp.addEventListener("click", () => setTranspose(state.transpose + 1));
el.zoom.addEventListener("input", debounce(() => { state.zoom = Number(el.zoom.value); render(); }, 250));

el.play.addEventListener("click", () => { audioCtx(); el.audio.paused ? play() : pause(); });
el.stop.addEventListener("click", () => { pause(); el.audio.currentTime = 0; tick(true); window.scrollTo({ top: 0 }); });
let scrubbing = false;
el.scrub.addEventListener("input", () => {
  scrubbing = true;
  if (el.audio.duration) el.audio.currentTime = (Number(el.scrub.value) / 1000) * el.audio.duration;
  tick(true);
});
el.scrub.addEventListener("change", () => { scrubbing = false; });
el.tempo.addEventListener("input", () => {
  el.audio.playbackRate = Number(el.tempo.value) / 100;
  el.audio.preservesPitch = true;
  el.tempoVal.value = `${el.tempo.value}%`;
});
el.tunerStaff.addEventListener("change", () => showNowPlaying());

// Click a note: hear it (its chord, or Shift for every part at that beat) and move the playhead there.
el.score.addEventListener("click", (e) => {
  const node = e.target.closest("g.note, g.chord");
  if (!node) return;
  const id = node.dataset.id || node.id;
  const noteIds = node.classList.contains("chord")
    ? [...node.querySelectorAll("g.note")].map((n) => n.dataset.id || n.id)
    : (node.closest("g.chord") ? [...node.closest("g.chord").querySelectorAll("g.note")].map((n) => n.dataset.id || n.id) : [id]);
  const t = state.onTime.get(noteIds.find((n) => state.onTime.has(n)));
  let ids = noteIds;
  if (e.shiftKey && t != null) {
    ids = [...state.onTime].filter(([nid, on]) => Math.abs(on - t) < 25 && audibleStaff(state.noteStaff[nid] ?? 1)).map(([nid]) => nid);
  }
  const entries = ids.map((nid) => ({ pitch: state.pitches[nid], staff: state.noteStaff[nid] })).filter((x) => x.pitch != null);
  const len = t != null ? ((state.offTime.get(ids[0]) ?? t + 600) - t) / 1000 : 0.8;
  audition(entries, Math.max(0.35, Math.min(1.2, len)));
  for (const nid of ids) {
    const n = state.nodes.get(nid);
    if (!n) continue;
    n.classList.add("heard");
    setTimeout(() => n.classList.remove("heard"), 600);
  }
  if (t != null && state.audioReady) { el.audio.currentTime = t / 1000 + 0.001; if (!el.audio.paused) tick(true); }
});

document.addEventListener("keydown", (e) => {
  if (e.target.closest("textarea, input, select")) return;
  if (e.code === "Space") { e.preventDefault(); el.audio.paused ? play() : pause(); }
  if (e.code === "ArrowRight" && state.audioReady) { el.audio.currentTime += 5; tick(true); }
  if (e.code === "ArrowLeft" && state.audioReady) { el.audio.currentTime = Math.max(0, el.audio.currentTime - 5); tick(true); }
});

let lastWidth = el.score.clientWidth;
window.addEventListener("resize", debounce(() => {
  if (Math.abs(el.score.clientWidth - lastWidth) > 40) { lastWidth = el.score.clientWidth; if (el.audio.paused) render(); }
}, 300));

// ---------- boot ----------
await Promise.all([loadHealth(), loadSamples().catch(() => {})]);
function openFromHash() {
  const id = location.hash.slice(1);
  if (!/^[0-9a-f]{32}$/.test(id) || id === state.id) return;
  api(`/api/scores/${id}`).then((m) => loadScore(m)).catch(() => history.replaceState(null, "", location.pathname));
}
window.addEventListener("hashchange", openFromHash);
openFromHash();
