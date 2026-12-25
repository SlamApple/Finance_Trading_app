import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App, { PAGES } from './App';
import { clearToken } from './api';

const status = {
  mode: 'TEST',
  killed: false,
  starting_capital: '2000.00000000',
  equity: '2050.42000000',
  profile: 'conservative',
  depot: 'pure',
  data_source: 'synthetic',
  last_book: null,
  gate_passed: false,
  active_blockers: ['market data is synthetic; ACTIVE needs real-time data'],
  disclaimer: 'x',
};
const row = {
  id: 1, ts_berlin: '2026-03-03T09:40:00+01:00', day: '2026-03-03', mode: 'TEST', data_source: 'synthetic', symbol: 'AAA.DE',
  isin: 'DE000AAA0001', name: 'Alpha AG', side: 'BUY', quantity: 6, price: '100.83020000', gross_amount: '604.98000000',
  commission: '1.00', exchange_fee: '2.50', third_party_fee: '0', fees_total: '3.50000000', net_amount: '-608.48000000',
  realized_pnl: null, strategy: 'orb', reversal_of: null, note: '',
};
const profile = {
  name: 'conservative', max_position_pct: '0.50', risk_per_trade_pct: '0.0075', max_daily_loss_pct: '0.015',
  max_open_positions: 1, max_trades_per_day: 3, min_edge_to_cost: '3.0', max_cost_share: '0.01', allowed_strategies: ['orb'],
};
const metrics = {
  trades: 3, net_pnl: '50.00', gross_pnl: '60.00', fees: '10.00', win_rate: 1, expectancy: '16.67', profit_factor: null,
  max_drawdown_pct: 0, sharpe: null, fees_to_gross: 0.1, days: 3,
};

function routes(role: string): Record<string, unknown> {
  return {
    'GET /api/me': { role },
    'GET /api/status': status,
    'GET /api/daily-books': [],
    'GET /api/settings': {
      starting_capital: '2000.00000000', depot: 'pure', profile: 'conservative', data_source: 'synthetic',
      win_probability: {}, strategies: ['orb', 'mean_reversion', 'momentum'], capital_history: [], default_win_probability: '0.40',
    },
    'GET /api/profiles': { profiles: [profile], hard_caps: { risk_per_trade_pct: '0.03', max_daily_loss_pct: '0.05', max_open_positions: 5, max_trades_per_day: 20, min_edge_to_cost_floor: '1.2', max_cost_share_ceiling: '0.015' } },
    'GET /api/scanner': { day: '2026-03-03', bars_used: 36, notional: '1000', note: 'assumptions', candidates: [] },
    'GET /api/positions': [],
    'GET /api/orders': [],
    'GET /api/transactions': { rows: [row], totals: { count: 1, fees_total: '3.50', realized_pnl: '0', net_amount: '-608.48' } },
    'GET /api/backtests': [],
    'GET /api/validation': { last: null },
    'GET /api/costs/calculate': { venue: 'GETTEX', commission: '1.00', exchange_fee: '2.50', per_side_total: '3.50', round_trip_fees: '7.00', assumed_slippage: '1.20', round_trip_total: '8.20', breakeven_move_pct: '0.82', note: '' },
    'GET /api/costs/compare': {
      cheaper: 'pure',
      pure: { venue: 'GETTEX', fees_round_trip: '7.00', total_round_trip_with_slippage: '8.20', breakeven_move_pct: '0.82' },
      classic: { venue: 'XETRA', fees_round_trip: '24.8', total_round_trip_with_slippage: '26', breakeven_move_pct: '1.3' },
    },
    'GET /api/audit': [{ id: 1, ts: '2026-03-03T08:40:00+00:00', mode: 'TEST', category: 'risk', action: 'circuit_breaker', actor: 'engine', details: '{}' }],
    'POST /api/kill': { killed: true },
    'POST /api/simulation/auto': { results: [{ day: '2026-03-03', status: 'booked', net_pnl: '12.50', fees: '3.50', trades: 1, reconciled: true, alerts: [] }], equity: '2062.92000000' },
    'POST /api/backtests': { id: 1, start: '2026-03-03', end: '2026-03-05', data_source: 'synthetic', metrics, equity_curve: [{ day: '2026-03-03', equity: '2010' }, { day: '2026-03-04', equity: '2030' }], unreconciled_days: 0 },
  };
}

const HEADINGS: Record<string, RegExp> = {
  overview: /^Overview$/, settings: /^Settings$/, scanner: /Market scanner/, simulation: /Simulation \(TEST mode\)/,
  positions: /Positions & orders/, transactions: /^Transactions$/, books: /Daily books/, profiles: /Risk profiles/,
  backtests: /Backtests & validation gate/, costs: /Cost calculator/, audit: /Audit log/,
};

let calls: { key: string; init?: RequestInit }[] = [];

function mockBackend(role: string, valid = 'good-token') {
  const table = routes(role);
  calls = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = url.split('?')[0];
      const key = `${init?.method ?? 'GET'} ${path}`;
      calls.push({ key, init });
      const auth = (init?.headers as Record<string, string> | undefined)?.Authorization;
      if (auth !== `Bearer ${valid}`) return new Response('{"error":"authentication required"}', { status: 401 });
      if (key in table) return new Response(JSON.stringify(table[key]), { status: 200 });
      return new Response('{"error":"not found"}', { status: 404 });
    }),
  );
}

async function signIn(token = 'good-token') {
  const user = userEvent.setup();
  render(<App />);
  await user.type(await screen.findByLabelText('API token'), token);
  await user.click(screen.getByRole('button', { name: 'Sign in' }));
  return user;
}

beforeEach(() => clearToken());
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('login', () => {
  it('rejects a wrong token and never stores it', async () => {
    mockBackend('viewer');
    await signIn('bad-token');
    expect(await screen.findByText('Invalid token.')).toBeInTheDocument();
    expect(sessionStorage.getItem('tp_token')).toBeNull();
  });

  it('signs in, shows the overview, the ACTIVE lock and the disclaimer', async () => {
    mockBackend('viewer');
    await signIn();
    expect(await screen.findByRole('heading', { name: 'Overview' })).toBeInTheDocument();
    expect(await screen.findByText(/2\.050,42/)).toBeInTheDocument();
    expect(screen.getByText('ACTIVE mode is locked')).toBeInTheDocument();
    expect(screen.getByText(/market data is synthetic/)).toBeInTheDocument();
    expect(screen.getAllByText(/Profit is NOT guaranteed/).length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Kill switch' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Switch to ACTIVE/ })).not.toBeInTheDocument();
  });

  it('lets an operator trigger the kill switch', async () => {
    mockBackend('operator');
    const user = await signIn();
    await user.click(await screen.findByRole('button', { name: 'Kill switch' }));
    await waitFor(() => expect(calls.some((c) => c.key === 'POST /api/kill')).toBe(true));
  });

  it('starts without a token when the API is open in TEST mode and asks for the admin token only for ACTIVE', async () => {
    const table = routes('operator');
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const headers = (init?.headers ?? {}) as Record<string, string>;
        if (!headers.Authorization && headers['X-TP-Client'] !== 'dashboard') return new Response('{}', { status: 401 });
        const key = `${init?.method ?? 'GET'} ${url.split('?')[0]}`;
        return key in table ? new Response(JSON.stringify(table[key]), { status: 200 }) : new Response('{}', { status: 404 });
      }),
    );
    const user = userEvent.setup();
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Overview' })).toBeInTheDocument();
    expect(screen.queryByLabelText('API token')).not.toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: /Switch to ACTIVE/ }));
    const confirm = await screen.findByRole('button', { name: 'Switch' });
    await user.type(screen.getByLabelText(/Type "ACTIVATE LIVE TRADING"/), 'ACTIVATE LIVE TRADING');
    expect(confirm).toBeDisabled();
    await user.type(screen.getByLabelText('Admin API token'), 'some-admin-token');
    expect(confirm).toBeEnabled();
  });

  it('starts the auto trade directly after opening and shows the result', async () => {
    mockBackend('operator');
    await signIn();
    expect(await screen.findByText(/Auto trade finished for 2026-03-03/)).toBeInTheDocument();
    expect(calls.filter((c) => c.key === 'POST /api/simulation/auto')).toHaveLength(1);
  });

  it('does not auto trade for a viewer', async () => {
    mockBackend('viewer');
    await signIn();
    await screen.findByRole('heading', { name: 'Overview' });
    expect(calls.some((c) => c.key === 'POST /api/simulation/auto')).toBe(false);
  });

  it('offers the ACTIVE switch to admins only behind a typed confirmation', async () => {
    mockBackend('admin');
    const user = await signIn();
    await user.click(await screen.findByRole('button', { name: /Switch to ACTIVE/ }));
    const confirm = await screen.findByRole('button', { name: 'Switch' });
    expect(confirm).toBeDisabled();
    await user.type(screen.getByLabelText(/Type "ACTIVATE LIVE TRADING"/), 'ACTIVATE LIVE TRADING');
    expect(confirm).toBeEnabled();
  });
});

describe('pages', () => {
  it('renders every page without crashing', async () => {
    mockBackend('admin');
    const user = await signIn();
    for (const page of PAGES) {
      await user.click(await screen.findByRole('link', { name: page.label }));
      await waitFor(() => expect(screen.getByRole('heading', { level: 2, name: HEADINGS[page.id] })).toBeInTheDocument());
    }
  });

  it('shows transactions with timestamps and totals and exports with the auth header', async () => {
    mockBackend('viewer');
    const createUrl = vi.fn(() => 'blob:x');
    vi.stubGlobal('URL', { createObjectURL: createUrl, revokeObjectURL: vi.fn() });
    const user = await signIn();
    await user.click(await screen.findByRole('link', { name: 'Transactions' }));
    const table = await screen.findByRole('table');
    expect(within(table).getByText('2026-03-03 09:40:00 (+01:00)')).toBeInTheDocument();
    expect(within(table).getByText('AAA.DE')).toBeInTheDocument();
    expect(screen.getByText('Total fees')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Export CSV' }));
    await waitFor(() => expect(calls.some((c) => c.key === 'GET /api/transactions/export')).toBe(true));
    const exportCall = calls.find((c) => c.key === 'GET /api/transactions/export');
    expect((exportCall?.init?.headers as Record<string, string>).Authorization).toBe('Bearer good-token');
  });

  it('runs a backtest and shows the result', async () => {
    mockBackend('operator');
    const user = await signIn();
    await user.click(await screen.findByRole('link', { name: 'Backtests & gate' }));
    await user.type(await screen.findByLabelText('From'), '2026-03-03');
    await user.type(screen.getByLabelText('To'), '2026-03-05');
    await user.click(screen.getByRole('button', { name: 'Run backtest' }));
    expect(await screen.findByText(/Backtest 2026-03-03/)).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Backtest equity' })).toBeInTheDocument();
  });
});
