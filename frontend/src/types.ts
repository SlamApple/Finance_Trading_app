export interface Status {
  mode: 'TEST' | 'ACTIVE';
  killed: boolean;
  starting_capital: string;
  equity: string;
  profile: string;
  depot: 'pure' | 'classic';
  data_source: string;
  last_book: DailyBook | null;
  gate_passed: boolean;
  active_blockers: string[];
  admin_configured: boolean;
  disclaimer: string;
}

export interface DailyBook {
  day: string;
  mode: string;
  data_source: string;
  profile: string;
  depot: string;
  opening_equity: string;
  closing_equity: string;
  gross_pnl: string;
  fees: string;
  net_pnl: string;
  trades: number;
  reconciled: boolean;
  reconciliation_notes: string;
  locked: boolean;
  closed_at: string;
}

export interface LedgerRow {
  id: number;
  ts_berlin: string;
  day: string;
  mode: string;
  data_source: string;
  symbol: string;
  isin: string;
  name: string;
  side: 'BUY' | 'SELL';
  quantity: number;
  price: string;
  gross_amount: string;
  commission: string;
  exchange_fee: string;
  third_party_fee: string;
  fees_total: string;
  net_amount: string;
  realized_pnl: string | null;
  strategy: string;
  reversal_of: number | null;
  note: string;
}

export interface LedgerTotals {
  count: number;
  fees_total: string;
  realized_pnl: string;
  net_amount: string;
}

export interface SettingsData {
  starting_capital: string;
  depot: 'pure' | 'classic';
  profile: string;
  data_source: 'synthetic' | 'delayed';
  win_probability: Record<string, string>;
  strategies: string[];
  capital_history: { ts: string; old_value: string; new_value: string; changed_by: string; reason: string }[];
  default_win_probability: string;
}

export interface Profile {
  name: string;
  max_position_pct: string;
  risk_per_trade_pct: string;
  max_daily_loss_pct: string;
  max_open_positions: number;
  max_trades_per_day: number;
  min_edge_to_cost: string;
  max_cost_share: string;
  allowed_strategies: string[];
}

export interface Candidate {
  symbol: string;
  name: string;
  strategy: string;
  entry: string;
  stop: string;
  target: string;
  win_probability: string;
  expected_gross_edge: string;
  round_trip_cost: string;
  net_edge: string;
  edge_to_cost: string;
  accepted: boolean;
  reject_reason: string;
}

export interface Metrics {
  trades: number;
  net_pnl: string;
  gross_pnl: string;
  fees: string;
  win_rate: number;
  expectancy: string;
  profit_factor: number | null;
  max_drawdown_pct: number;
  sharpe: number | null;
  fees_to_gross: number | null;
  days: number;
}

export interface BacktestResult {
  id?: number;
  start: string;
  end: string;
  data_source: string;
  metrics: Metrics;
  equity_curve: { day: string; equity: string }[];
  unreconciled_days: number;
  profile?: string;
  depot?: string;
  capital?: string;
}

export interface GateCheck {
  name: string;
  passed: boolean;
  value: string;
  required: string;
}

export interface Gate {
  passed: boolean;
  checks: GateCheck[];
}
