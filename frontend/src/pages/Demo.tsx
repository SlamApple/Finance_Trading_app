import { Button, InlineNotification } from '@carbon/react';
import { useState } from 'react';
import { api, canAct } from '../api';
import { CandleChart } from '../charts';
import { Busy, ErrorNote, SimpleTable, Stat } from '../components';
import { eur, num, ts } from '../format';
import { errorText } from '../hooks';
import { useRole } from '../session';

interface DemoBar {
  ts: string;
  open: string;
  high: string;
  low: string;
  close: string;
}

interface DemoFill {
  ts: string;
  side: 'BUY' | 'SELL';
  quantity: number;
  price: string;
  fees: string;
  strategy: string;
}

interface DemoResult {
  label: string;
  day: string;
  symbol: string;
  name: string;
  capital: string;
  depot: string;
  assumptions: { profile: string; strategy: string; win_probability: string };
  bars: DemoBar[];
  fills: DemoFill[];
  result: { opening_equity: string; closing_equity: string; gross_pnl: string; fees: string; net_pnl: string; trades: number };
}

const SHOWN_BARS = 24; // 09:00-11:00 covers the whole scripted trade

export function Demo() {
  const role = useRole();
  const [demo, setDemo] = useState<DemoResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      setDemo(await api.post<DemoResult>('/api/demo/run'));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <h2 className="page-title">Demo day</h2>
      <InlineNotification
        kind="info"
        title="Scripted example, not market data"
        subtitle="One opening-range breakout that reaches its target, run through the real engine on a throw-away database. Your books, positions and equity are not touched. It shows how a signal turns into a trade and what the fees do to the result; real days rarely look like this."
        hideCloseButton
        lowContrast
      />
      <div className="toolbar">
        <Button onClick={run} disabled={busy || !canAct(role, 'operator')}>
          Run demo day
        </Button>
      </div>
      <Busy loading={busy} what="Running the demo" />
      <ErrorNote message={error} />
      {demo && (
        <>
          <p>
            <strong>{demo.label}</strong> · {demo.symbol} ({demo.name}) · day {demo.day} · {demo.depot === 'pure' ? 'Pure Depot' : 'Classic'} · capital {eur(demo.capital)} · profile{' '}
            {demo.assumptions.profile}, strategy {demo.assumptions.strategy}, assumed win probability {num(demo.assumptions.win_probability)}
          </p>
          <div className="section">
            <h4>Price with entry and exit</h4>
            <CandleChart
              label="Demo day candles"
              candles={demo.bars.slice(0, SHOWN_BARS).map((b) => ({ ts: b.ts, open: Number(b.open), high: Number(b.high), low: Number(b.low), close: Number(b.close) }))}
              markers={demo.fills.map((f) => ({ ts: f.ts, side: f.side, price: Number(f.price) }))}
            />
          </div>
          <div className="tiles">
            <Stat label="Gross P&L" value={eur(demo.result.gross_pnl)} tone={demo.result.gross_pnl} />
            <Stat label="Fees (round trip)" value={eur(demo.result.fees)} />
            <Stat label="Net P&L" value={eur(demo.result.net_pnl)} tone={demo.result.net_pnl} />
            <Stat label="Equity after" value={eur(demo.result.closing_equity)} />
          </div>
          <SimpleTable
            title="Fills"
            rows={demo.fills}
            columns={[
              { header: 'Time', cell: (f) => ts(f.ts) },
              { header: 'Side', cell: (f) => f.side },
              { header: 'Quantity', numeric: true, cell: (f) => f.quantity },
              { header: 'Price', numeric: true, cell: (f) => num(f.price) },
              { header: 'Fees', numeric: true, cell: (f) => eur(f.fees) },
              { header: 'Strategy', cell: (f) => f.strategy },
            ]}
          />
        </>
      )}
    </div>
  );
}
