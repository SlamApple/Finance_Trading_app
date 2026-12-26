import {
  Button,
  InlineLoading,
  InlineNotification,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeader,
  TableRow,
  Tag,
  Tile,
  ToastNotification,
} from '@carbon/react';
import type { ReactNode } from 'react';
import { eur, pnlClass, plainReason } from './format';
import type { WorkerControl } from './hooks';

export interface Column<T> {
  header: string;
  cell: (row: T) => ReactNode;
  numeric?: boolean;
}

export function SimpleTable<T>({ columns, rows, empty = 'No data.', title }: { columns: Column<T>[]; rows: T[]; empty?: string; title?: string }) {
  return (
    <TableContainer title={title}>
      <Table size="md" useZebraStyles aria-label={title ?? 'table'}>
        <TableHead>
          <TableRow>
            {columns.map((c) => (
              <TableHeader key={c.header} className={c.numeric ? 'num' : undefined}>
                {c.header}
              </TableHeader>
            ))}
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.length === 0 ? (
            <TableRow>
              <TableCell colSpan={columns.length}>{empty}</TableCell>
            </TableRow>
          ) : (
            rows.map((row, i) => (
              <TableRow key={i}>
                {columns.map((c) => (
                  <TableCell key={c.header} className={c.numeric ? 'num' : undefined}>
                    {c.cell(row)}
                  </TableCell>
                ))}
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

export function Stat({ label, value, tone }: { label: string; value: ReactNode; tone?: string | number | null }) {
  return (
    <Tile>
      <div className="tile-label">{label}</div>
      <div className={`tile-value ${tone !== undefined ? pnlClass(tone) : ''}`}>{value}</div>
    </Tile>
  );
}

const clock = (iso: string | null) => (iso ? iso.slice(11, 19) : '–');

/** Status strip for the auto trade worker that starts when the dashboard opens. */
export function WorkerBanner({ worker, canRun }: { worker: WorkerControl; canRun: boolean }) {
  const s = worker.status;
  if (!s && !worker.error) return null;
  const running = s?.state === 'running';
  const tone = worker.error && !s ? 'error' : (s?.state ?? 'idle');
  let text: ReactNode;
  if (worker.error && (!s || s.state === 'idle')) text = `Auto trade not started: ${worker.error}`;
  else if (!s) text = null;
  else if (s.state === 'running')
    text = (
      <>
        Auto trade running for {s.day}: bar {s.bars_done} of ~{s.bars_total} · {s.open_positions} open · equity {eur(s.equity)} · heartbeat {clock(s.heartbeat)}
      </>
    );
  else if (s.state === 'error') text = s.message;
  else if (s.result)
    text = (
      <>
        {s.state === 'stopped' ? 'Auto trade stopped' : 'Auto trade finished'} for {s.day}: {s.result.trades ?? 0} trades, net P&amp;L{' '}
        <strong className={pnlClass(s.result.net_pnl)}>{eur(s.result.net_pnl)}</strong>, equity {eur(s.equity)}
      </>
    );
  else text = s.message || 'Auto trade: nothing to run.';
  const why = s?.state !== 'running' && s?.result?.trades === 0 ? s.explanation : null;
  return (
    <div className={`autotrade autotrade--${tone}`} role="status">
      <div className="autotrade-row">
        <span className="autotrade-dot" aria-hidden="true" />
        <span className="autotrade-text">{text}</span>
        {canRun &&
          (running ? (
            <Button kind="danger--tertiary" size="sm" onClick={worker.stop}>
              Stop and flatten
            </Button>
          ) : (
            <Button kind="tertiary" size="sm" onClick={worker.start}>
              Run again
            </Button>
          ))}
      </div>
      {running && s && <progress className="autotrade-progress" max={s.bars_total} value={Math.min(s.bars_done, s.bars_total)} aria-label="Auto trade progress" />}
      {why && (
        <p className="autotrade-why">
          No trades: {why.signals} signals were found, {why.accepted} passed the cost and risk checks.
          {why.top_reasons[0] && <> Most common reason: {plainReason(why.top_reasons[0].reason)}</>}
          {why.signals === 0 && ' No strategy produced a signal on this day.'}
        </p>
      )}
    </div>
  );
}

export interface ToastItem {
  id: number;
  kind: 'success' | 'error' | 'info' | 'warning';
  title: string;
  subtitle?: string;
}

export function ToastHost({ toasts, dismiss }: { toasts: ToastItem[]; dismiss: (id: number) => void }) {
  if (toasts.length === 0) return null;
  return (
    <div className="toast-host" aria-live="polite">
      {toasts.map((t) => (
        <ToastNotification key={t.id} kind={t.kind} title={t.title} subtitle={t.subtitle} lowContrast onClose={() => { dismiss(t.id); return false; }} />
      ))}
    </div>
  );
}

export function ErrorNote({ message }: { message: string | null }) {
  if (!message) return null;
  return <InlineNotification kind="error" title="Error" subtitle={message} hideCloseButton lowContrast />;
}

/** Loading indicator; with `seconds` it shows how long a long request has been running. */
export function Busy({ loading, seconds, what = 'Loading' }: { loading: boolean; seconds?: number; what?: string }) {
  if (!loading) return null;
  const suffix = seconds && seconds > 0 ? ` (${seconds} s)` : '';
  return <InlineLoading description={`${what}…${suffix}`} />;
}

export function RejectTag({ reason }: { reason: string }) {
  return (
    <Tag type="red" title={reason}>
      {plainReason(reason)}
    </Tag>
  );
}

export function Disclaimer({ text }: { text: string }) {
  return <div className="disclaimer-footer">{text}</div>;
}

export const DISCLAIMER_TEXT =
  'Trading involves the risk of losing money. Profit is NOT guaranteed. Backtest and paper-trading results do not predict live results. Not investment or tax advice.';
