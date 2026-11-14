// Sheet Piano UI: engraved score + synced grand-piano playback.
const $ = (id) => document.getElementById(id);
const el = {
  title: $("title"), subtitle: $("subtitle"), facts: $("facts"), status: $("status"),
  file: $("file"), drop: $("drop"), sample: $("sample"), newAbc: $("new-abc"), emptySamples: $("empty-samples"),
  editorSection: $("editor-section"), editor: $("editor"),
  tDown: $("t-down"), tUp: $("t-up"), tVal: $("t-val"), zoom: $("zoom"), follow: $("follow"),
  exports: $("exports"), desk: $("desk"), score: $("score"),
  play: $("play"), stop: $("stop"), clock: $("clock"), scrub: $("scrub"), tempo: $("tempo"), tempoVal: $("tempo-val"),
  keys: $("keys"), audio: $("audio"),
};

const state = {
  id: null, meta: null, transpose: 0, zoom: 40,
  timemap: [], pitches: {}, onTime: new Map(), nodes: new Map(),
  active: new Set(), activeIdx: -1, currentMeasure: null,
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
const q = () => (state.transpose ? `?transpose=${state.transpose}` : "");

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
    el.keys.appendChild(k); keyEls.set(p, k);
  }
  for (let p = 22; p <= 108; p++) {
    if (!isBlack(p)) continue;
    const left = whites.indexOf(p - 1) + 1;
    const k = document.createElement("div");
    k.className = "b";
    k.style.left = `${left * w - w * 0.3}%`;
    k.style.width = `${w * 0.6}%`;
    el.keys.appendChild(k); keyEls.set(p, k);
  }
})();
function markRange(lo, hi) {
  for (const [p, k] of keyEls) k.classList.toggle("in-range", lo != null && p >= lo && p <= hi);
}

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
    b.type = "button"; b.textContent = s.name;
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
  state.id = meta.id; state.meta = meta;
  if (!keepTranspose) { state.transpose = 0; el.tVal.value = "0"; }
  history.replaceState(null, "", `#${meta.id}`);
  el.title.textContent = meta.name;
  el.subtitle.textContent = meta.origin === "omr" ? "Read from a scan with homr. Check the notes against the original." : "";
  el.editorSection.hidden = meta.format !== "abc";
  if (meta.format === "abc") {
    const { text } = await api(`/api/scores/${meta.id}/text`);
    el.editor.value = text;
  }
  await render();
  loadInfo();
}

async function loadInfo() {
  const id = state.id;
  const info = await api(`/api/scores/${id}/info`).catch(() => ({}));
  if (id !== state.id) return;
  const items = [];
  if (info.title && state.meta.origin === "omr") el.title.textContent = info.title;
  if (info.composer) el.subtitle.textContent = info.composer + (state.meta.origin === "omr" ? ". Read from a scan with homr." : "");
  if (info.key) items.push(["Key", info.key]);
  if (info.time) items.push(["Time", info.time]);
  if (info.bpm) items.push(["Tempo", `♩ = ${info.bpm}`]);
  if (info.measures) items.push(["Bars", info.measures]);
  if (info.range) items.push(["Range", `${info.range.low}–${info.range.high}`]);
  el.facts.replaceChildren(...items.map(([k, v]) => {
    const d = document.createElement("div");
    d.innerHTML = `<dt></dt><dd></dd>`;
    d.firstChild.textContent = k; d.lastChild.textContent = v;
    return d;
  }));
  el.facts.hidden = items.length === 0;
  if (info.range) markRange(info.range.lowMidi + state.transpose, info.range.highMidi + state.transpose);
  else markRange(null);
}

// ---------- engraving ----------
async function render() {
  if (!state.id) return;
  const seq = ++state.renderSeq;
  const width = Math.max(300, el.score.clientWidth - 56);
  const pageWidth = Math.round((width * 100) / state.zoom);
  try {
    const r = await api(`/api/scores/${state.id}/render?transpose=${state.transpose}&width=${pageWidth}&scale=${state.zoom}`);
    if (seq !== state.renderSeq) return;
    el.score.replaceChildren(...r.pages.map((svg) => {
      const page = document.createElement("div");
      page.className = "page"; page.innerHTML = svg; return page;
    }));
    indexScore(r);
    if (!el.status.classList.contains("busy") || !el.status.textContent.includes("SoundFont")) setStatus("");
    setAudio();
    setExports(r.pages.length);
  } catch (e) {
    if (seq === state.renderSeq) setStatus(e.message, "error");
  }
}

function indexScore(r) {
  state.timemap = r.timemap; state.pitches = r.pitches;
  state.onTime = new Map(); state.nodes = new Map();
  for (const entry of r.timemap) for (const id of entry.on ?? []) if (!state.onTime.has(id)) state.onTime.set(id, entry.tstamp);
  for (const node of el.score.querySelectorAll("[data-id], [id]")) {
    const id = node.dataset.id || node.id;
    if (id) state.nodes.set(id, node);
  }
  state.active.clear(); state.activeIdx = -1; state.currentMeasure = null;
  for (const k of keyEls.values()) k.classList.remove("down");
}

// ---------- audio ----------
function setAudio() {
  state.audioReady = false;
  el.play.disabled = el.stop.disabled = el.scrub.disabled = true;
  if (!state.soundfont) return;
  el.audio.src = `/api/scores/${state.id}/audio.wav${q()}`;
  el.audio.playbackRate = Number(el.tempo.value) / 100;
  setStatus("Preparing the piano…", "busy");
  el.audio.load();
}
el.audio.addEventListener("canplay", () => {
  if (state.audioReady) return;
  state.audioReady = true;
  el.play.disabled = el.stop.disabled = el.scrub.disabled = false;
  el.audio.playbackRate = Number(el.tempo.value) / 100;
  if (el.status.textContent === "Preparing the piano…") setStatus("");
  tick(true);
});
el.audio.addEventListener("error", async () => {
  if (!el.audio.src) return;
  const res = await fetch(el.audio.src).catch(() => null);
  let msg = "Couldn't load the piano audio.";
  if (res && !res.ok) { try { msg = (await res.json()).detail; } catch {} }
  setStatus(msg, "error");
});
el.audio.addEventListener("ended", () => { el.play.classList.remove("on"); el.play.setAttribute("aria-label", "Play"); });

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
  const next = idx > state.activeIdx && !force ? new Set(state.active) : new Set();
  const from = idx > state.activeIdx && !force ? state.activeIdx + 1 : 0;
  let measure = force ? null : state.currentMeasure;
  for (let i = from; i <= idx; i++) {
    const e = state.timemap[i];
    for (const id of e.off ?? []) next.delete(id);
    for (const id of e.on ?? []) next.add(id);
    if (e.measureOn) measure = e.measureOn;
  }
  for (const id of state.active) if (!next.has(id)) state.nodes.get(id)?.classList.remove("playing");
  for (const id of next) state.nodes.get(id)?.classList.add("playing");
  const down = new Set([...next].map((id) => state.pitches[id]).filter((p) => p != null));
  for (const [p, k] of keyEls) k.classList.toggle("down", down.has(p));
  state.active = next; state.activeIdx = idx;
  if (measure !== state.currentMeasure) { state.currentMeasure = measure; followMeasure(measure); }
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

// ---------- exports ----------
function setExports(pageCount) {
  const base = `/api/scores/${state.id}`;
  const t = state.transpose ? ` (${state.transpose > 0 ? "+" : ""}${state.transpose})` : "";
  const links = [
    [`${base}/audio.wav${q() ? q() + "&" : "?"}download=true`, `Grand piano WAV${t}`],
    [`${base}/score.mid${q()}`, `MIDI${t}`],
    [`${base}/score.musicxml${q()}`, `MusicXML${t}`],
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
    clone.querySelectorAll(".playing").forEach((n) => n.classList.remove("playing"));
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
    await render(); loadInfo();
  } catch (e) { setStatus(e.message, "error"); }
}, 700);
el.editor.addEventListener("input", saveAbc);

function transposeBy(d) {
  state.transpose = Math.max(-12, Math.min(12, state.transpose + d));
  el.tVal.value = (state.transpose > 0 ? "+" : "") + state.transpose;
  pause(); render(); loadInfo();
}
el.tDown.addEventListener("click", () => transposeBy(-1));
el.tUp.addEventListener("click", () => transposeBy(1));
el.zoom.addEventListener("input", debounce(() => { state.zoom = Number(el.zoom.value); render(); }, 250));

el.play.addEventListener("click", () => (el.audio.paused ? play() : pause()));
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

// Click a note to jump there.
el.score.addEventListener("click", (e) => {
  const node = e.target.closest("g.note, g.chord, g.rest");
  if (!node || !state.audioReady) return;
  const id = node.dataset.id || node.id;
  let t = state.onTime.get(id);
  if (t == null) for (const child of node.querySelectorAll("g.note")) { t = state.onTime.get(child.dataset.id || child.id); if (t != null) break; }
  if (t == null) return;
  el.audio.currentTime = t / 1000 + 0.001;
  tick(true);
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
