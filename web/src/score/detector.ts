// Hears which piano keys were just struck. It is told what may come, so it checks for those notes instead of guessing
// among all of them: a struck note makes its own partials louder than they were a moment ago.

/** Samples looked at together: long enough to tell low notes apart. */
export const FRAME = 8192;
const LOWEST = 21;
const HIGHEST = 108;
const PARTIALS = 8;
/** From here up, half as many samples are enough, and quicker. */
const SHORT_FROM = 62;
/** How long ago "a moment ago" is, and how long a stroke goes on getting louder. */
const BEFORE_MS = { long: 230, short: 130 };
const STROKE_MS = { long: 230, short: 140 };
/** How far over the noise a partial has to be, and how much louder than before. */
const OVER_NOISE = 4;
const RISE = 1.35;
/** Distances, in keys, of notes that are partials of each other. */
const SHARED = [12, 19, 24, 28, 31, 34, 36];
/** Looks in a row that have to agree: a stroke starts with a thump that has every pitch in it. */
const AGREE = 3;

// ---------- spectrum ----------

function transform(size: number): (samples: Float32Array) => Float32Array {
  const hann = Float32Array.from({ length: size }, (_, i) => 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (size - 1)));
  const bits = Math.log2(size);
  const reversed = Uint32Array.from({ length: size }, (_, i) => {
    let r = 0;
    for (let b = 0; b < bits; b++) r |= ((i >> b) & 1) << (bits - 1 - b);
    return r;
  });
  const cos = Float32Array.from({ length: size / 2 }, (_, i) => Math.cos((2 * Math.PI * i) / size));
  const sin = Float32Array.from({ length: size / 2 }, (_, i) => Math.sin((2 * Math.PI * i) / size));
  return (samples) => {
    const re = new Float32Array(size);
    const im = new Float32Array(size);
    const from = samples.length - size;
    for (let i = 0; i < size; i++) re[reversed[i]!] = samples[from + i]! * hann[i]!;
    for (let n = 2; n <= size; n *= 2) {
      const half = n / 2;
      const step = size / n;
      for (let at = 0; at < size; at += n) {
        for (let k = 0; k < half; k++) {
          const a = at + k;
          const b = a + half;
          const x = re[b]! * cos[k * step]! + im[b]! * sin[k * step]!;
          const y = im[b]! * cos[k * step]! - re[b]! * sin[k * step]!;
          re[b] = re[a]! - x;
          im[b] = im[a]! - y;
          re[a]! += x;
          im[a]! += y;
        }
      }
    }
    const out = new Float32Array(size / 2);
    for (let i = 0; i < out.length; i++) out[i] = Math.hypot(re[i]!, im[i]!) / size;
    return out;
  };
}

const SIZES = { long: FRAME, short: FRAME / 2 };
const TRANSFORMS = { long: transform(SIZES.long), short: transform(SIZES.short) };
type Span = keyof typeof SIZES;

const hz = (pitch: number): number => 440 * 2 ** ((pitch - 69) / 12);
/** Piano strings are stiff, so their partials are a little sharp. */
const partial = (pitch: number, n: number): number => n * hz(pitch) * Math.sqrt(1 + 0.00035 * n * n);
const spanOf = (p: number): Span => (p >= SHORT_FROM ? "short" : "long");

interface Look {
  time: number;
  mags: Float32Array;
  noise: number;
}

export interface Detection {
  /** The expected notes that were struck. */
  right: number[];
  /** A note that was struck and isn't expected, if that is clear. */
  wrong: number | null;
  /** How loud it is, 0 to 1. */
  level: number;
  /** Of the notes asked about, those that still ring: not damped, and not faded into the noise. */
  sounding: number[];
}

/** A damper takes a string this far down within this long; a held note fades much more slowly. */
const DAMPED = 0.25;
const DAMP_MS = 250;
/** Under this much over the noise, a few looks in a row, a note has faded away. */
const FADED = 2.5;
const FADED_LOOKS = 3;

interface Ring {
  at: number;
  least: number;
  most: number;
  /** How loud it was lately, while held. */
  recent: { time: number; base: number }[];
  quiet: number;
  gone: boolean;
}

export class Detector {
  private past: Record<Span, Look[]> = { long: [], short: [] };
  /** When each note was struck last, and how soft it has become since. */
  private rings = new Map<number, Ring>();
  private agreed = new Map<number, number>();
  private quietUntil = 0;
  private suspect: { pitch: number; count: number } | null = null;
  private readonly rate: number;

  constructor(sampleRate: number) {
    this.rate = sampleRate;
  }

  reset(): void {
    this.past = { long: [], short: [] };
    this.rings.clear();
    this.agreed.clear();
    this.suspect = null;
    this.quietUntil = 0;
  }

  /** Looks at the latest samples. `time` is in ms. `holding` are struck notes that are to go on sounding. */
  hear(samples: Float32Array, expected: readonly number[], time: number, holding: readonly number[] = []): Detection {
    let rms = 0;
    for (let i = samples.length - 2048; i < samples.length; i++) rms += samples[i]! ** 2;
    rms = Math.sqrt(rms / 2048);
    const result: Detection = { right: [], wrong: null, level: Math.min(1, rms * 6), sounding: [] };
    for (const span of ["long", "short"] as const) {
      const mags = TRANSFORMS[span](samples);
      const past = this.past[span];
      past.push({ time, mags, noise: this.noiseOf(mags, span) });
      while (past.length > 1 && past[1]!.time <= time - BEFORE_MS[span]) past.shift();
    }
    if (time - this.past.long[0]!.time < BEFORE_MS.long * 0.6) {
      result.sounding = [...holding];
      return result;
    }

    const sounding = [...this.rings].filter(([, r]) => time - r.at < 900).map(([p]) => p);
    const known = [...expected, ...sounding];
    for (const p of expected) {
      const times = rms > 0.0012 && this.struck(p, known, time) ? (this.agreed.get(p) ?? 0) + 1 : 0;
      this.agreed.set(p, times);
      if (times >= AGREE) result.right.push(p);
    }
    for (const p of [...this.agreed.keys()]) if (!expected.includes(p)) this.agreed.delete(p);
    for (const p of result.right) {
      this.rings.set(p, { at: time, least: Infinity, most: this.base(p), recent: [], quiet: 0, gone: false });
      this.agreed.delete(p);
    }
    if (result.right.length) {
      this.suspect = null;
      this.quietUntil = time + 420;
    } else if (time > this.quietUntil && rms > 0.004) result.wrong = this.other(known, expected, time);
    this.followRings(time, holding);
    // A note struck where the microphone didn't hear it (on the keys on screen) is taken to sound
    result.sounding = holding.filter((p) => !this.rings.get(p)?.gone);
    return result;
  }

  private now(span: Span): Look {
    return this.past[span].at(-1)!;
  }

  private noiseOf(mags: Float32Array, span: Span): number {
    const per = SIZES[span] / this.rate;
    const some: number[] = [];
    for (let i = Math.floor(80 * per); i < 5000 * per; i += 4) some.push(mags[i]!);
    some.sort((a, b) => a - b);
    return (some[some.length >> 1] ?? 0) + 1e-7;
  }

  /** The loudest near a frequency, within some cents. */
  private peak(look: Look, span: Span, f: number, width = 0.016): number {
    const at = (f * SIZES[span]) / this.rate;
    const reach = Math.max(0.8, at * width);
    let most = 0;
    for (let i = Math.max(1, Math.round(at - reach)); i <= Math.round(at + reach) && i < look.mags.length; i++) most = Math.max(most, look.mags[i]!);
    return most;
  }

  /** How much each partial has grown, where it stands out from the noise and from what is beside it. */
  private growth(p: number, span = spanOf(p)): number[] {
    const now = this.now(span);
    const before = this.past[span][0]!;
    const out: number[] = [];
    for (let n = 1; n <= PARTIALS; n++) {
      const f = partial(p, n);
      if (f > this.rate * 0.45 || f > 6500) break;
      const a = this.peak(now, span, f);
      const b = this.peak(before, span, f);
      const semitone = (f * 0.0595 * SIZES[span]) / this.rate; // in bins
      const beside = semitone > 4 ? Math.min(this.peak(now, span, f * 0.957, 0.008), this.peak(now, span, f * 1.045, 0.008)) : 0;
      out.push(a > OVER_NOISE * now.noise && a > RISE * b && a > 1.6 * beside ? a - b : 0);
    }
    return out;
  }

  private struck(p: number, known: readonly number[], time: number): boolean {
    const ring = this.rings.get(p);
    if (ring && time - ring.at < STROKE_MS[spanOf(p)]) return false;
    if (ring && time - ring.at < 2500) {
      const base = this.base(p);
      if (base < 0.4 * ring.most || base < 10 * this.now(spanOf(p)).noise) return false; // only fading
      return base > (p > 79 ? 2 : p > 71 ? 1.7 : 1.4) * ring.least && ![12, 19, 24].some((d) => this.growthOf(p - d, known));
    }
    return this.fits(p, known) > 0;
  }

  private growthOf(q: number, known: readonly number[]): boolean {
    return q >= 33 && !known.includes(q) && this.fits(q, known) > 0;
  }

  /** The part of a note that only it has: its lowest partial, as far as a microphone hears it. */
  private base(p: number): number {
    const span = spanOf(p);
    return p < 45 ? this.loud(p) : this.peak(this.now(span), span, hz(p));
  }

  /** How well a note explains what has grown; 0 if it doesn't. */
  private fits(p: number, known: readonly number[]): number {
    const span = spanOf(p);
    const g = this.growth(p);
    const most = Math.max(0, ...g);
    if (most <= 0) return 0;
    const has = (n: number, share: number) => (g[n - 1] ?? 0) > share * most;
    const count = g.filter((x) => x > 0.03 * most).length;
    if (p < 45) {
      // Small microphones hardly hear the lowest partials
      if (count < 5 || [3, 5, 7].filter((n) => has(n, 0.04)).length < 2) return 0;
    } else {
      if (!has(1, p < 60 ? 0.06 : 0.2)) return 0;
      if (p < 84 && !(has(2, 0.02) || has(3, 0.02))) return 0;
      if (p < 60 && count < 4) return 0;
    }
    // The partials of a note an octave, a twelfth or two octaves above are every second, third or fourth of these
    for (const every of [2, 3, 4]) {
      let its = 0;
      let others = 0;
      g.forEach((x, i) => ((i + 1) % every ? (others += x) : (its += x)));
      if (others < 0.14 * its) return 0;
    }
    // One that far below has all of these partials, and more between them
    for (const [down, between] of [[12, [1, 3, 5]], [19, [1, 2, 4]], [24, [1, 2, 3]]] as const) {
      const q = p - down;
      if (q < LOWEST || known.includes(q)) continue;
      const below = this.growth(q, q < 50 ? "long" : span);
      const strong = (below[0] ?? 0) > 0.3 * most && q > 45;
      const several = between.filter((n) => (below[n - 1] ?? 0) > 0.1 * most).length >= 2;
      if ((strong || several) && !this.explained(q, strong ? [1] : between, known)) return 0;
    }
    // Of keys side by side it is the one that meets the peaks
    const here = this.meets(p, span);
    const far = p < 48 ? 4 : 1;
    for (let side = -far; side <= far; side++) {
      if (side && !known.includes(p + side) && this.meets(p + side, span) > (p < 48 ? 1.02 : 1.08) * here) return 0;
    }
    return g.reduce((a, b) => a + b, 0);
  }

  /** Whether these partials of a note come from other notes that are known to sound. */
  private explained(q: number, partials: readonly number[], known: readonly number[]): boolean {
    let own = 0;
    for (const n of partials) {
      const f = partial(q, n);
      if (!known.some((k) => [1, 2, 3, 4, 5, 6].some((m) => Math.abs(1200 * Math.log2(partial(k, m) / f)) < 60))) own++;
    }
    return own < Math.min(2, partials.length);
  }

  private meets(p: number, span: Span): number {
    const now = this.now(span);
    let sum = 0;
    for (let n = p < 48 ? 3 : 1; n <= (p < 48 ? 14 : p < 60 ? 6 : 3); n++) {
      const at = (partial(p, n) * SIZES[span]) / this.rate;
      const i = Math.floor(at);
      sum += Math.sqrt((now.mags[i] ?? 0) * (1 - (at - i)) + (now.mags[i + 1] ?? 0) * (at - i));
    }
    return sum;
  }

  private loud(p: number): number {
    const span = spanOf(p);
    let sum = 0;
    for (let n = 1; n <= 4; n++) sum += this.peak(this.now(span), span, partial(p, n));
    return sum;
  }

  private followRings(time: number, holding: readonly number[]): void {
    for (const [p, r] of this.rings) {
      if (time - r.at > 4000 && (r.gone || !holding.includes(p))) {
        this.rings.delete(p);
        continue;
      }
      const base = this.base(p);
      if (time - r.at <= STROKE_MS[spanOf(p)] - 40) {
        r.most = Math.max(r.most, base);
        continue;
      }
      r.least = Math.min(r.least, base);
      if (r.gone) continue;
      // Damped: much softer than a moment ago. Faded: lost in the noise.
      r.recent.push({ time, base });
      while (r.recent.length > 1 && r.recent[0]!.time < time - DAMP_MS) r.recent.shift();
      const lately = Math.max(...r.recent.map((x) => x.base));
      r.quiet = base < FADED * this.now(spanOf(p)).noise ? r.quiet + 1 : 0;
      if (r.recent.length > 2 && base < DAMPED * lately) r.gone = true;
      if (r.quiet >= FADED_LOOKS) r.gone = true;
    }
  }

  /** A clear stroke of a note nobody asked for, heard a few times in a row. */
  private other(known: readonly number[], expected: readonly number[], time: number): number | null {
    let best = 0;
    let found = 0;
    for (let p = 36; p <= HIGHEST - 6; p++) {
      const ring = this.rings.get(p);
      if (ring && time - ring.at < 1200) continue;
      const now = this.now(spanOf(p));
      if (this.peak(now, spanOf(p), hz(p)) < 14 * now.noise) continue;
      const fit = this.fits(p, []);
      if (fit > best) [best, found] = [fit, p];
    }
    // What could be a partial of a right note isn't held against anyone
    if (!found || known.some((e) => e === found || SHARED.includes(Math.abs(e - found)) || Math.abs(e - found) === 1)) {
      if (!expected.some((e) => Math.abs(e - found) === 1)) {
        this.suspect = null;
        return null;
      }
    }
    this.suspect = this.suspect?.pitch === found ? { pitch: found, count: this.suspect.count + 1 } : { pitch: found, count: 1 };
    if (this.suspect.count < 5) return null;
    this.suspect = null;
    this.quietUntil = time + 600;
    return found;
  }
}
