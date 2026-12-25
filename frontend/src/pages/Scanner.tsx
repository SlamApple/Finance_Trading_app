import { Button, NumberInput, Tag, TextInput } from '@carbon/react';
import { useState } from 'react';
import { api } from '../api';
import { Busy, ErrorNote, SimpleTable } from '../components';
import { eur, num } from '../format';
import { errorText } from '../hooks';
import type { Candidate } from '../types';

interface ScanResult {
  day: string;
  bars_used: number;
  notional: string;
  note: string;
  candidates: Candidate[];
}

export function Scanner() {
  const [day, setDay] = useState('');
  const [bars, setBars] = useState(36);
  const [result, setResult] = useState<ScanResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const scan = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await api.get<ScanResult>('/api/scanner', { day, bars }));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <h2 className="page-title">Market scanner</h2>
      <p>Strategies run over the universe; every signal is checked against comdirect fees plus assumed slippage (cost gate) before it can become a trade.</p>
      <div className="toolbar">
        <TextInput id="scan-day" type="date" labelText="Day (empty = latest trading day)" value={day} onChange={(e) => setDay(e.target.value)} />
        <NumberInput id="scan-bars" label="Completed 5-min bars" min={6} max={102} step={6} value={bars} onChange={(_e: unknown, s: { value: string | number }) => setBars(Number(s.value))} />
        <Button onClick={scan} disabled={busy}>
          Scan
        </Button>
      </div>
      <Busy loading={busy} />
      <ErrorNote message={error} />
      {result && (
        <>
          <p>
            {result.day} · position size {eur(result.notional)} · {result.note}
          </p>
          <SimpleTable
            title="Candidates"
            rows={result.candidates}
            empty="No signals at this time."
            columns={[
              { header: 'Symbol', cell: (c) => `${c.symbol} – ${c.name}` },
              { header: 'Strategy', cell: (c) => c.strategy },
              { header: 'Entry', numeric: true, cell: (c) => num(c.entry) },
              { header: 'Stop', numeric: true, cell: (c) => num(c.stop) },
              { header: 'Target', numeric: true, cell: (c) => num(c.target) },
              { header: 'Win p (assumed)', numeric: true, cell: (c) => num(c.win_probability) },
              { header: 'Expected gross', numeric: true, cell: (c) => eur(c.expected_gross_edge) },
              { header: 'Round-trip cost', numeric: true, cell: (c) => eur(c.round_trip_cost) },
              { header: 'Net edge', numeric: true, cell: (c) => eur(c.net_edge) },
              { header: 'Edge/cost', numeric: true, cell: (c) => num(c.edge_to_cost) },
              {
                header: 'Cost gate',
                cell: (c) => (c.accepted ? <Tag type="green">accepted</Tag> : <Tag type="red" title={c.reject_reason}>{c.reject_reason || 'rejected'}</Tag>),
              },
            ]}
          />
        </>
      )}
    </div>
  );
}
