// Single Salamander notes rendered once by the server (/api/note/{pitch}.wav) and played with Web Audio,
// so clicking a note or a key sounds like playback.

let ctx: AudioContext | null = null;
const buffers = new Map<number, Promise<AudioBuffer>>();

export function audioCtx(): AudioContext {
  ctx ??= new AudioContext();
  if (ctx.state === "suspended") void ctx.resume();
  return ctx;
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

/** Play several notes together for `seconds`, with a short release. `percents` is each note's volume. */
export async function playNotes(pitches: number[], seconds = 0.9, percents: number[] = []): Promise<void> {
  if (!pitches.length) return;
  const ac = audioCtx();
  const [loaded] = await Promise.all([
    Promise.all(pitches.map((p) => noteBuffer(p).catch(() => null))),
    ac.state === "suspended" ? ac.resume().catch(() => undefined) : undefined,
  ]);
  const t = ac.currentTime + 0.01;
  const level = Math.min(0.9, 1.6 / Math.sqrt(pitches.length + 1));
  for (const [i, buf] of loaded.entries()) {
    if (!buf) continue;
    const peak = level * Math.max(0.01, (percents[i] ?? 100) / 100) ** 2; // the same curve as the piano's volume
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
