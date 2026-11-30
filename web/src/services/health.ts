// Whether the piano sound and the ROG are there.

import { signal } from "../core/signal";
import { api } from "./api";
import type { AiWorkerStatus, Health } from "./types";

export interface Status {
  soundfont: boolean;
  expressive: boolean;
  worker: AiWorkerStatus | null;
  checking: boolean;
}

export const status = signal<Status | null>(null);
const RETRY_MS = 5000;

const merge = (part: Partial<Status>): void => {
  status.set({ ...(status.get() ?? { soundfont: false, expressive: true, worker: null, checking: false }), ...part });
};

/** Asks until the piano sound is there. */
export async function loadHealth(): Promise<void> {
  try {
    const health = await api<Health>("/api/health");
    merge({ soundfont: health.soundfont.ready, expressive: health.expressive !== false, worker: health.aiWorker ?? null });
    if (!health.soundfont.ready) setTimeout(() => void loadHealth(), RETRY_MS);
  } catch {
    setTimeout(() => void loadHealth(), RETRY_MS);
  }
}

export async function checkWorker(): Promise<void> {
  if (status.get()?.checking) return;
  merge({ checking: true });
  try {
    merge({ worker: await api.aiStatus(), checking: false });
  } catch {
    const worker = status.get()?.worker;
    merge({ worker: worker ? { ...worker, online: false } : null, checking: false });
  }
}

/** What to say about the ROG. */
export function describeWorker(w: AiWorkerStatus | null, checking = false): { tone: "ok" | "warm" | "off"; text: string; detail: string; title: string } {
  if (checking) return { tone: "off", text: "Checking ROG GPU…", detail: "", title: "" };
  if (w?.configured && w.online) {
    const ms = w.latencyMs != null ? ` (${Math.round(w.latencyMs)} ms)` : "";
    const parts = [w.gpu, w.models?.length ? w.models.join(", ") : null].filter(Boolean);
    return { tone: "ok", text: `ROG GPU · Online${ms}`, detail: parts.join(" · "), title: [w.url, ...parts].filter(Boolean).join(" · ") };
  }
  if (w?.configured) {
    return {
      tone: "warm",
      text: "Local engine (ROG offline)",
      detail: "Using local partitura rules",
      title: [w.url, w.error].filter(Boolean).join(" — ") || "ROG GPU worker unreachable; using local fallback",
    };
  }
  return { tone: "off", text: "Local engine", detail: "Set ROG_AI_URL for remote GPU OMR & phrasing", title: "" };
}
