import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import type { Api } from "./api";

export const ApiContext = createContext<Api | null>(null);

export function useApi(): Api {
  const api = useContext(ApiContext);
  if (!api) throw new Error("useApi outside ApiContext");
  return api;
}

export interface AsyncState<T> {
  data: T | undefined;
  error: Error | undefined;
  loading: boolean;
  reload: () => void;
}

/**
 * Load data, and load it again every `pollMs` while `poll` is true. The last good data stays
 * on screen while a reload runs or fails.
 */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[], opts: { pollMs?: number; poll?: boolean } = {}): AsyncState<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<Error>();
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const reload = useCallback(() => setTick((t) => t + 1), []);

  const key = JSON.stringify(deps);
  const lastKey = useRef(key);

  useEffect(() => {
    let live = true;
    if (lastKey.current !== key) {
      lastKey.current = key; // a new key (other deps) clears the old data
      setData(undefined);
    }
    setLoading(true);
    fnRef.current().then(
      (d) => {
        if (!live) return;
        setData(d);
        setError(undefined);
        setLoading(false);
      },
      (e: unknown) => {
        if (!live) return;
        setError(e instanceof Error ? e : new Error(String(e)));
        setLoading(false);
      },
    );
    return () => {
      live = false;
    };
  }, [key, tick]);

  useEffect(() => {
    if (!opts.pollMs || opts.poll === false) return;
    const id = setInterval(() => {
      if (document.visibilityState !== "hidden") reload();
    }, opts.pollMs);
    return () => clearInterval(id);
  }, [opts.pollMs, opts.poll, reload]);

  // After a failed load the error shows alone: no spinner on every retry of the poll.
  return { data, error, loading: loading && data === undefined && error === undefined, reload };
}

/** Run an action; keep its error and whether it runs. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const run = useCallback(async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true);
    setError(undefined);
    try {
      return await fn();
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
      return undefined;
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, run, setError };
}
