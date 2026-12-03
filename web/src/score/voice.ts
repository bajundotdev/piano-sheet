// Hears a voice: one pitch at a time, found with YIN. A sung note counts in any octave, so that any voice can sing
// any part, and it may waver a little, as a voice does.

import type { Detection } from "./detector";

/** Samples looked at together: enough for the lowest sung notes. */
export const VOICE_FRAME = 2048;
/** How far from the note a voice may be, in semitones: to strike it, and while holding it (vibrato). */
const STRIKE = 0.5;
const HOLD = 0.75;
/** Readings in a row that have to agree before a note counts as sung. */
const AGREE = 2;
/** How long a held note may go unheard, for a consonant or a breath. */
const GAP_MS = 300;
/** How long a wrong note has to be sung, steadily, before it counts; and how long nothing more counts then. */
const WRONG_MS = 500;
const QUIET_MS = 900;
/** Readings from this long ago are smoothed together. */
const SMOOTH_MS = 160;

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

/** How far a sung pitch is from a note in its nearest octave, in semitones. */
export const offBy = (sung: number, note: number): number => {
  const d = (((sung - note) % 12) + 12) % 12;
  return d > 6 ? d - 12 : d;
};

export interface Sung extends Detection {
  /** What is sung, as a MIDI number with cents, or null in silence. */
  pitch: number | null;
}

export class VoiceEar {
  private readings: { time: number; pitch: number }[] = [];
  private agreed = new Map<number, number>();
  /** Notes sung now, which have to stop or move before they count again. */
  private sung = new Set<number>();
  private heardAt = new Map<number, number>();
  private wrong: { pitch: number; since: number } | null = null;
  private quietUntil = 0;

  reset(): void {
    this.readings = [];
    this.agreed.clear();
    this.sung.clear();
    this.heardAt.clear();
    this.wrong = null;
  }

  /** One reading: `hz` is −1 in silence. */
  hear(hz: number, level: number, expected: readonly number[], holding: readonly number[], time: number): Sung {
    if (hz > 0) this.readings.push({ time, pitch: 69 + 12 * Math.log2(hz / 440) });
    while (this.readings.length && this.readings[0]!.time < time - SMOOTH_MS) this.readings.shift();
    const now = hz > 0 ? median(this.readings.map((r) => r.pitch)) : null;
    const result: Sung = { right: [], wrong: null, level, sounding: [], pitch: now };

    for (const p of [...expected, ...holding]) {
      const near = now !== null && Math.abs(offBy(now, p)) <= (holding.includes(p) ? HOLD : STRIKE);
      if (near) this.heardAt.set(p, time);
    }
    // A note is sung again only after it stopped, or another came between
    for (const p of [...this.sung]) if (time - (this.heardAt.get(p) ?? -Infinity) > 120) this.sung.delete(p);
    for (const p of expected) {
      const near = now !== null && Math.abs(offBy(now, p)) <= STRIKE;
      const times = near && !this.sung.has(p) ? (this.agreed.get(p) ?? 0) + 1 : 0;
      this.agreed.set(p, times);
      if (times >= AGREE) {
        result.right.push(p);
        this.sung.add(p);
        this.agreed.delete(p);
      }
    }
    result.sounding = holding.filter((p) => time - (this.heardAt.get(p) ?? -Infinity) <= GAP_MS);

    // A wrong note: sung steadily, and not near anything asked for
    const known = [...expected, ...holding];
    if (now === null || result.right.length || known.some((p) => Math.abs(offBy(now, p)) <= 1) || time < this.quietUntil) this.wrong = null;
    else {
      const p = Math.round(now);
      if (!this.wrong || Math.abs(offBy(now, this.wrong.pitch)) > STRIKE) this.wrong = { pitch: p, since: time };
      else if (time - this.wrong.since >= WRONG_MS) {
        result.wrong = this.wrong.pitch;
        this.wrong = null;
        this.quietUntil = time + QUIET_MS;
      }
    }
    return result;
  }
}

function median(xs: number[]): number {
  const s = [...xs].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m]! : (s[m - 1]! + s[m]!) / 2;
}
