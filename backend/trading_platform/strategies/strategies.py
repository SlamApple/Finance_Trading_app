"""The three initial intraday strategies. Simple and parameterised on purpose."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from trading_platform.domain import Bar, Signal
from trading_platform.strategies.base import Strategy, build_signal
from trading_platform.strategies.indicators import atr, avg_volume, sma, stdev


@dataclass(frozen=True)
class OpeningRangeBreakout(Strategy):
    """Long when price breaks above the opening range on above-average volume."""

    range_bars: int = 6  # 30 minutes
    volume_mult: Decimal = Decimal("1.2")
    reward_ratio: Decimal = Decimal("2")
    atr_cap: Decimal = Decimal("2")
    name: str = "orb"

    def evaluate(self, symbol: str, bars: Sequence[Bar]) -> Signal | None:
        if len(bars) < self.range_bars + 2:
            return None
        rng = bars[: self.range_bars]
        high = max(b.high for b in rng)
        low = min(b.low for b in rng)
        last, prev = bars[-1], bars[-2]
        if not (last.close > high and prev.close <= high):
            return None  # only the first breakout bar
        history = bars[:-1]
        if Decimal(last.volume) < self.volume_mult * avg_volume(history):
            return None
        a = atr(bars)
        stop = max(low, last.close - self.atr_cap * a)
        target = last.close + self.reward_ratio * (last.close - stop)
        return build_signal(self.name, symbol, bars, stop, target, f"breakout above {high}")

    def scaled(self, factor: Decimal) -> OpeningRangeBreakout:
        return replace(
            self, volume_mult=self.volume_mult * factor, reward_ratio=self.reward_ratio * factor
        )


@dataclass(frozen=True)
class MeanReversion(Strategy):
    """Long after a stretched drop (z-score) once a bullish bar appears; target is the mean."""

    lookback: int = 20
    z_entry: Decimal = Decimal("2")
    stop_std: Decimal = Decimal("1.5")
    name: str = "mean_reversion"

    def evaluate(self, symbol: str, bars: Sequence[Bar]) -> Signal | None:
        if len(bars) < self.lookback:
            return None
        window = [b.close for b in bars[-self.lookback :]]
        sd = stdev(window)
        if sd == 0:
            return None
        mean = sma(window)
        last = bars[-1]
        z = (last.close - mean) / sd
        if z > -self.z_entry or last.close <= last.open:
            return None
        stop = last.close - self.stop_std * sd
        return build_signal(
            self.name,
            symbol,
            bars,
            stop,
            mean,
            f"z-score {z:.2f}, target is the {self.lookback}-bar mean",
        )

    def scaled(self, factor: Decimal) -> MeanReversion:
        return replace(self, z_entry=self.z_entry * factor, stop_std=self.stop_std * factor)


@dataclass(frozen=True)
class Momentum(Strategy):
    """Long on a new N-bar high above the SMA with a volume surge; ATR based stop and target."""

    lookback: int = 12
    sma_period: int = 20
    volume_mult: Decimal = Decimal("1.5")
    atr_stop: Decimal = Decimal("1.5")
    reward_ratio: Decimal = Decimal("2")
    name: str = "momentum"

    def evaluate(self, symbol: str, bars: Sequence[Bar]) -> Signal | None:
        need = max(self.lookback + 1, self.sma_period, 15)
        if len(bars) < need:
            return None
        last = bars[-1]
        prior_high = max(b.high for b in bars[-self.lookback - 1 : -1])
        if last.close <= prior_high:
            return None
        if last.close <= sma([b.close for b in bars[-self.sma_period :]]):
            return None
        if Decimal(last.volume) < self.volume_mult * avg_volume(bars[-self.lookback - 1 : -1]):
            return None
        a = atr(bars)
        stop = last.close - self.atr_stop * a
        target = last.close + self.reward_ratio * self.atr_stop * a
        return build_signal(self.name, symbol, bars, stop, target, f"new {self.lookback}-bar high")

    def scaled(self, factor: Decimal) -> Momentum:
        return replace(
            self,
            volume_mult=self.volume_mult * factor,
            atr_stop=self.atr_stop * factor,
            reward_ratio=self.reward_ratio * factor,
        )


def default_strategies() -> list[Strategy]:
    return [OpeningRangeBreakout(), MeanReversion(), Momentum()]
