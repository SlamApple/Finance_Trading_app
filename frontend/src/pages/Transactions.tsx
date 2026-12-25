import { Button, Pagination, Select, SelectItem, Tag, TextInput } from '@carbon/react';
import { useState } from 'react';
import { api } from '../api';
import { Busy, ErrorNote, SimpleTable, Stat } from '../components';
import { eur, num, pnlClass, ts } from '../format';
import { errorText, useApi } from '../hooks';
import type { LedgerRow, LedgerTotals } from '../types';

interface Page {
  rows: LedgerRow[];
  totals: LedgerTotals;
}

export function Transactions() {
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [symbol, setSymbol] = useState('');
  const [side, setSide] = useState('');
  const [strategy, setStrategy] = useState('');
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(50);
  const [error, setError] = useState<string | null>(null);

  const filters = { start, end, symbol, side, strategy };
  const data = useApi<Page>('/api/transactions', { ...filters, limit: size, offset: (page - 1) * size });
  const reset = <T,>(set: (v: T) => void) => (v: T) => { set(v); setPage(1); };
  const t = data.data?.totals;

  const download = async (format: 'csv' | 'xlsx') => {
    setError(null);
    try {
      await api.download('/api/transactions/export', { ...filters, format }, `transactions.${format}`);
    } catch (e) {
      setError(errorText(e));
    }
  };

  return (
    <div>
      <h2 className="page-title">Transactions</h2>
      <p>One row per executed fill with its exact timestamp (Europe/Berlin), fees and realized result. The ledger is append-only.</p>
      <div className="toolbar">
        <TextInput id="tx-start" type="date" labelText="From" value={start} onChange={(e) => reset(setStart)(e.target.value)} />
        <TextInput id="tx-end" type="date" labelText="To" value={end} onChange={(e) => reset(setEnd)(e.target.value)} />
        <TextInput id="tx-symbol" labelText="Symbol" value={symbol} onChange={(e) => reset(setSymbol)(e.target.value.trim())} />
        <Select id="tx-side" labelText="Side" value={side} onChange={(e) => reset(setSide)(e.target.value)}>
          <SelectItem value="" text="All" />
          <SelectItem value="BUY" text="Buy" />
          <SelectItem value="SELL" text="Sell" />
        </Select>
        <TextInput id="tx-strategy" labelText="Strategy" value={strategy} onChange={(e) => reset(setStrategy)(e.target.value.trim())} />
        <Button kind="tertiary" onClick={() => download('csv')}>
          Export CSV
        </Button>
        <Button kind="tertiary" onClick={() => download('xlsx')}>
          Export Excel
        </Button>
      </div>
      <Busy loading={data.loading} />
      <ErrorNote message={error ?? data.error} />
      {t && (
        <div className="tiles">
          <Stat label="Transactions (filtered)" value={t.count} />
          <Stat label="Total fees" value={eur(t.fees_total)} />
          <Stat label="Realized P&L (net of fees)" value={eur(t.realized_pnl)} tone={t.realized_pnl} />
          <Stat label="Net cash movement" value={eur(t.net_amount)} tone={t.net_amount} />
        </div>
      )}
      <SimpleTable
        rows={data.data?.rows ?? []}
        empty="No transactions match."
        columns={[
          { header: 'Time (Berlin)', cell: (r) => ts(r.ts_berlin) },
          { header: 'Mode', cell: (r) => r.mode },
          { header: 'Symbol', cell: (r) => r.symbol },
          { header: 'Side', cell: (r) => <Tag type={r.side === 'BUY' ? 'blue' : 'purple'}>{r.side}</Tag> },
          { header: 'Qty', numeric: true, cell: (r) => r.quantity },
          { header: 'Price', numeric: true, cell: (r) => num(r.price) },
          { header: 'Amount', numeric: true, cell: (r) => eur(r.gross_amount) },
          { header: 'Fees', numeric: true, cell: (r) => eur(r.fees_total) },
          { header: 'Net cash', numeric: true, cell: (r) => eur(r.net_amount) },
          { header: 'Realized P&L', numeric: true, cell: (r) => <span className={pnlClass(r.realized_pnl)}>{eur(r.realized_pnl)}</span> },
          { header: 'Strategy', cell: (r) => r.strategy },
          { header: 'Data', cell: (r) => r.data_source },
        ]}
      />
      <Pagination
        page={page}
        pageSize={size}
        pageSizes={[25, 50, 100, 250]}
        totalItems={t?.count ?? 0}
        onChange={({ page: p, pageSize }: { page: number; pageSize: number }) => { setPage(p); setSize(pageSize); }}
      />
    </div>
  );
}
