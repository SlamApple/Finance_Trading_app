import { Button, InlineNotification, Tag, TextInput } from '@carbon/react';
import { useState } from 'react';
import { api, canAct } from '../api';
import { EquityChart } from '../charts';
import { Busy, ErrorNote, SimpleTable, Stat } from '../components';
import { eur, num, pct, pnlClass } from '../format';
import { errorText, useApi, useElapsed } from '../hooks';
import { useRole, useToast } from '../session';
import type { BacktestResult, Gate, Metrics, SettingsData } from '../types';

interface Calibration {
  days: number;
  data_source: string;
  min_trades: number;
  note: string;
  strategies: { strategy: string; trades: number; wins: number; hit_rate: string | null; suggested: string | null; note: string }[];
}

interface ValidationReport {
  in_sample: BacktestResult;
  out_of_sample: BacktestResult;
  sensitivity: (BacktestResult & { factor: string })[];
  gate: Gate;
}

interface StoredRun {
  id: number;
  created_at: string;
  data_source: string;
  profile: string;
  depot: string;
  start_day: string;
  end_day: string;
  result: BacktestResult;
}

function MetricTiles({ m }: { m: Metrics }) {
  return (
    <div className="tiles">
      <Stat label="Net P&L (after all costs)" value={eur(m.net_pnl)} tone={m.net_pnl} />
      <Stat label="Trades" value={m.trades} />
      <Stat label="Win rate" value={pct(m.win_rate * 100, 1)} />
      <Stat label="Expectancy / trade" value={eur(m.expectancy)} tone={m.expectancy} />
      <Stat label="Profit factor" value={m.profit_factor === null ? '–' : num(m.profit_factor)} />
      <Stat label="Max drawdown" value={pct(m.max_drawdown_pct)} />
      <Stat label="Sharpe (daily, annualised)" value={m.sharpe === null ? '–' : num(m.sharpe)} />
      <Stat label="Fees" value={eur(m.fees)} />
    </div>
  );
}

export function Backtests() {
  const role = useRole();
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [report, setReport] = useState<ValidationReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [calibration, setCalibration] = useState<Calibration | null>(null);
  const seconds = useElapsed(busy);
  const toast = useToast();
  const history = useApi<StoredRun[]>('/api/backtests');
  const lastGate = useApi<{ last: { passed: boolean; ts: string; gate: Gate } | null }>('/api/validation');
  const operator = canAct(role, 'operator');

  const exec = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      history.reload();
      lastGate.reload();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const gate = report?.gate ?? lastGate.data?.last?.gate ?? null;

  const applyCalibration = async () => {
    if (!calibration) return;
    try {
      const current = await api.get<SettingsData>('/api/settings');
      const merged = { ...current.win_probability };
      for (const s of calibration.strategies) if (s.suggested !== null) merged[s.strategy] = s.suggested;
      await api.put('/api/settings', { win_probability: merged });
      toast('success', 'Win probabilities updated', 'Check them on the Settings page.');
    } catch (e) {
      toast('error', 'Could not apply', errorText(e));
    }
  };

  return (
    <div>
      <h2 className="page-title">Backtests &amp; validation gate</h2>
      <InlineNotification
        kind="warning"
        title="No guarantee"
        subtitle="Backtests only describe the past. Synthetic data is random and can never pass the gate; passing the gate is necessary for ACTIVE mode but never a promise of profit."
        hideCloseButton
        lowContrast
      />
      <div className="toolbar">
        <TextInput id="bt-start" type="date" labelText="From" value={start} onChange={(e) => setStart(e.target.value)} />
        <TextInput id="bt-end" type="date" labelText="To" value={end} onChange={(e) => setEnd(e.target.value)} />
        <Button
          disabled={busy || !start || !end || !operator}
          onClick={() => exec(async () => setResult(await api.post<BacktestResult>('/api/backtests', { start, end })))}
        >
          Run backtest
        </Button>
        <Button
          kind="secondary"
          disabled={busy || !start || !end || !operator}
          onClick={() => exec(async () => setReport(await api.post<ValidationReport>('/api/validation', { start, end })))}
        >
          Run validation (in/out of sample)
        </Button>
        <Button
          kind="tertiary"
          disabled={busy || !start || !end || !operator}
          onClick={() => exec(async () => setCalibration(await api.post<Calibration>('/api/calibration', { start, end })))}
        >
          Calibrate win probabilities
        </Button>
      </div>
      <Busy loading={busy} seconds={seconds} what="Running (cannot be cancelled once started)" />
      <ErrorNote message={error} />
      {calibration && (
        <div className="section">
          <h4>
            Win-probability calibration ({calibration.days} days, {calibration.data_source})
          </h4>
          <p>{calibration.note}</p>
          <SimpleTable
            rows={calibration.strategies}
            columns={[
              { header: 'Strategy', cell: (c) => c.strategy },
              { header: 'Trades', numeric: true, cell: (c) => c.trades },
              { header: 'Hit rate', numeric: true, cell: (c) => (c.hit_rate === null ? '–' : num(c.hit_rate)) },
              { header: 'Suggested win p', numeric: true, cell: (c) => (c.suggested === null ? '–' : num(c.suggested)) },
              { header: 'Note', cell: (c) => (c.suggested === null ? `${c.note} (needs ${calibration.min_trades})` : c.note) },
            ]}
          />
          <div className="toolbar">
            <Button kind="secondary" size="sm" onClick={applyCalibration} disabled={!operator || calibration.strategies.every((c) => c.suggested === null)}>
              Apply suggested values
            </Button>
          </div>
        </div>
      )}
      {result && (
        <div className="section">
          <h4>Backtest {result.start} – {result.end} ({result.data_source})</h4>
          <MetricTiles m={result.metrics} />
          <EquityChart points={result.equity_curve.map((p) => ({ x: p.day, y: Number(p.equity) }))} label="Backtest equity" />
        </div>
      )}
      {report && (
        <div className="section">
          <h4>Out-of-sample {report.out_of_sample.start} – {report.out_of_sample.end}</h4>
          <MetricTiles m={report.out_of_sample.metrics} />
          <p>
            In-sample net {eur(report.in_sample.metrics.net_pnl)} ({report.in_sample.metrics.trades} trades) · Sensitivity (parameters ×0.8 / ×1.2):{' '}
            {report.sensitivity.map((s) => `${s.factor}: ${eur(s.metrics.net_pnl)}`).join(' · ')}
          </p>
        </div>
      )}
      {gate && (
        <div className="section">
          <h4>
            Validation gate <Tag type={gate.passed ? 'green' : 'red'}>{gate.passed ? 'passed' : 'not passed'}</Tag>
          </h4>
          <SimpleTable
            rows={gate.checks}
            columns={[
              { header: 'Check', cell: (c) => c.name },
              { header: 'Value', cell: (c) => c.value },
              { header: 'Required', cell: (c) => c.required },
              { header: 'Result', cell: (c) => <Tag type={c.passed ? 'green' : 'red'}>{c.passed ? 'ok' : 'fail'}</Tag> },
            ]}
          />
        </div>
      )}
      <div className="section">
        <SimpleTable
          title="Stored backtests"
          rows={history.data ?? []}
          empty="No backtests yet."
          columns={[
            { header: 'ID', cell: (r) => r.id },
            { header: 'Range', cell: (r) => `${r.start_day} – ${r.end_day}` },
            { header: 'Data', cell: (r) => r.data_source },
            { header: 'Profile', cell: (r) => `${r.profile} / ${r.depot}` },
            { header: 'Trades', numeric: true, cell: (r) => r.result.metrics.trades },
            { header: 'Net P&L', numeric: true, cell: (r) => <span className={pnlClass(r.result.metrics.net_pnl)}>{eur(r.result.metrics.net_pnl)}</span> },
            { header: 'Max DD', numeric: true, cell: (r) => pct(r.result.metrics.max_drawdown_pct) },
          ]}
        />
      </div>
    </div>
  );
}
