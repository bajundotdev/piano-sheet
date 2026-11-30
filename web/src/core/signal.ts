// A value that tells whoever subscribed when it changes.

export interface Signal<T> {
  get(): T;
  set(next: T): void;
  /** Called now and after every change. Returns how to stop. */
  watch(run: (value: T) => void): () => void;
}

export function signal<T>(value: T): Signal<T> {
  const watchers = new Set<(value: T) => void>();
  return {
    get: () => value,
    set(next) {
      if (Object.is(next, value)) return;
      value = next;
      for (const run of [...watchers]) run(next);
    },
    watch(run) {
      watchers.add(run);
      run(value);
      return () => watchers.delete(run);
    },
  };
}

/** Something that happened, without a value. */
export function event(): { emit: () => void; on: (run: () => void) => () => void } {
  const runs = new Set<() => void>();
  return {
    emit: () => [...runs].forEach((run) => run()),
    on(run) {
      runs.add(run);
      return () => runs.delete(run);
    },
  };
}
