import { Tag } from '@carbon/react';
import { Busy, ErrorNote, SimpleTable } from '../components';
import { useApi } from '../hooks';
import type { Profile, Status } from '../types';

const p = (v: string) => `${(Number(v) * 100).toFixed(2).replace(/\.?0+$/, '')} %`;

export function Profiles() {
  const profiles = useApi<{ profiles: Profile[]; hard_caps: Record<string, string> }>('/api/profiles');
  const status = useApi<Status>('/api/status');
  const caps = profiles.data?.hard_caps;
  return (
    <div>
      <h2 className="page-title">Risk profiles</h2>
      <p>Percentages refer to the current capital. Hard caps apply to every profile and cannot be exceeded.</p>
      <Busy loading={profiles.loading} />
      <ErrorNote message={profiles.error} />
      <SimpleTable
        title="Profiles"
        rows={profiles.data?.profiles ?? []}
        columns={[
          { header: 'Profile', cell: (r) => (<>{r.name} {status.data?.profile === r.name && <Tag type="blue">active</Tag>}</>) },
          { header: 'Max position', numeric: true, cell: (r) => p(r.max_position_pct) },
          { header: 'Risk per trade', numeric: true, cell: (r) => p(r.risk_per_trade_pct) },
          { header: 'Max daily loss', numeric: true, cell: (r) => p(r.max_daily_loss_pct) },
          { header: 'Open positions', numeric: true, cell: (r) => r.max_open_positions },
          { header: 'Trades / day', numeric: true, cell: (r) => r.max_trades_per_day },
          { header: 'Min edge / cost', numeric: true, cell: (r) => r.min_edge_to_cost },
          { header: 'Max cost share', numeric: true, cell: (r) => p(r.max_cost_share) },
        ]}
      />
      {caps && (
        <div className="section" style={{ marginTop: '1.5rem' }}>
          <h4>Hard caps</h4>
          <ul>
            <li>Risk per trade: at most {p(caps.risk_per_trade_pct)}</li>
            <li>Daily loss: at most {p(caps.max_daily_loss_pct)} (circuit breaker flattens and halts)</li>
            <li>Open positions: at most {caps.max_open_positions}; trades per day: at most {caps.max_trades_per_day}</li>
            <li>Edge/cost never below {caps.min_edge_to_cost_floor}; round-trip cost at most {p(caps.max_cost_share_ceiling)} of a position</li>
            <li>No leverage, no short selling, no overnight positions</li>
          </ul>
        </div>
      )}
    </div>
  );
}
