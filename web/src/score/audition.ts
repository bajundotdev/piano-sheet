// Single Salamander notes rendered once by the server (/api/note/{pitch}.wav) and played with Web Audio,
// so clicking a note or a key sounds like playback.

/** How long a press waits for the sound to be allowed, or it is forgotten. */
const PATIENCE_MS = 1500;
/** How long until an engine that says it runs has to have moved. */
const MOVE_MS = 350;
/** The notes are recorded softer than the playback is. */
const LOUD = 2;

let ctx: AudioContext | null = null;
const buffers = new Map<number, Promise<AudioBuffer>>();

export function audioCtx(): AudioContext {
  ctx ??= new AudioContext();
  wake(ctx);
  return ctx;
}

/** Not only "suspended": Safari calls it "interrupted" after a call or when the speaker changes. */
function wake(ac: AudioContext): void {
  if (ac.state !== "running") void ac.resume().catch(() => undefined);
}

/**
 * Browsers let sound start only within a gesture, and a finger going down isn't one yet: it is when it lifts. So the
 * engine is started at every event that may, which costs nothing once it runs.
 */
export function initAudio(): void {
  for (const type of ["pointerdown", "pointerup", "touchend", "click", "keydown"]) {
    addEventListener(type, () => audioCtx(), { capture: true, passive: true });
  }
}

/** Whether the engine runs, after giving it a moment. */
function running(ac: AudioContext): Promise<boolean> {
  if (ac.state === "running") return Promise.resolve(true);
  return new Promise((resolve) => {
    const done = (is: boolean) => {
      clearTimeout(timer);
      ac.removeEventListener("statechange", look);
      resolve(is);
    };
    const look = () => ac.state === "running" && done(true);
    const timer = setTimeout(() => done(ac.state === "running"), PATIENCE_MS);
    ac.addEventListener("statechange", look);
    wake(ac);
  });
}

function noteBuffer(pitch: number): Promise<AudioBuffer> {
  if (pitch < 21 || pitch > 108) return Promise.reject(new RangeError(`pitch ${pitch}`));
  let b = buffers.get(pitch);
  if (!b) {
    b = fetch(`/api/note/${pitch}.wav`)
      .then((r) => {
        if (!r.ok) throw new Error(`note ${pitch}`);
        return r.arrayBuffer();
      })
      .then((data) => audioCtx().decodeAudioData(data))
      .catch((e: unknown) => {
        buffers.delete(pitch);
        throw e;
      });
    buffers.set(pitch, b);
  }
  return b;
}

/**
 * Play several notes together for `seconds`, with a short release. `percents` is each note's volume. Returns whether
 * the notes could be loaded.
 */
export async function playNotes(pitches: number[], seconds = 0.9, percents: number[] = []): Promise<boolean> {
  if (!pitches.length) return true;
  const ac = audioCtx();
  const [loaded, may] = await Promise.all([Promise.all(pitches.map((p) => noteBuffer(p).catch(() => null))), running(ac)]);
  if (loaded.every((b) => !b)) return false;
  if (!may) return true; // pressed too long ago
  sound(ac, loaded, seconds, percents);
  // An engine can say that it runs and stand still, e.g. after sleep or when the speaker went away
  const at = ac.currentTime;
  setTimeout(() => {
    if (ac !== ctx || ac.state !== "running" || ac.currentTime !== at) return;
    ctx = null;
    void ac.close().catch(() => undefined);
    const fresh = audioCtx();
    void running(fresh).then((is) => is && sound(fresh, loaded, seconds, percents));
  }, MOVE_MS);
  return true;
}

function sound(ac: AudioContext, loaded: (AudioBuffer | null)[], seconds: number, percents: number[]): void {
  const t = ac.currentTime + 0.01;
  const level = LOUD / Math.sqrt(loaded.length);
  for (const [i, buf] of loaded.entries()) {
    if (!buf) continue;
    const peak = Math.min(level, 4 / loaded.length) * Math.max(0.01, (percents[i] ?? 100) / 100) ** 2; // the same curve as the piano's volume
    const src = ac.createBufferSource();
    src.buffer = buf;
    const g = ac.createGain();
    g.gain.setValueAtTime(peak, t);
    g.gain.setValueAtTime(peak, t + seconds);
    g.gain.exponentialRampToValueAtTime(0.0001, t + seconds + 0.35);
    src.connect(g).connect(ac.destination);
    src.addEventListener("ended", () => {
      src.disconnect();
      g.disconnect();
    }, { once: true });
    src.start(t);
    src.stop(t + seconds + 0.4);
  }
}
