import { expect, it, vi } from "vitest";

import { event, signal } from "./signal";

it("tells the value now and at every change, until stopped", () => {
  const s = signal(1);
  const seen: number[] = [];
  const stop = s.watch((v) => seen.push(v));
  s.set(2);
  s.set(2);
  s.set(3);
  stop();
  s.set(4);
  expect(seen).toEqual([1, 2, 3]);
  expect(s.get()).toBe(4);
});

it("lets a watcher stop itself or add another while being told", () => {
  const s = signal(0);
  const late = vi.fn();
  const stop = s.watch((v) => {
    if (v !== 1) return;
    stop();
    s.watch(late);
  });
  s.set(1);
  s.set(2);
  expect(late.mock.calls).toEqual([[1], [2]]);
});

it("tells of events only while listened to", () => {
  const e = event();
  const run = vi.fn();
  const stop = e.on(run);
  e.emit();
  stop();
  e.emit();
  expect(run).toHaveBeenCalledOnce();
});
