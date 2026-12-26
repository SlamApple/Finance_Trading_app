import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from './api';
import type { Notify } from './session';

export interface ApiState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

/** Fetch `path` (re-fetched when `query` changes) and optionally poll every `pollMs` (paused while the tab is hidden). */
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
    const timer = pollMs ? setInterval(() => !document.hidden && void load(), pollMs) : undefined;
    const onVisible = () => !document.hidden && pollMs && void load();
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      alive.current = false;
      if (timer) clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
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

export interface WorkerStatus {
  state: 'idle' | 'running' | 'finished' | 'stopped' | 'error';
  day: string | null;
  bars_done: number;
  bars_total: number;
  open_positions: number;
  equity: string | null;
  heartbeat: string | null;
  started_at: string | null;
  message: string;
  result: { status: string; net_pnl: string | null; fees: string | null; trades: number | null; reconciled: boolean; alerts: string[] } | null;
  explanation: { signals: number; accepted: number; rejected: number; top_reasons: { reason: string; count: number }[] } | null;
}

export interface WorkerControl {
  status: WorkerStatus | null;
  error: string | null;
  /** Counts finished runs, so pages can reload their data. */
  runs: number;
  start: () => void;
  stop: () => void;
}

const POLL_RUNNING_MS = 1000;
const POLL_IDLE_MS = 15000;

/** Auto trade worker: starts the latest trading day once when the user may act, then follows its progress. */
export function useWorker(enabled: boolean, notify: Notify): WorkerControl {
  const [status, setStatus] = useState<WorkerStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [runs, setRuns] = useState(0);
  const started = useRef(false);
  const previous = useRef<WorkerStatus['state'] | null>(null);
  const notifyRef = useRef(notify);
  notifyRef.current = notify;

  const apply = useCallback((s: WorkerStatus) => {
    setStatus(s);
    setError(null);
    if (previous.current === 'running' && s.state !== 'running') {
      setRuns((r) => r + 1);
      if (s.state === 'finished') notifyRef.current('success', 'Auto trade finished', s.message);
      else if (s.state === 'stopped') notifyRef.current('warning', 'Auto trade stopped', s.message);
      else if (s.state === 'error') notifyRef.current('error', 'Auto trade failed', s.message);
    }
    previous.current = s.state;
  }, []);

  const call = useCallback(
    (path: string) =>
      api
        .post<WorkerStatus>(path)
        .then(apply)
        .catch((e) => setError(errorText(e))),
    [apply],
  );
  const start = useCallback(() => void call('/api/worker/start'), [call]);
  const stop = useCallback(() => void call('/api/worker/stop'), [call]);

  useEffect(() => {
    if (enabled && !started.current) {
      started.current = true;
      start();
    }
  }, [enabled, start]);

  const running = status?.state === 'running';
  useEffect(() => {
    if (!enabled) return;
    const timer = setInterval(
      () => {
        if (!document.hidden) {
          api
            .get<WorkerStatus>('/api/worker')
            .then(apply)
            .catch(() => undefined);
        }
      },
      running ? POLL_RUNNING_MS : POLL_IDLE_MS,
    );
    return () => clearInterval(timer);
  }, [enabled, running, apply]);

  return { status, error, runs, start, stop };
}

/** Seconds since `busy` turned true (0 when idle); used for progress text on long requests. */
export function useElapsed(busy: boolean): number {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    setSeconds(0);
    if (!busy) return;
    const t0 = Date.now();
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [busy]);
  return seconds;
}

export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    const reasons = e.details?.reasons;
    return Array.isArray(reasons) ? `${e.message}: ${reasons.join('; ')}` : e.message;
  }
  return 'request failed';
}
