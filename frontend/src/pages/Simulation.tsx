import { Button, InlineNotification, Tag, TextInput } from '@carbon/react';
import { useState } from 'react';
import { api, canAct } from '../api';
import { Busy, ErrorNote, SimpleTable } from '../components';
import { eur, pnlClass } from '../format';
import { errorText } from '../hooks';
import { useRole } from '../session';

interface DayRun {
  day: string;
  status: string;
  net_pnl?: string;
  fees?: string;
  trades?: number;
  reconciled?: boolean;
  alerts?: string[];
}

export function Simulation() {
  const role = useRole();
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [rows, setRows] = useState<DayRun[] | null>(null);
  const [equity, setEquity] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api.post<{ results: DayRun[]; equity: string }>('/api/simulation/run', { start, end: end || start });
      setRows(r.results);
      setEquity(r.equity);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <h2 className="page-title">Simulation (TEST mode)</h2>
      <InlineNotification
        kind="info"
        title="Simulated broker"
        subtitle="Runs whole trading days through the same engine that ACTIVE mode will use. Days that are already booked are skipped; every day ends flat and reconciled."
        hideCloseButton
        lowContrast
      />
      <div className="toolbar">
        <TextInput id="sim-start" type="date" labelText="From" value={start} onChange={(e) => setStart(e.target.value)} />
        <TextInput id="sim-end" type="date" labelText="To (empty = same day)" value={end} onChange={(e) => setEnd(e.target.value)} />
        <Button onClick={run} disabled={busy || !start || !canAct(role, 'operator')}>
          Run simulation
        </Button>
      </div>
      <Busy loading={busy} />
      <ErrorNote message={error} />
      {rows && (
        <>
          <p>Equity after run: {eur(equity)}</p>
          <SimpleTable
            title="Result per day"
            rows={rows}
            columns={[
              { header: 'Day', cell: (r) => r.day },
              { header: 'Status', cell: (r) => <Tag type={r.status === 'booked' ? 'green' : r.status === 'already_booked' ? 'gray' : 'red'}>{r.status}</Tag> },
              { header: 'Trades', numeric: true, cell: (r) => r.trades ?? '–' },
              { header: 'Fees', numeric: true, cell: (r) => eur(r.fees) },
              { header: 'Net P&L', numeric: true, cell: (r) => <span className={pnlClass(r.net_pnl)}>{eur(r.net_pnl)}</span> },
              { header: 'Alerts', cell: (r) => (r.alerts ?? []).join('; ') },
            ]}
          />
        </>
      )}
    </div>
  );
}
