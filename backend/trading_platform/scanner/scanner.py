"""Market scanner: run strategies over the universe and rank by net edge after all costs.

Expected edge uses an ASSUMED win probability per strategy (conservative default 40 %),
which can be calibrated from backtest hit rates. It is an estimate, never a promise.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from trading_platform.costs import CostModel
from trading_platform.domain import Bar, Instrument, Signal
from trading_platform.strategies.base import Strategy
from trading_platform.strategies.indicators import avg_volume

DEFAULT_WIN_PROBABILITY = Decimal("0.40")


@dataclass(frozen=True)
class Candidate:
    signal: Signal
    instrument: Instrument
    win_probability: Decimal
    nominal_notional: Decimal
    expected_gross_edge: Decimal  # EUR for the nominal notional
    round_trip_cost: Decimal  # fees + assumed slippage, EUR
    net_edge: Decimal
    edge_to_cost: Decimal
    accepted: bool
    reject_reason: str = ""


class Scanner:
    def __init__(
        self,
        strategies: Sequence[Strategy],
        cost_model: CostModel,
        win_probability: Mapping[str, Decimal] | None = None,
        min_turnover_multiple: Decimal = Decimal("5"),
    ) -> None:
        self.strategies = list(strategies)
        self.cost_model = cost_model
        self.win_probability = dict(win_probability or {})
        self.min_turnover_multiple = min_turnover_multiple

    def _p(self, strategy: str) -> Decimal:
        return self.win_probability.get(strategy, DEFAULT_WIN_PROBABILITY)

    def evaluate_signal(
        self, signal: Signal, instrument: Instrument, notional: Decimal, min_edge_to_cost: Decimal
    ) -> Candidate:
        p = self._p(signal.strategy)
        reward = signal.target - signal.entry
        risk = signal.entry - signal.stop
        per_share = p * reward - (1 - p) * risk
        shares = notional / signal.entry
        gross = per_share * shares
        cost = self.cost_model.round_trip_cost(notional, instrument.liquidity)
        net = gross - cost
        ratio = gross / cost if gross > 0 else Decimal(0)
        reason = ""
        if net <= 0:
            reason = "net expected edge after costs is not positive"
        elif ratio < min_edge_to_cost:
            reason = f"edge/cost {ratio:.2f} below required {min_edge_to_cost}"
        return Candidate(
            signal=signal,
            instrument=instrument,
            win_probability=p,
            nominal_notional=notional,
            expected_gross_edge=gross,
            round_trip_cost=cost,
            net_edge=net,
            edge_to_cost=ratio,
            accepted=not reason,
            reject_reason=reason,
        )

    def scan(
        self,
        bars_by_symbol: Mapping[str, Sequence[Bar]],
        instruments: Mapping[str, Instrument],
        notional: Decimal,
        min_edge_to_cost: Decimal,
        allowed_strategies: Sequence[str] | None = None,
    ) -> list[Candidate]:
        """Candidates sorted best first (accepted before rejected, then by net edge)."""
        out: list[Candidate] = []
        for symbol, bars in bars_by_symbol.items():
            inst = instruments.get(symbol)
            if inst is None or not bars:
                continue
            if not self._liquid_enough(bars, notional):
                continue
            for strat in self.strategies:
                if allowed_strategies is not None and strat.name not in allowed_strategies:
                    continue
                signal = strat.evaluate(symbol, bars)
                if signal is not None:
                    out.append(self.evaluate_signal(signal, inst, notional, min_edge_to_cost))
        out.sort(key=lambda c: (not c.accepted, -c.net_edge))
        return out

    def _liquid_enough(self, bars: Sequence[Bar], notional: Decimal) -> bool:
        recent = bars[-12:]
        turnover = avg_volume(recent) * recent[-1].close
        return turnover >= notional * self.min_turnover_multiple
