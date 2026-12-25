import {
  InlineLoading,
  InlineNotification,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeader,
  TableRow,
  Tile,
} from '@carbon/react';
import type { ReactNode } from 'react';
import { pnlClass } from './format';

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

export function ErrorNote({ message }: { message: string | null }) {
  if (!message) return null;
  return <InlineNotification kind="error" title="Error" subtitle={message} hideCloseButton lowContrast />;
}

export function Busy({ loading }: { loading: boolean }) {
  return loading ? <InlineLoading description="Loading…" /> : null;
}

/** Minimal inline-SVG line chart (no chart library needed). */
export function Sparkline({ values, label }: { values: number[]; label: string }) {
  if (values.length < 2) return <p>Not enough data for a chart yet.</p>;
  const w = 600;
  const h = 120;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * w},${h - 8 - ((v - min) / span) * (h - 16)}`).join(' ');
  return (
    <svg className="spark" viewBox={`0 0 ${w} ${h}`} role="img" aria-label={label} preserveAspectRatio="none">
      <polyline points={pts} fill="none" stroke="var(--cds-link-primary, #0f62fe)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function Disclaimer({ text }: { text: string }) {
  return <div className="disclaimer-footer">{text}</div>;
}

export const DISCLAIMER_TEXT =
  'Trading involves the risk of losing money. Profit is NOT guaranteed. Backtest and paper-trading results do not predict live results. Not investment or tax advice.';
