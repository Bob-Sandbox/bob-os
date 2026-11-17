/**
 * Runs with input, and waits for the end of a turn (docs/API.md sections 3.2 to 3.5 and 3.11).
 * The loops take a clock, so that tests can check their pauses without waiting.
 */
import { readFileSync } from "node:fs";
import { ApiError, enc, type ApiClient } from "./api.js";
import { sleep, type Session } from "./events.js";
import { readStdin } from "./prompt.js";
import { cliVersion } from "./source.js";

export interface Run {
  id: string;
  deployment?: string;
  trigger: string;
  scheduled_at?: string | null;
  agent_version: number;
  session_id?: string | null;
  error?: { code: string; message: string; retryable?: boolean } | null;
  created_at: string;
  /** From the integration API on: whether a session started. A server from before it does not send it. */
  status?: "starting" | "started" | "failed";
  triggered_by?: { id: string; name: string } | null;
}

export interface WaitResult {
  outcome: string | null;
  error: { message: string } | null;
  session: Session;
}

export interface Clock {
  now(): number;
  sleep(ms: number): Promise<void>;
}

export const realClock: Clock = { now: () => Date.now(), sleep: (ms) => sleep(ms) };

/** How often and how long a `starting` run is read again; the pauses of `--retry`. */
export const STARTING_POLL_MS = 2000;
export const STARTING_LIMIT_MS = 3 * 60_000;
export const RETRY_FIRST_MS = 15_000;
export const RETRY_MAX_MS = 5 * 60_000;
/** The longest wait of one call: the server allows 50 seconds, the contract asks for 30. */
const WAIT_SECONDS = 30;

const UNITS: Record<string, number> = { s: 1000, m: 60_000, h: 3_600_000 };

/** `30s`, `15m`, `2h` in milliseconds. */
export function parseDuration(text: string, flag: string): number {
  const m = /^(\d+)(s|m|h)$/.exec(text.trim());
  if (!m) throw new Error(`Invalid ${flag} ${text}: use a whole number with s, m or h, for example 30s, 15m or 2h.`);
  return Number(m[1]) * UNITS[m[2]];
}

/** The rule of an `Idempotency-Key` (docs/API.md section 3.2). */
const IDEMPOTENCY_KEY = /^[A-Za-z0-9._:/#@+=-]{1,255}$/;

/**
 * A key that breaks the rule is an error before any call. Else `fetch` refuses some keys (such as
 * non-ASCII ones) before it sends anything, and that error would read as a lost connection.
 */
export function checkIdempotencyKey(key: string): void {
  if (!IDEMPOTENCY_KEY.test(key)) {
    throw new Error("Invalid --idempotency-key: use 1 to 255 characters of A-Z, a-z, 0-9 and . _ : / # @ + = -");
  }
}

/** The input of a run: a JSON object. Anything else is an error before any call. */
export function parseInput(text: string, source: string): Record<string, unknown> {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (err) {
    throw new Error(`${source} is not valid JSON: ${(err as Error).message}`);
  }
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${source} must be a JSON object, for example {"issue": {"number": 1}}.`);
  }
  return value as Record<string, unknown>;
}

/** The text of `--input-file`: a file, or standard input for `-`. */
export async function readInputFile(path: string): Promise<string> {
  try {
    return path === "-" ? await readStdin() : readFileSync(path, "utf8");
  } catch (err) {
    throw new Error(`Cannot read --input-file ${path}: ${(err as Error).message}`);
  }
}

/** The start state of a run. A server from before the integration API sends no `status`. */
export function runStatus(run: Run): "starting" | "started" | "failed" {
  return run.status ?? (run.session_id ? "started" : run.error ? "failed" : "starting");
}

/** Read a `starting` run every 2 seconds until it is `started` or `failed`, for at most 3 minutes. */
export async function settleRun(client: ApiClient, name: string, run: Run, clock: Clock = realClock): Promise<Run> {
  const end = clock.now() + STARTING_LIMIT_MS;
  while (run.status === "starting" && clock.now() < end) {
    await clock.sleep(STARTING_POLL_MS);
    run = await client.request<Run>("GET", `/v1/deployments/${enc(name)}/runs/${enc(run.id)}`, { retry: true });
  }
  return run;
}

/**
 * Start a run with `POST .../runs`, the input and the key, and read it until it settles. With
 * `retryMs`, a run that failed with `error.retryable` is sent again, with the same key and input,
 * after 15 seconds, then after twice the pause up to 5 minutes, while the next try starts within
 * `retryMs`. Returns the last run.
 */
export async function startRun(
  client: ApiClient,
  name: string,
  opts: { input?: Record<string, unknown>; key: string; retryMs?: number; clock?: Clock; note?: (line: string) => void },
): Promise<Run> {
  const clock = opts.clock ?? realClock;
  const end = clock.now() + (opts.retryMs ?? 0);
  let pause = RETRY_FIRST_MS;
  for (;;) {
    let run: Run;
    try {
      run = await client.request<Run>("POST", `/v1/deployments/${enc(name)}/runs`, {
        body: opts.input !== undefined ? { input: opts.input } : {},
        headers: { "Idempotency-Key": opts.key },
        retry: true,
      });
    } catch (err) {
      if (err instanceof ApiError && err.status === 405) {
        err.message = `The server has no run call with input (${err.message}). --input, --input-file, --idempotency-key, --retry and --wait need a newer Bob OS, of the release of this CLI (${cliVersion()}) or later.`;
      }
      throw err;
    }
    run = await settleRun(client, name, run, clock);
    if (runStatus(run) !== "failed" || !run.error?.retryable || clock.now() + pause > end) return run;
    opts.note?.(`The run failed: ${run.error.message} (${run.error.code}). Trying again in ${pause / 1000} seconds.`);
    await clock.sleep(pause);
    pause = Math.min(pause * 2, RETRY_MAX_MS);
  }
}

/**
 * Call `GET /v1/sessions/{id}/wait` until `outcome` is not null, or until `timeoutMs` passes
 * (default: no limit). Each call waits at most 30 seconds, or what is left of `timeoutMs`.
 */
export async function waitForOutcome(
  client: ApiClient,
  id: string,
  opts: { timeoutMs?: number; clock?: Clock } = {},
): Promise<{ result: WaitResult; timedOut: boolean }> {
  const clock = opts.clock ?? realClock;
  const end = opts.timeoutMs === undefined ? undefined : clock.now() + opts.timeoutMs;
  for (;;) {
    const left = end === undefined ? Infinity : Math.max(0, end - clock.now());
    const seconds = Math.min(WAIT_SECONDS, Math.floor(left / 1000));
    let result: WaitResult;
    try {
      result = await client.request<WaitResult>("GET", `/v1/sessions/${enc(id)}/wait`, {
        query: { timeout: seconds },
        retry: true,
        timeoutMs: (seconds + 15) * 1000,
      });
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) throw await noWaitCall(client, id, err);
      throw err;
    }
    if (result.outcome != null) return { result, timedOut: false };
    if (end !== undefined && (seconds === 0 || clock.now() >= end)) return { result, timedOut: true };
  }
}

/**
 * A 404 from the wait call: an unknown session, or a server from before the wait call. When the
 * session is there, the server has no wait call: say which release it is and which one it needs.
 */
async function noWaitCall(client: ApiClient, id: string, notFound: ApiError): Promise<Error> {
  try {
    await client.get(`/v1/sessions/${enc(id)}`);
  } catch {
    return notFound;
  }
  let version = "unknown";
  try {
    version = (await client.get<{ version?: string }>("/v1/health")).version ?? version;
  } catch {
    // The release stays unknown.
  }
  return new ApiError(
    `Bob OS at ${client.target.url} is release ${version}, which has no wait call. \`bobos sessions wait\` needs a newer Bob OS, of the release of this CLI (${cliVersion()}) or later.`,
    404,
    "not_found",
    1,
  );
}

/** The exit code of a wait: 0 completed, 3 awaiting approval, 4 another outcome, 5 timed out. */
export function waitExitCode(result: WaitResult, timedOut: boolean): number {
  if (timedOut) return 5;
  if (result.outcome === "completed") return 0;
  if (result.outcome === "awaiting_approval") return 3;
  return 4;
}
