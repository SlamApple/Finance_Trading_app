from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from helpers import flat_bars, mk

from trading_platform.costs import CostModel
from trading_platform.data import SyntheticProvider
from trading_platform.domain import DepotType, Instrument, LiquidityClass, Signal
from trading_platform.scanner import Scanner
from trading_platform.strategies import (
    MeanReversion,
    Momentum,
    OpeningRangeBreakout,
    default_strategies,
)
from trading_platform.strategies.base import build_signal
from trading_platform.strategies.indicators import atr, avg_volume, sma, stdev, true_ranges

d = Decimal


def orb_bars():
    bars = flat_bars(6)  # opening range 99.5 .. 100.5
    bars.append(mk(6, 100, 100.4, 99.8, 100.3, 1000))  # inside the range
    bars.append(mk(7, 100.3, 101.1, 100.2, 101, 3000))  # breakout on volume
    return bars


def test_indicators():
    assert sma([d(1), d(2), d(3)]) == d(2)
    assert stdev([d(2), d(4), d(4), d(4), d(5), d(5), d(7), d(9)]) == d(2)
    with pytest.raises(ValueError):
        sma([])
    bars = [mk(0, 10, 11, 9, 10), mk(1, 10, 13, 10, 12)]
    assert true_ranges(bars) == [d(2), d(3)]
    assert atr(bars) == d("2.5")
    assert avg_volume(bars) == d(1000)


def test_orb_signal_and_geometry():
    sig = OpeningRangeBreakout().evaluate("X", orb_bars())
    assert sig is not None
    assert sig.entry == d(101) and sig.stop == d("99.5")
    assert sig.target == d(101) + 2 * d("1.5")
    assert sig.ts == orb_bars()[-1].ts + timedelta(minutes=5)
    assert sig.strategy == "orb"


def test_orb_requires_breakout_volume_and_first_bar_only():
    s = OpeningRangeBreakout()
    assert s.evaluate("X", flat_bars(5)) is None  # not enough bars
    low_vol = orb_bars()
    low_vol[-1] = mk(7, 100.3, 101.1, 100.2, 101, 1000)
    assert s.evaluate("X", low_vol) is None
    no_break = orb_bars()
    no_break[-1] = mk(7, 100.3, 100.6, 100.2, 100.4, 3000)
    assert s.evaluate("X", no_break) is None
    second = orb_bars()
    second[-2] = mk(6, 100, 101.2, 99.9, 101.0, 1000)  # already broke out before
    second[-1] = mk(7, 101, 101.8, 100.9, 101.7, 3000)
    assert s.evaluate("X", second) is None


def mr_bars(last_close="98", last_open="97.5"):
    bars = [mk(i, 100, 100.3, 99.8, 100 + (i % 2) * d("0.2"), 1000) for i in range(19)]
    bars.append(mk(19, last_open, 98.6, 97.4, last_close, 1000))
    return bars


def test_mean_reversion():
    s = MeanReversion()
    sig = s.evaluate("X", mr_bars())
    assert sig is not None and sig.entry == d(98) and sig.target > sig.entry > sig.stop
    assert s.evaluate("X", mr_bars(last_close="97.5", last_open="98")) is None  # bearish bar
    assert s.evaluate("X", flat_bars(10)) is None  # too short
    assert s.evaluate("X", flat_bars(25)) is None  # zero deviation
    assert s.evaluate("X", mr_bars(last_close="100.1", last_open="100")) is None  # not stretched


def momentum_bars():
    bars = [mk(i, 100, 100.4, 99.7, 100 + (i % 3) * d("0.1"), 1000) for i in range(24)]
    bars.append(mk(24, 100.2, 101.3, 100.1, 101.2, 5000))
    return bars


def test_momentum():
    s = Momentum()
    sig = s.evaluate("X", momentum_bars())
    assert sig is not None and sig.entry == d("101.2") and sig.stop < sig.entry < sig.target
    assert s.evaluate("X", flat_bars(10)) is None
    lowvol = momentum_bars()
    lowvol[-1] = mk(24, 100.2, 101.3, 100.1, 101.2, 1000)
    assert s.evaluate("X", lowvol) is None
    nobreak = momentum_bars()
    nobreak[-1] = mk(24, 100.2, 100.4, 100.1, 100.3, 5000)
    assert s.evaluate("X", nobreak) is None
    below_sma = momentum_bars()
    for i in range(24):
        below_sma[i] = mk(i, 105, 105.4, 104.7, 105, 1000)
    below_sma[-1] = mk(24, 100.2, 106, 100.1, 105.8, 5000)
    below_sma[-1] = mk(24, 100.2, 105.3, 100.1, 104.9, 5000)  # below the SMA of ~105
    assert s.evaluate("X", below_sma) is None


def test_build_signal_rejects_bad_geometry():
    bars = flat_bars(3)
    assert build_signal("t", "X", bars, d("101"), d("102"), "") is None  # stop above entry
    assert build_signal("t", "X", bars, d("99"), d("99.5"), "") is None  # target below entry
    assert build_signal("t", "X", bars, d("99.99"), d("105"), "") is None  # stop too tight
    assert build_signal("t", "X", bars, d("80"), d("105"), "") is None  # stop too wide
    assert build_signal("t", "X", bars, d("98"), d("104"), "ok") is not None


def test_scaled_strategies_change_parameters():
    for s in default_strategies():
        scaled = s.scaled(d("1.2"))
        assert scaled != s and scaled.name == s.name


def test_strategies_are_pure_on_prefixes():
    """Evaluating a prefix must give the same answer regardless of what comes later."""
    provider = SyntheticProvider(seed=3)
    bars = provider.get_bars("SAP.DE", date(2026, 3, 3))
    for strat in default_strategies():
        for i in range(25, len(bars), 7):
            prefix = bars[:i]
            assert strat.evaluate("SAP.DE", prefix) == strat.evaluate("SAP.DE", list(bars[:i]))
            sig = strat.evaluate("SAP.DE", prefix)
            if sig:
                assert sig.ts == prefix[-1].ts + timedelta(minutes=5)


INST = Instrument("X", "DE0000000000", "X AG", LiquidityClass.HIGH)


def sig(entry="100", stop="99", target="103", strategy="orb"):
    return Signal("X", strategy, orb_bars()[-1].ts, d(entry), d(stop), d(target), "")


def test_scanner_accepts_good_and_rejects_costly_trades():
    scanner = Scanner(default_strategies(), CostModel(DepotType.PURE))
    good = scanner.evaluate_signal(sig(target="106"), INST, d("2000"), d("1.5"))
    assert good.accepted and good.net_edge > 0 and good.edge_to_cost >= d("1.5")
    # tiny target: expected gross edge cannot beat the cost
    bad = scanner.evaluate_signal(sig(target="100.2"), INST, d("2000"), d("1.5"))
    assert not bad.accepted and "not positive" in bad.reject_reason
    # positive but below the profile's required ratio
    mid = scanner.evaluate_signal(sig(target="103"), INST, d("2000"), d("50"))
    assert not mid.accepted and "below required" in mid.reject_reason


def test_classic_depot_rejects_what_pure_accepts():
    pure = Scanner([], CostModel(DepotType.PURE))
    classic = Scanner([], CostModel(DepotType.CLASSIC))
    s = sig(target="104")  # expected gross edge about 20 EUR on 2000 EUR
    assert pure.evaluate_signal(s, INST, d("2000"), d("1")).accepted
    assert not classic.evaluate_signal(s, INST, d("2000"), d("1")).accepted


def test_scan_ranks_filters_and_respects_allowed_strategies():
    scanner = Scanner([OpeningRangeBreakout()], CostModel(DepotType.PURE))
    bars = {"X": orb_bars(), "Y": flat_bars(8)}
    instruments = {"X": INST, "Y": Instrument("Y", "DE1", "Y", LiquidityClass.HIGH), "Z": INST}
    result = scanner.scan(bars, instruments, d("2000"), d("1"))
    assert len(result) == 1 and result[0].signal.symbol == "X"
    assert scanner.scan(bars, instruments, d("2000"), d("1"), allowed_strategies=["momentum"]) == []
    # illiquid (turnover too small compared to the position) is filtered out
    thin = {"X": [mk(i, 100, 100.5, 99.5, 100, 1) for i in range(8)]}
    assert scanner.scan(thin, instruments, d("2000"), d("1")) == []
    assert scanner.scan({"X": []}, instruments, d("2000"), d("1")) == []
    assert scanner.scan({"unknown": orb_bars()}, instruments, d("2000"), d("1")) == []


def test_scan_sorting_prefers_accepted_then_higher_net_edge():
    scanner = Scanner([], CostModel(DepotType.PURE))
    a = scanner.evaluate_signal(sig(target="106"), INST, d("2000"), d("1"))
    b = scanner.evaluate_signal(sig(target="110"), INST, d("2000"), d("1"))
    c = scanner.evaluate_signal(sig(target="100.2"), INST, d("2000"), d("1"))
    ranked = sorted([c, a, b], key=lambda x: (not x.accepted, -x.net_edge))
    assert ranked == [b, a, c]
