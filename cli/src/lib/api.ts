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

export class ApiClient {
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

  async request<T = unknown>(
    method: string,
    path: string,
    opts: { query?: Query; body?: unknown; signal?: AbortSignal } = {},
  ): Promise<T> {
    let res: Response;
    try {
      res = await fetch(this.url(path, opts.query), {
        method,
        headers: this.headers(
          opts.body !== undefined ? { "Content-Type": "application/json" } : {},
        ),
        body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
        signal: opts.signal,
      });
    } catch (err) {
      throw unreachable(this.target.url, err);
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
