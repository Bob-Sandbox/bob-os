/** Where API calls go. `name` is the server name, for messages. */
export interface ApiTarget {
  url: string;
  token?: string;
  name?: string;
  /** Sent as `X-Bobos-Project`. */
  project?: string;
}

/** An error from the API, or from the attempt to reach it. */
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string,
    /** 2 for system faults (unreachable, 5xx), 1 for user errors. */
    public exitCode: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export type Query = Record<string, string | number | boolean | undefined>;

export interface RequestOptions {
  query?: Query;
  body?: unknown;
  signal?: AbortSignal;
  headers?: Record<string, string>;
  /**
   * Try the call again after a lost connection or a 429, 502, 503 or 504: at most 4 more times,
   * after 1, 2, 4 and 8 seconds, or after `Retry-After` (at most 60 seconds). Never after a 500. Only for a call that
   * is safe to repeat (docs/API.md section 3.7).
   */
  retry?: boolean;
  /** Give up on an answer after this many milliseconds; with `retry`, that counts as a lost connection. */
  timeoutMs?: number;
}

const RETRY_DELAYS_MS = [1000, 2000, 4000, 8000];
const RETRY_STATUS = new Set([429, 502, 503, 504]);
/** The longest pause that a `Retry-After` header gets. */
const RETRY_AFTER_MAX_MS = 60_000;

/** The pause that a `Retry-After` header asks for, in milliseconds (seconds or an HTTP date), at most 60 seconds. */
function retryAfterMs(value: string | null): number | undefined {
  if (!value) return undefined;
  if (/^\s*\d+\s*$/.test(value)) return Math.min(Number(value) * 1000, RETRY_AFTER_MAX_MS);
  const t = Date.parse(value);
  return Number.isNaN(t) ? undefined : Math.min(Math.max(0, t - Date.now()), RETRY_AFTER_MAX_MS);
}

export class ApiClient {
  /** The pause between automatic retries. Tests replace it. */
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms));

  constructor(public target: ApiTarget) {}

  url(path: string, query?: Query): string {
    const url = new URL(this.target.url + path);
    for (const [k, v] of Object.entries(query ?? {})) {
      if (v !== undefined) url.searchParams.set(k, String(v));
    }
    return url.toString();
  }

  headers(extra: Record<string, string> = {}): Record<string, string> {
    const h: Record<string, string> = { ...extra };
    if (this.target.token) h.Authorization = `Bearer ${this.target.token}`;
    if (this.target.project) h["X-Bobos-Project"] = this.target.project;
    return h;
  }

  async request<T = unknown>(method: string, path: string, opts: RequestOptions = {}): Promise<T> {
    for (let attempt = 0; ; attempt++) {
      const again = opts.retry === true && attempt < RETRY_DELAYS_MS.length;
      const timeout = opts.timeoutMs !== undefined ? AbortSignal.timeout(opts.timeoutMs) : undefined;
      let res: Response;
      try {
        res = await fetch(this.url(path, opts.query), {
          method,
          headers: this.headers({
            ...(opts.body !== undefined ? { "Content-Type": "application/json" } : {}),
            ...opts.headers,
          }),
          body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
          signal: opts.signal && timeout ? AbortSignal.any([opts.signal, timeout]) : (opts.signal ?? timeout),
        });
      } catch (err) {
        if (again && !opts.signal?.aborted) {
          await this.sleep(RETRY_DELAYS_MS[attempt]);
          continue;
        }
        throw unreachable(this.target.url, err);
      }
      if (again && RETRY_STATUS.has(res.status)) {
        await res.text().catch(() => "");
        await this.sleep(retryAfterMs(res.headers.get("retry-after")) ?? RETRY_DELAYS_MS[attempt]);
        continue;
      }
      if (res.status === 204) return undefined as T;
      const text = await res.text();
      let data: unknown = undefined;
      if (text) {
        try {
          data = JSON.parse(text);
        } catch {
          data = undefined;
        }
      }
      if (!res.ok) throw errorFromResponse(res.status, data, text);
      return data as T;
    }
  }

  get<T = unknown>(path: string, query?: Query): Promise<T> {
    return this.request<T>("GET", path, { query });
  }
  post<T = unknown>(path: string, body?: unknown, query?: Query): Promise<T> {
    return this.request<T>("POST", path, { body: body ?? {}, query });
  }
  put<T = unknown>(path: string, body?: unknown): Promise<T> {
    return this.request<T>("PUT", path, { body });
  }
  delete<T = unknown>(path: string): Promise<T> {
    return this.request<T>("DELETE", path);
  }
}

export function unreachable(url: string, err: unknown): ApiError {
  const cause = (err as { cause?: { code?: string } })?.cause?.code;
  const detail = cause ?? (err as Error)?.message ?? String(err);
  return new ApiError(
    `Cannot reach Bob OS at ${url} (${detail}). Is it running? Check with \`bobos status\`.`,
    0,
    "unreachable",
    2,
  );
}

export function errorFromResponse(status: number, data: unknown, text: string): ApiError {
  const e = (data as { error?: { code?: string; message?: string } } | undefined)?.error;
  // FastAPI's own errors use {"detail": ...}; show them readably too.
  const detail = (data as { detail?: unknown } | undefined)?.detail;
  let message = e?.message;
  if (!message && detail !== undefined) {
    message = typeof detail === "string" ? detail : JSON.stringify(detail);
  }
  if (!message) message = text.trim().slice(0, 500) || `HTTP ${status}`;
  return new ApiError(message, status, e?.code ?? `http_${status}`, status >= 500 ? 2 : 1);
}

export function enc(s: string): string {
  return encodeURIComponent(s);
}
