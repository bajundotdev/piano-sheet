import { beforeEach, expect, it, vi } from "vitest";

/** Enough of an <audio> element: its clock runs while it plays; a seek lands and play() starts at once. */
class FakeMedia extends EventTarget {
  src = "";
  id = "";
  preload = "";
  muted = false;
  preservesPitch = true;
  playbackRate = 1;
  paused = true;
  isConnected = false;
  private at = 0;
  private since = 0;
  get currentTime(): number {
    return this.paused ? this.at : this.at + ((performance.now() - this.since) / 1000) * this.playbackRate;
  }
  set currentTime(v: number) {
    this.at = v;
    this.since = performance.now();
    queueMicrotask(() => this.dispatchEvent(new Event("seeked")));
  }
  play(): Promise<void> {
    if (this.paused) {
      this.since = performance.now();
      this.paused = false;
      this.dispatchEvent(new Event("play"));
    }
    return Promise.resolve();
  }
  pause(): void {
    if (this.paused) return;
    this.at = this.currentTime;
    this.paused = true;
    this.dispatchEvent(new Event("pause"));
  }
  load(): void {}
  removeAttribute(name: string): void {
    if (name === "src") this.src = "";
  }
  replaceWith(): void {}
}

const dom = { el: { audio: new FakeMedia() as unknown as HTMLAudioElement } };
vi.mock("../core/dom", () => dom);

const { handOver } = await import("./handover");
const { onAudio } = await import("../core/audioel");

const settle = () => new Promise((r) => setTimeout(r, 300));
const fake = (a: HTMLAudioElement) => a as unknown as FakeMedia;

let old: FakeMedia;
let made: FakeMedia[];
const make = () => {
  const m = new FakeMedia();
  made.push(m);
  return m as unknown as HTMLAudioElement;
};

beforeEach(async () => {
  old = new FakeMedia();
  old.src = "old.wav";
  dom.el.audio = old as unknown as HTMLAudioElement;
  await old.play();
  old.currentTime = 12;
  old.playbackRate = 0.8;
  made = [];
});

it("plays the new mix in step, unheard, then puts it in the old one's place", async () => {
  const paused = vi.fn();
  onAudio("pause", paused);
  let gap = Infinity;
  const done = vi.fn(() => (gap = Math.abs(made[0]!.currentTime - old.currentTime)));
  handOver("new.wav", make, done);
  const next = made[0]!;
  expect(next.muted).toBe(true);
  next.dispatchEvent(new Event("canplay"));
  await settle();
  expect(done).toHaveBeenCalledWith(true);
  expect(dom.el.audio).toBe(next);
  expect(next.src).toBe("new.wav");
  expect(next.muted).toBe(false);
  expect(next.paused).toBe(false);
  expect(gap).toBeLessThan(0.025); // in step with the old one as it takes over
  expect(next.currentTime).toBeGreaterThan(12);
  expect(next.playbackRate).toBe(0.8);
  // the old one is silent, and its listeners went with the element
  expect(old.paused).toBe(true);
  expect(old.src).toBe("");
  expect(paused).not.toHaveBeenCalled();
  next.pause();
  expect(paused).toHaveBeenCalledOnce();
});

it("lets a later change replace one still on its way", async () => {
  const first = vi.fn();
  const second = vi.fn();
  handOver("a.wav", make, first);
  handOver("b.wav", make, second);
  made[0]!.dispatchEvent(new Event("canplay"));
  made[1]!.dispatchEvent(new Event("canplay"));
  await settle();
  expect(first).not.toHaveBeenCalled();
  expect(made[0]!.src).toBe("");
  expect(second).toHaveBeenCalledWith(true);
  expect(fake(dom.el.audio).src).toBe("b.wav");
});

it("keeps the old mix playing when the new one can't load", async () => {
  const done = vi.fn();
  handOver("broken.wav", make, done);
  made[0]!.dispatchEvent(new Event("error"));
  await settle();
  expect(done).toHaveBeenCalledWith(false);
  expect(dom.el.audio).toBe(old);
  expect(old.paused).toBe(false);
});

it("takes over where the old one was paused", async () => {
  const done = vi.fn();
  handOver("new.wav", make, done);
  old.pause();
  old.currentTime = 30;
  made[0]!.dispatchEvent(new Event("canplay"));
  await settle();
  expect(done).toHaveBeenCalledWith(true);
  const next = fake(dom.el.audio);
  expect(next).toBe(made[0]);
  expect(next.paused).toBe(true);
  expect(next.currentTime).toBe(30);
});
