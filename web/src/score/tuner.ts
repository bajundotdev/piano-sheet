// Sing-along tuner: YIN pitch detection on the microphone against the target note.

import { audioCtx } from "./audition";
import { el, setStatus } from "../core/dom";
import { midiHz, noteName } from "../core/music";

let target: number | null = null;
let starting = false;
let mic: {
  stream: MediaStream;
  source: MediaStreamAudioSourceNode;
  analyser: AnalyserNode;
  buf: Float32Array<ArrayBuffer>;
  last: number;
  raf: number;
} | null = null;

export function setTarget(pitch: number): void {
  target = pitch;
  el.tunerTarget.textContent = noteName(pitch);
  el.tunerTargetHz.textContent = `${midiHz(pitch).toFixed(1)} Hz`;
}

export async function toggleMic(): Promise<void> {
  if (mic) {
    stopMic();
    return;
  }
  if (starting) return;
  starting = true;
  el.mic.disabled = true;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    });
    const ac = audioCtx();
    if (ac.state === "suspended") await ac.resume().catch(() => undefined);
    const source = ac.createMediaStreamSource(stream);
    const analyser = ac.createAnalyser();
    analyser.fftSize = 2048;
    source.connect(analyser);
    for (const track of stream.getTracks()) track.addEventListener("ended", stopMic, { once: true });
    mic = { stream, source, analyser, buf: new Float32Array(analyser.fftSize), last: 0, raf: 0 };
    el.mic.textContent = "Stop microphone";
    el.mic.setAttribute("aria-pressed", "true");
    el.tuner.classList.add("live");
    mic.raf = requestAnimationFrame(listen);
  } catch {
    setStatus("The microphone is blocked or unavailable. Allow it for this page and try again.", "error");
  } finally {
    starting = false;
    el.mic.disabled = false;
  }
}

export function stopMic(): void {
  if (!mic) return;
  cancelAnimationFrame(mic.raf);
  mic.source.disconnect();
  mic.analyser.disconnect();
  mic.stream.getTracks().forEach((t) => t.stop());
  mic = null;
  el.mic.textContent = "Start microphone";
  el.mic.setAttribute("aria-pressed", "false");
  el.tuner.classList.remove("live", "in-tune");
  el.tunerYou.textContent = "–";
  el.tunerCents.textContent = "";
  el.tunerNeedle.style.left = "50%";
}

function listen(now: number): void {
  if (!mic) return;
  mic.raf = requestAnimationFrame(listen);
  if (now - mic.last < 50) return; // about 20 readings a second
  mic.last = now;
  mic.analyser.getFloatTimeDomainData(mic.buf);
  const hz = detectPitch(mic.buf, audioCtx().sampleRate);
  if (hz < 0) return;
  const exact = 69 + 12 * Math.log2(hz / 440);
  const ref = target ?? Math.round(exact);
  const cents = Math.round((exact - ref) * 100);
  el.tunerYou.textContent = noteName(Math.round(exact));
  el.tunerCents.textContent = `${hz.toFixed(1)} Hz, ${cents > 0 ? "+" : ""}${cents} cents${target != null ? " from target" : ""}`;
  el.tunerNeedle.style.left = `${50 + Math.max(-50, Math.min(50, cents / 2))}%`;
  el.tuner.classList.toggle("in-tune", Math.abs(cents) <= 15);
}

/** YIN over the singing range (65–1100 Hz). Returns Hz, or −1 for silence or no clear pitch. */
export function detectPitch(buf: Float32Array, sampleRate: number): number {
  let rms = 0;
  for (let i = 0; i < buf.length; i++) rms += buf[i]! * buf[i]!;
  if (Math.sqrt(rms / buf.length) < 0.01) return -1;
  const minLag = Math.floor(sampleRate / 1100);
  const maxLag = Math.min(Math.floor(sampleRate / 65), buf.length >> 1);
  const window = buf.length - maxLag;
  const d = new Float32Array(maxLag + 1);
  for (let lag = 1; lag <= maxLag; lag++) {
    let s = 0;
    for (let i = 0; i < window; i++) {
      const x = buf[i]! - buf[i + lag]!;
      s += x * x;
    }
    d[lag] = s;
  }
  // Cumulative mean normalised difference, then the first dip under the threshold, walked to its minimum.
  d[0] = 1;
  let running = 0;
  for (let lag = 1; lag <= maxLag; lag++) {
    running += d[lag]!;
    d[lag] = running ? (d[lag]! * lag) / running : 1;
  }
  let best = -1;
  for (let lag = Math.max(2, minLag); lag < maxLag; lag++) {
    if (d[lag]! < 0.15) {
      while (lag + 1 < maxLag && d[lag + 1]! < d[lag]!) lag++;
      best = lag;
      break;
    }
  }
  if (best < 0) return -1;
  const a = d[best - 1] ?? d[best]!;
  const b = d[best]!;
  const c = d[best + 1] ?? d[best]!;
  const shift = (a - c) / (2 * (a - 2 * b + c) || 1);
  return sampleRate / (best + (Number.isFinite(shift) ? shift : 0));
}
