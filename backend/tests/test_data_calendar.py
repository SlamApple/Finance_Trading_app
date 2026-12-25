from __future__ import annotations

import sys
import types
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest

from trading_platform.data import DataQualityError, SyntheticProvider, validate_bars
from trading_platform.data.yfinance_provider import YFinanceProvider
from trading_platform.domain import Bar, DataSource
from trading_platform.market_calendar import (
    BERLIN,
    XetraCalendar,
    easter_sunday,
    to_berlin,
    to_utc,
    xetra_holidays,
)


@pytest.mark.parametrize(
    ("year", "expected"),
    [(2024, date(2024, 3, 31)), (2025, date(2025, 4, 20)), (2026, date(2026, 4, 5))],
)
def test_easter(year, expected):
    assert easter_sunday(year) == expected


def test_holidays_and_trading_days():
    cal = XetraCalendar()
    assert date(2026, 4, 3) in xetra_holidays(2026)  # Good Friday
    assert date(2026, 4, 6) in xetra_holidays(2026)  # Easter Monday
    assert not cal.is_trading_day(date(2026, 12, 25))
    assert not cal.is_trading_day(date(2026, 12, 26))  # Saturday and holiday
    assert not cal.is_trading_day(date(2026, 12, 27))  # Sunday
    assert cal.is_trading_day(date(2026, 12, 28))  # Monday
    days = list(cal.trading_days(date(2026, 12, 21), date(2026, 12, 31)))
    assert days == [
        date(2026, 12, 21),
        date(2026, 12, 22),
        date(2026, 12, 23),
        date(2026, 12, 28),
        date(2026, 12, 29),
        date(2026, 12, 30),
    ]
    assert cal.session(date(2026, 12, 25)) is None


def test_extra_holiday_and_session_times():
    cal = XetraCalendar(extra_holidays={date(2026, 3, 2)})
    assert not cal.is_trading_day(date(2026, 3, 2))
    start, end = cal.session(date(2026, 3, 3))
    assert start.hour == 9 and end.hour == 17 and end.minute == 30


def test_flatten_and_cutoff_respect_early_close():
    day = date(2026, 3, 3)
    normal = XetraCalendar()
    assert normal.flatten_at(day, time(17, 15)).time() == time(17, 15)
    assert normal.entry_cutoff(day, time(16, 30)).time() == time(16, 30)
    early = XetraCalendar(early_close={day: time(13, 0)})
    assert early.flatten_at(day, time(17, 15)).time() == time(12, 45)
    assert early.entry_cutoff(day, time(16, 30)).time() == time(12, 0)
    with pytest.raises(ValueError):
        normal.flatten_at(date(2026, 12, 25), time(17, 15))
    with pytest.raises(ValueError):
        normal.entry_cutoff(date(2026, 12, 25), time(16, 30))


def test_timezone_helpers():
    ts = datetime(2026, 3, 3, 9, 0, tzinfo=BERLIN)
    assert to_utc(ts).hour == 8
    assert to_berlin(to_utc(ts)) == ts
    with pytest.raises(ValueError):
        to_utc(datetime(2026, 3, 3, 9, 0))
    with pytest.raises(ValueError):
        to_berlin(datetime(2026, 3, 3, 9, 0))


def test_synthetic_is_deterministic_and_valid():
    p = SyntheticProvider(seed=7)
    day = date(2026, 3, 3)
    a = p.get_bars("SAP.DE", day)
    b = SyntheticProvider(seed=7).get_bars("SAP.DE", day)
    assert a == b
    assert a != SyntheticProvider(seed=8).get_bars("SAP.DE", day)
    assert len(a) == 102  # 09:00 .. 17:25 start times, 5 minute bars
    assert a[0].ts.hour == 9 and a[-1].ts.hour == 17 and a[-1].ts.minute == 25
    validate_bars(a)
    assert p.source == DataSource.SYNTHETIC
    assert p.get_bars("SAP.DE", date(2026, 12, 25)) == []
    assert len(p.universe()) >= 5


def _bar(minute: int, o="10", h="11", low="9", c="10", v=100) -> Bar:
    ts = datetime(2026, 3, 3, 9, 0, tzinfo=BERLIN) + timedelta(minutes=minute)
    return Bar(ts, Decimal(o), Decimal(h), Decimal(low), Decimal(c), v)


@pytest.mark.parametrize(
    ("bars", "match"),
    [
        ([Bar(datetime(2026, 3, 3, 9, 0), *(Decimal(1),) * 4, 1)], "naive"),
        ([_bar(0, o="0")], "non-positive"),
        ([_bar(0, h="9.5", low="9", o="10", c="10")], "inconsistent"),
        ([_bar(0, v=-1)], "negative volume"),
        ([_bar(5), _bar(5)], "strictly increasing"),
        ([_bar(0), _bar(50)], "gap"),
        ([_bar(0), _bar(5, o="30", h="40", low="29", c="35")], "outlier"),
    ],
)
def test_validate_bars_rejects(bars, match):
    with pytest.raises(DataQualityError, match=match):
        validate_bars(bars)


def test_validate_bars_staleness():
    bars = [_bar(0), _bar(5)]
    now = datetime(2026, 3, 3, 9, 10, tzinfo=BERLIN).astimezone(UTC)
    validate_bars(bars, now=now, max_stale=timedelta(minutes=1))
    with pytest.raises(DataQualityError, match="stale"):
        validate_bars(bars, now=now + timedelta(hours=1), max_stale=timedelta(minutes=1))


class _FakeFrame:
    def __init__(self, rows):
        self._rows = rows

    def iterrows(self):
        return iter(self._rows)


class _FakeTs:
    def __init__(self, dt):
        self._dt = dt

    def to_pydatetime(self):
        return self._dt


def _install_fake_yfinance(monkeypatch, rows):
    calls = []

    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **kwargs):
            calls.append(kwargs)
            return _FakeFrame(rows)

    module = types.ModuleType("yfinance")
    module.Ticker = Ticker  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "yfinance", module)
    return calls


def test_yfinance_provider_converts_and_caches(monkeypatch):
    day = date(2026, 3, 3)
    base = datetime(2026, 3, 3, 8, 0, tzinfo=UTC)
    rows = [
        (
            _FakeTs(base + timedelta(minutes=5 * i)),
            {"Open": 10.0, "High": 10.5, "Low": 9.9, "Close": 10.2, "Volume": 1000},
        )
        for i in range(3)
    ]
    calls = _install_fake_yfinance(monkeypatch, rows)
    p = YFinanceProvider()
    bars = p.get_bars("SAP.DE", day)
    assert len(bars) == 3 and bars[0].ts.hour == 9  # converted to Berlin time
    assert bars[0].close == Decimal("10.2")
    assert p.source == DataSource.DELAYED
    p.get_bars("SAP.DE", day)
    assert len(calls) == 1  # past days are cached
    assert p.universe()


def test_yfinance_provider_rejects_bad_data(monkeypatch):
    base = datetime(2026, 3, 3, 8, 0, tzinfo=UTC)
    rows = [(_FakeTs(base), {"Open": 0.0, "High": 1, "Low": 0, "Close": 1, "Volume": 1})]
    _install_fake_yfinance(monkeypatch, rows)
    with pytest.raises(DataQualityError):
        YFinanceProvider().get_bars("SAP.DE", date(2026, 3, 3))
