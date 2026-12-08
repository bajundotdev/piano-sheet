import type { AiWorkerStatus, Rendered } from "./types";

export class ApiError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ApiError";
  }
}

/** One entry of a validation error's list. */
const messageOf = (d: unknown): string => {
  const msg = (d as { msg?: unknown } | null)?.msg;
  return typeof msg === "string" ? msg : JSON.stringify(d);
};

/** fetch + JSON with FastAPI's `detail` turned into a readable message. */
async function request<T>(path: string, opts: RequestInit = {}): Promise<T> {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let detail: unknown = `${res.status} ${res.statusText}`;
    try {
      detail = ((await res.json()) as { detail?: unknown }).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map(messageOf).join(" ") : JSON.stringify(detail));
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

export interface RenderParams {
  transpose: number;
  width: number;
  scale: number;
  clefs?: string;
  expressive?: boolean;
  layout?: string;
}

export interface MixParams {
  transpose?: number;
  mute?: number[];
  /** Volume per staff in percent, only those below 100. */
  levels?: Record<number, number>;
  expressive?: boolean;
  download?: boolean;
}

function buildMixQuery(opts: MixParams = {}): string {
  const p = new URLSearchParams();
  if (opts.transpose) p.set("transpose", String(opts.transpose));
  if (opts.mute?.length) p.set("mute", opts.mute.join(","));
  const levels = Object.entries(opts.levels ?? {}).map(([n, v]) => `${n}:${v}`);
  if (levels.length) p.set("levels", levels.join(","));
  if (opts.expressive === false) p.set("expressive", "false");
  if (opts.download) p.set("download", "true");
  const s = p.toString();
  return s ? `?${s}` : "";
}

export function renderScore(id: string, q: RenderParams, signal?: AbortSignal): Promise<Rendered> {
  const params = new URLSearchParams({
    transpose: String(q.transpose),
    width: String(q.width),
    scale: String(q.scale),
  });
  if (q.clefs) params.set("clefs", q.clefs);
  if (q.expressive === false) params.set("expressive", "false");
  if (q.layout) params.set("layout", q.layout);
  return request<Rendered>(`/api/scores/${encodeURIComponent(id)}/render?${params}`, { signal });
}

export const audioUrl = (id: string, opts: MixParams = {}): string =>
  `/api/scores/${encodeURIComponent(id)}/audio.wav${buildMixQuery(opts)}`;

/** Every staff on its own, for mixing while it plays; see app/stems.py. */
export const stemsUrl = (id: string, opts: { transpose?: number; expressive?: boolean } = {}): string => {
  const p = new URLSearchParams();
  if (opts.transpose) p.set("transpose", String(opts.transpose));
  if (opts.expressive === false) p.set("expressive", "false");
  const q = p.toString();
  return `/api/scores/${encodeURIComponent(id)}/stems.wav${q ? `?${q}` : ""}`;
};

export const midiUrl = (id: string, opts: MixParams = {}): string =>
  `/api/scores/${encodeURIComponent(id)}/score.mid${buildMixQuery(opts)}`;

export const aiStatus = (): Promise<AiWorkerStatus> => request<AiWorkerStatus>("/api/ai/status");

export const api = Object.assign(request, {
  render: renderScore,
  audioUrl,
  stemsUrl,
  midiUrl,
  aiStatus,
});

export const postJson = <T>(path: string, body: unknown, method = "POST"): Promise<T> =>
  request<T>(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
