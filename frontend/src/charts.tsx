// Small inline-SVG charts (no chart library). Values are converted with Number() for drawing only.
import { eur } from './format';

const W = 640;
const PAD_L = 64;
const PAD_R = 12;
const PAD_T = 10;
const PAD_B = 24;

function scale(min: number, max: number): { min: number; max: number } {
  if (min === max) return { min: min - 1, max: max + 1 };
  const pad = (max - min) * 0.08;
  return { min: min - pad, max: max + pad };
}

function YAxis({ min, max, h, format }: { min: number; max: number; h: number; format: (v: number) => string }) {
  const ticks = [0, 0.5, 1].map((f) => min + (max - min) * f);
  const y = (v: number) => PAD_T + (1 - (v - min) / (max - min)) * (h - PAD_T - PAD_B);
  return (
    <g className="chart-axis">
      {ticks.map((v) => (
        <g key={v}>
          <line x1={PAD_L} x2={W - PAD_R} y1={y(v)} y2={y(v)} className="chart-grid" />
          <text x={PAD_L - 6} y={y(v) + 4} textAnchor="end">
            {format(v)}
          </text>
        </g>
      ))}
    </g>
  );
}

export interface Point {
  x: string;
  y: number;
}

/** Line chart with value axis and first/last labels on the x axis. */
export function EquityChart({ points, label }: { points: Point[]; label: string }) {
  if (points.length < 2) return <p>Not enough data for a chart yet.</p>;
  const h = 200;
  const { min, max } = scale(Math.min(...points.map((p) => p.y)), Math.max(...points.map((p) => p.y)));
  const px = (i: number) => PAD_L + (i / (points.length - 1)) * (W - PAD_L - PAD_R);
  const py = (v: number) => PAD_T + (1 - (v - min) / (max - min)) * (h - PAD_T - PAD_B);
  const line = points.map((p, i) => `${px(i)},${py(p.y)}`).join(' ');
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${h}`} role="img" aria-label={label}>
      <YAxis min={min} max={max} h={h} format={(v) => eur(v)} />
      <polyline points={line} fill="none" className="chart-line" strokeWidth="2" />
      {points.map((p, i) => (
        <circle key={p.x + i} cx={px(i)} cy={py(p.y)} r="3" className="chart-dot">
          <title>{`${p.x}: ${eur(p.y)}`}</title>
        </circle>
      ))}
      <g className="chart-axis">
        <text x={PAD_L} y={h - 6}>
          {points[0].x}
        </text>
        <text x={W - PAD_R} y={h - 6} textAnchor="end">
          {points[points.length - 1].x}
        </text>
      </g>
    </svg>
  );
}

/** Bars for daily net P&L: green above zero, red below. */
export function PnlBars({ points, label }: { points: Point[]; label: string }) {
  if (points.length === 0) return <p>No booked days yet.</p>;
  const h = 180;
  const { min, max } = scale(Math.min(0, ...points.map((p) => p.y)), Math.max(0, ...points.map((p) => p.y)));
  const py = (v: number) => PAD_T + (1 - (v - min) / (max - min)) * (h - PAD_T - PAD_B);
  const slot = (W - PAD_L - PAD_R) / points.length;
  const bw = Math.max(2, Math.min(28, slot * 0.7));
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${h}`} role="img" aria-label={label}>
      <YAxis min={min} max={max} h={h} format={(v) => eur(v)} />
      <line x1={PAD_L} x2={W - PAD_R} y1={py(0)} y2={py(0)} className="chart-zero" />
      {points.map((p, i) => {
        const top = Math.min(py(p.y), py(0));
        return (
          <rect key={p.x + i} x={PAD_L + slot * i + (slot - bw) / 2} y={top} width={bw} height={Math.max(1, Math.abs(py(p.y) - py(0)))} className={p.y >= 0 ? 'bar-up' : 'bar-down'}>
            <title>{`${p.x}: ${eur(p.y)}`}</title>
          </rect>
        );
      })}
      <g className="chart-axis">
        <text x={PAD_L} y={h - 6}>
          {points[0].x}
        </text>
        <text x={W - PAD_R} y={h - 6} textAnchor="end">
          {points[points.length - 1].x}
        </text>
      </g>
    </svg>
  );
}

export interface Candle {
  ts: string;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface Marker {
  ts: string;
  side: 'BUY' | 'SELL';
  price: number;
}

const time = (value: string) => Date.parse(value.includes('T') ? value : value.replace(' ', 'T'));

/** Candle chart with BUY/SELL markers at the bar that contains each fill. */
export function CandleChart({ candles, markers, label }: { candles: Candle[]; markers: Marker[]; label: string }) {
  if (candles.length === 0) return <p>No bars to show.</p>;
  const h = 300;
  const { min, max } = scale(Math.min(...candles.map((c) => c.low)), Math.max(...candles.map((c) => c.high)));
  const slot = (W - PAD_L - PAD_R) / candles.length;
  const bw = Math.max(2, slot * 0.6);
  const px = (i: number) => PAD_L + slot * i + slot / 2;
  const py = (v: number) => PAD_T + (1 - (v - min) / (max - min)) * (h - PAD_T - PAD_B);
  const barIndex = (ts: string) => {
    const t = time(ts);
    let idx = 0;
    candles.forEach((c, i) => {
      if (time(c.ts) <= t) idx = i;
    });
    return idx;
  };
  const clock = (ts: string) => ts.slice(11, 16);
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${h}`} role="img" aria-label={label}>
      <YAxis min={min} max={max} h={h} format={(v) => v.toFixed(2)} />
      {candles.map((c, i) => (
        <g key={c.ts} className={c.close >= c.open ? 'candle-up' : 'candle-down'}>
          <line x1={px(i)} x2={px(i)} y1={py(c.high)} y2={py(c.low)} strokeWidth="1.5" />
          <rect x={px(i) - bw / 2} y={Math.min(py(c.open), py(c.close))} width={bw} height={Math.max(1.5, Math.abs(py(c.open) - py(c.close)))}>
            <title>{`${clock(c.ts)}  O ${c.open}  H ${c.high}  L ${c.low}  C ${c.close}`}</title>
          </rect>
        </g>
      ))}
      {markers.map((m, i) => {
        const x = px(barIndex(m.ts));
        const y = py(m.price);
        const buy = m.side === 'BUY';
        return (
          <g key={`${m.ts}-${i}`} className={buy ? 'marker-buy' : 'marker-sell'}>
            <polygon points={buy ? `${x},${y + 4} ${x - 7},${y + 17} ${x + 7},${y + 17}` : `${x},${y - 4} ${x - 7},${y - 17} ${x + 7},${y - 17}`} />
            <text x={x} y={buy ? y + 30 : y - 22} textAnchor="middle">
              {`${m.side} ${m.price.toFixed(2)}`}
            </text>
          </g>
        );
      })}
      <g className="chart-axis">
        <text x={PAD_L} y={h - 6}>
          {clock(candles[0].ts)}
        </text>
        <text x={W - PAD_R} y={h - 6} textAnchor="end">
          {clock(candles[candles.length - 1].ts)}
        </text>
      </g>
    </svg>
  );
}
