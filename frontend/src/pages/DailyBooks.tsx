import { Button, Tag } from '@carbon/react';
import { Download } from '@carbon/icons-react';
import { api } from '../api';
import { EquityChart, PnlBars } from '../charts';
import { Busy, ErrorNote, SimpleTable } from '../components';
import { eur, pnlClass, ts } from '../format';
import { useApi } from '../hooks';
import { useToast } from '../session';
import type { DailyBook } from '../types';

export function DailyBooks() {
  const toast = useToast();
  const books = useApi<DailyBook[]>('/api/daily-books', { limit: 400 }, 15000);
  const rows = books.data ?? [];
  const oldestFirst = [...rows].reverse();
  const download = () =>
    api.download('/api/daily-books/export', {}, 'daily-books.csv').catch(() => toast('error', 'Export failed'));
  return (
    <div>
      <h2 className="page-title">Daily books</h2>
      <p>Every trading day is closed flat, reconciled against the broker and then locked. A day that does not reconcile stays open and raises an alert.</p>
      <Busy loading={books.loading} />
      <ErrorNote message={books.error} />
      <div className="section">
        <h4>End-of-day equity</h4>
        <EquityChart points={oldestFirst.map((b) => ({ x: b.day, y: Number(b.closing_equity) }))} label="End-of-day equity" />
      </div>
      <div className="section">
        <h4>Net P&amp;L per day</h4>
        <PnlBars points={oldestFirst.map((b) => ({ x: b.day, y: Number(b.net_pnl) }))} label="Net P&L per day" />
      </div>
      <div className="toolbar">
        <Button kind="tertiary" size="sm" renderIcon={Download} onClick={download} disabled={rows.length === 0}>
          Export CSV
        </Button>
      </div>
      <SimpleTable
        title="Books"
        rows={rows}
        empty="No days booked yet."
        columns={[
          { header: 'Day', cell: (b) => b.day },
          { header: 'Data', cell: (b) => b.data_source },
          { header: 'Profile', cell: (b) => b.profile },
          { header: 'Opening', numeric: true, cell: (b) => eur(b.opening_equity) },
          { header: 'Gross', numeric: true, cell: (b) => eur(b.gross_pnl) },
          { header: 'Fees', numeric: true, cell: (b) => eur(b.fees) },
          { header: 'Net P&L', numeric: true, cell: (b) => <span className={pnlClass(b.net_pnl)}>{eur(b.net_pnl)}</span> },
          { header: 'Closing', numeric: true, cell: (b) => eur(b.closing_equity) },
          { header: 'Trades', numeric: true, cell: (b) => b.trades },
          { header: 'Reconciled', cell: (b) => <Tag type={b.reconciled ? 'green' : 'red'}>{b.reconciled ? 'yes' : 'no'}</Tag> },
          { header: 'Locked', cell: (b) => (b.locked ? 'yes' : 'no') },
          { header: 'Closed at', cell: (b) => ts(b.closed_at) },
        ]}
      />
    </div>
  );
}
