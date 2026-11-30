// Per-device preferences. Private windows may refuse storage, so nothing may depend on it.

export const store = {
  get: (k: string): string | null => {
    try { return localStorage.getItem(k); } catch { return null; }
  },
  set: (k: string, v: string): void => {
    try { localStorage.setItem(k, v); } catch { /* private mode */ }
  },
};
