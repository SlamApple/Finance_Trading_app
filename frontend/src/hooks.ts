import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from './api';

export interface ApiState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

/** Fetch `path` (re-fetched when `query` changes) and optionally poll every `pollMs`. */
export function useApi<T>(path: string, query?: Record<string, string | number | undefined | null>, pollMs?: number): ApiState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const queryKey = JSON.stringify(query ?? {});
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const result = await api.get<T>(path, JSON.parse(queryKey));
      if (alive.current) {
        setData(result);
        setError(null);
      }
    } catch (e) {
      if (alive.current) setError(e instanceof ApiError ? e.message : 'request failed');
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [path, queryKey]);

  useEffect(() => {
    alive.current = true;
    setLoading(true);
    void load();
    const timer = pollMs ? setInterval(() => void load(), pollMs) : undefined;
    return () => {
      alive.current = false;
      if (timer) clearInterval(timer);
    };
  }, [load, pollMs]);

  return { data, error, loading, reload: () => void load() };
}

export interface DayRun {
  day: string;
  status: string;
  net_pnl?: string;
  fees?: string;
  trades?: number;
  reconciled?: boolean;
  alerts?: string[];
}

export interface AutoTrade {
  state: 'idle' | 'running' | 'done' | 'error';
  rows: DayRun[] | null;
  equity: string | null;
  error: string | null;
  /** Counts finished runs, so pages can reload their data. */
  runs: number;
}

/** Auto trade: once per page load, as soon as the user may act, simulate the latest trading day (booked days are skipped). */
export function useAutoTrade(enabled: boolean): AutoTrade {
  const [auto, setAuto] = useState<AutoTrade>({ state: 'idle', rows: null, equity: null, error: null, runs: 0 });
  const started = useRef(false);

  useEffect(() => {
    if (!enabled || started.current) return;
    started.current = true;
    setAuto((a) => ({ ...a, state: 'running' }));
    api
      .post<{ results: DayRun[]; equity: string }>('/api/simulation/auto')
      .then((r) => setAuto((a) => ({ state: 'done', rows: r.results, equity: r.equity, error: null, runs: a.runs + 1 })))
      .catch((e) => setAuto((a) => ({ ...a, state: 'error', error: errorText(e), runs: a.runs + 1 })));
  }, [enabled]);

  return auto;
}

export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    const reasons = e.details?.reasons;
    return Array.isArray(reasons) ? `${e.message}: ${reasons.join('; ')}` : e.message;
  }
  return 'request failed';
}
