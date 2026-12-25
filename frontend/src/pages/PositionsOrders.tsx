import { Tag } from '@carbon/react';
import { Busy, ErrorNote, SimpleTable } from '../components';
import { eur, num, pnlClass, ts } from '../format';
import { useApi } from '../hooks';

interface PositionRow {
  id: number;
  day: string;
  symbol: string;
  strategy: string;
  status: string;
  quantity: number;
  avg_price: string;
  stop: string | null;
  target: string | null;
  worst_case_loss: string;
  opened_at: string;
  closed_at: string | null;
  realized_pnl: string | null;
}

interface OrderRow {
  id: number;
  client_order_id: string;
  symbol: string;
  side: string;
  quantity: number;
  order_type: string;
  limit_price: string | null;
  stop_price: string | null;
  status: string;
  reject_reason: string;
  strategy: string;
  created_at: string;
}

export function PositionsOrders() {
  const positions = useApi<PositionRow[]>('/api/positions', { limit: 200 }, 15000);
  const orders = useApi<OrderRow[]>('/api/orders', { limit: 200 }, 15000);
  return (
    <div>
      <h2 className="page-title">Positions &amp; orders</h2>
      <Busy loading={positions.loading || orders.loading} />
      <ErrorNote message={positions.error ?? orders.error} />
      <div className="section">
        <SimpleTable
          title="Positions (all books are flat at the end of every day)"
          rows={positions.data ?? []}
          empty="No positions yet."
          columns={[
            { header: 'Opened', cell: (p) => ts(p.opened_at) },
            { header: 'Closed', cell: (p) => ts(p.closed_at) },
            { header: 'Symbol', cell: (p) => p.symbol },
            { header: 'Strategy', cell: (p) => p.strategy },
            { header: 'Status', cell: (p) => <Tag type={p.status === 'OPEN' ? 'blue' : 'gray'}>{p.status}</Tag> },
            { header: 'Qty', numeric: true, cell: (p) => p.quantity },
            { header: 'Avg price', numeric: true, cell: (p) => num(p.avg_price) },
            { header: 'Stop', numeric: true, cell: (p) => num(p.stop) },
            { header: 'Target', numeric: true, cell: (p) => num(p.target) },
            { header: 'Realized P&L', numeric: true, cell: (p) => <span className={pnlClass(p.realized_pnl)}>{eur(p.realized_pnl)}</span> },
          ]}
        />
      </div>
      <div className="section">
        <SimpleTable
          title="Orders"
          rows={orders.data ?? []}
          empty="No orders yet."
          columns={[
            { header: 'Created', cell: (o) => ts(o.created_at) },
            { header: 'Symbol', cell: (o) => o.symbol },
            { header: 'Side', cell: (o) => o.side },
            { header: 'Type', cell: (o) => o.order_type },
            { header: 'Qty', numeric: true, cell: (o) => o.quantity },
            { header: 'Limit', numeric: true, cell: (o) => num(o.limit_price) },
            { header: 'Stop', numeric: true, cell: (o) => num(o.stop_price) },
            { header: 'Status', cell: (o) => <Tag type={o.status === 'FILLED' ? 'green' : o.status === 'REJECTED' ? 'red' : 'gray'}>{o.status}</Tag> },
            { header: 'Reason', cell: (o) => o.reject_reason },
          ]}
        />
      </div>
    </div>
  );
}
