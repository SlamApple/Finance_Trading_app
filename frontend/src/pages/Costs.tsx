import { Select, SelectItem, TextInput } from '@carbon/react';
import { useState } from 'react';
import { Busy, ErrorNote, SimpleTable, Stat } from '../components';
import { eur, pct } from '../format';
import { useApi } from '../hooks';

interface Calc {
  venue: string;
  commission: string;
  exchange_fee: string;
  per_side_total: string;
  round_trip_fees: string;
  assumed_slippage: string;
  round_trip_total: string;
  breakeven_move_pct: string;
  note: string;
}

interface Compare {
  cheaper: string;
  pure: { venue: string; fees_round_trip: string; total_round_trip_with_slippage: string; breakeven_move_pct: string };
  classic: { venue: string; fees_round_trip: string; total_round_trip_with_slippage: string; breakeven_move_pct: string };
}

export function Costs() {
  const [volume, setVolume] = useState('2000');
  const [depot, setDepot] = useState('pure');
  const valid = Number(volume) > 0 && Number(volume) <= 10_000_000;
  const calc = useApi<Calc>('/api/costs/calculate', valid ? { volume, depot } : { volume: '1', depot });
  const cmp = useApi<Compare>('/api/costs/compare', valid ? { volume } : { volume: '1' });
  const c = calc.data;
  const k = cmp.data;
  return (
    <div>
      <h2 className="page-title">Cost calculator (comdirect)</h2>
      <p>Costs decide whether a trade can work at all. Verify the schedule against the current comdirect price list before relying on it.</p>
      <div className="toolbar">
        <TextInput id="cost-volume" labelText="Order volume (EUR)" value={volume} invalid={!valid} invalidText="Enter a volume between 0 and 10,000,000" onChange={(e) => setVolume(e.target.value)} />
        <Select id="cost-depot" labelText="Depot" value={depot} onChange={(e) => setDepot(e.target.value)}>
          <SelectItem value="pure" text="Pure Depot" />
          <SelectItem value="classic" text="Classic" />
        </Select>
      </div>
      <Busy loading={calc.loading || cmp.loading} />
      <ErrorNote message={calc.error ?? cmp.error} />
      {c && valid && (
        <div className="tiles">
          <Stat label={`Venue`} value={c.venue} />
          <Stat label="Commission per side" value={eur(c.commission)} />
          <Stat label="Exchange fee per side" value={eur(c.exchange_fee)} />
          <Stat label="Round-trip fees" value={eur(c.round_trip_fees)} />
          <Stat label="Assumed slippage" value={eur(c.assumed_slippage)} />
          <Stat label="Round-trip total" value={eur(c.round_trip_total)} />
          <Stat label="Break-even move" value={pct(c.breakeven_move_pct)} />
        </div>
      )}
      {k && valid && (
        <SimpleTable
          title={`Depot comparison – cheaper: ${k.cheaper}`}
          rows={[
            { name: 'Pure Depot', ...k.pure },
            { name: 'Classic', ...k.classic },
          ]}
          columns={[
            { header: 'Depot', cell: (r) => r.name },
            { header: 'Venue', cell: (r) => r.venue },
            { header: 'Round-trip fees', numeric: true, cell: (r) => eur(r.fees_round_trip) },
            { header: 'With slippage', numeric: true, cell: (r) => eur(r.total_round_trip_with_slippage) },
            { header: 'Break-even move', numeric: true, cell: (r) => pct(r.breakeven_move_pct) },
          ]}
        />
      )}
    </div>
  );
}
