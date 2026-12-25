import { Tag } from '@carbon/react';
import { Busy, ErrorNote, SimpleTable, Sparkline } from '../components';
import { eur, pnlClass, ts } from '../format';
import { useApi } from '../hooks';
import type { DailyBook } from '../types';

export function DailyBooks() {
  const books = useApi<DailyBook[]>('/api/daily-books', { limit: 400 }, 15000);
  const rows = books.data ?? [];
  return (
    <div>
      <h2 className="page-title">Daily books</h2>
      <p>Every trading day is closed flat, reconciled against the broker and then locked. A day that does not reconcile stays open and raises an alert.</p>
      <Busy loading={books.loading} />
      <ErrorNote message={books.error} />
      <div className="section">
        <Sparkline values={[...rows].reverse().map((b) => Number(b.closing_equity))} label="End-of-day equity" />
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
