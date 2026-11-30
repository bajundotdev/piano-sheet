import { afterEach, beforeEach, expect, it, vi } from "vitest";

/** An audio engine that obeys the rules of browsers: it starts only within a gesture. */
let gesture = false;
let frozen = false;
let contexts: FakeContext[] = [];
let started: { context: FakeContext; gain: number }[] = [];

class FakeContext extends EventTarget {
  state = gesture ? "running" : "suspended";
  destination = {};
  private born = Date.now();
  private waiting: (() => void)[] = [];
  closed = false;
  constructor() {
    super();
    contexts.push(this);
  }
  get currentTime() {
    return this.state === "running" && !frozen ? (Date.now() - this.born) / 1000 : 0;
  }
  resume() {
    if (gesture && this.state !== "running") {
      this.state = "running";
      this.waiting.forEach((f) => f());
      this.dispatchEvent(new Event("statechange"));
    }
    return this.state === "running" ? Promise.resolve() : new Promise<void>((r) => this.waiting.push(r));
  }
  close() {
    this.closed = true;
    return Promise.resolve();
  }
  decodeAudioData = async () => ({ duration: 5 });
  createGain() {
    const g = { gain: { value: 0, setValueAtTime: (v: number) => (g.gain.value = v), exponentialRampToValueAtTime: () => undefined }, connect: (x: unknown) => x, disconnect: () => undefined };
    return g;
  }
  createBufferSource() {
    let gain: { gain: { value: number } };
    return {
      buffer: null,
      connect: (x: typeof gain) => (gain = x),
      disconnect: () => undefined,
      addEventListener: () => undefined,
      start: () => started.push({ context: this, gain: gain.gain.value }),
      stop: () => undefined,
    };
  }
}

const page = new EventTarget();
let answer = async (): Promise<unknown> => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(8) });
let audition: typeof import("./audition");

beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetModules();
  [gesture, frozen, contexts, started] = [false, false, [], []];
  answer = async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(8) });
  vi.stubGlobal("AudioContext", FakeContext);
  vi.stubGlobal("fetch", () => answer());
  vi.stubGlobal("addEventListener", page.addEventListener.bind(page));
  audition = await import("./audition");
  audition.initAudio();
});
afterEach(() => vi.useRealTimers());

const settle = (ms = 50) => vi.advanceTimersByTimeAsync(ms);
const lift = () => {
  gesture = true;
  page.dispatchEvent(new Event("pointerup"));
  gesture = false;
};

it("plays the first touch when the finger lifts, which is when a browser allows sound", async () => {
  void audition.playNotes([60]);
  await settle();
  expect(started).toHaveLength(0);
  lift();
  await settle();
  expect(started).toHaveLength(1);
});

it("plays every later touch as the finger goes down", async () => {
  lift();
  void audition.playNotes([60]);
  await settle();
  void audition.playNotes([62]);
  await settle();
  expect(started).toHaveLength(2);
});

it("doesn't play a press that has long gone", async () => {
  void audition.playNotes([60]);
  await settle(4000);
  lift();
  await settle();
  expect(started).toHaveLength(0);
});

it("starts again when the sound was interrupted", async () => {
  lift();
  contexts[0]!.state = "interrupted";
  lift();
  void audition.playNotes([60]);
  await settle();
  expect(contexts[0]!.state).toBe("running");
  expect(started).toHaveLength(1);
});

it("takes a new engine when the old one stands still, e.g. after the speaker changed", async () => {
  lift();
  await settle();
  frozen = true;
  gesture = true;
  void audition.playNotes([60]);
  await settle(100);
  frozen = false; // only the old one is stuck
  Object.defineProperty(contexts[0], "currentTime", { get: () => 0 });
  await settle(600);
  expect(contexts).toHaveLength(2);
  expect(contexts[0]!.closed).toBe(true);
  expect(started.at(-1)!.context).toBe(contexts[1]);
});

it("says when a note can't be loaded", async () => {
  lift();
  answer = async () => ({ ok: false });
  await expect(Promise.all([audition.playNotes([60]), settle()]).then(([r]) => r)).resolves.toBe(false);
  expect(started).toHaveLength(0);
});

it("is about as loud as the playback, and a chord doesn't clip", async () => {
  lift();
  void audition.playNotes([60]);
  await settle();
  expect(started[0]!.gain).toBeGreaterThan(1.5);
  started = [];
  void audition.playNotes([48, 52, 55, 60, 64, 67]);
  await settle();
  expect(started.reduce((sum, s) => sum + s.gain * 0.22, 0)).toBeLessThan(1);
});
