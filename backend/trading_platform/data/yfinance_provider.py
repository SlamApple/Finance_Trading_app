"""Delayed data via yfinance (optional dependency: pip install -r requirements-yfinance.txt).

Free data is delayed and not suitable for live intraday execution; the engine refuses
ACTIVE mode on any provider whose `source` is not REALTIME.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from trading_platform.data.base import DataQualityError, validate_bars
from trading_platform.data.synthetic import DEFAULT_UNIVERSE
from trading_platform.domain import Bar, DataSource, Instrument
from trading_platform.market_calendar import BERLIN

log = logging.getLogger(__name__)


class YFinanceProvider:
    name = "yfinance"
    source = DataSource.DELAYED

    def __init__(self, instruments: list[Instrument] | None = None, timeout: float = 15.0) -> None:
        self._instruments = instruments or list(DEFAULT_UNIVERSE)
        self.timeout = timeout
        self._cache: dict[tuple[str, date], list[Bar]] = {}

    def universe(self) -> list[Instrument]:
        return list(self._instruments)

    def _yf(self) -> Any:
        try:
            import yfinance  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise RuntimeError("yfinance is not installed (see requirements-yfinance.txt)") from exc
        return yfinance

    def get_bars(self, symbol: str, day: date) -> list[Bar]:
        key = (symbol, day)
        if key in self._cache and day < datetime.now(BERLIN).date():
            return list(self._cache[key])
        yf = self._yf()
        frame = yf.Ticker(symbol).history(
            start=day.isoformat(),
            end=(day + timedelta(days=1)).isoformat(),
            interval="5m",
            timeout=self.timeout,
        )
        bars: list[Bar] = []
        for ts, row in frame.iterrows():
            stamp = ts.to_pydatetime().astimezone(BERLIN)
            bars.append(
                Bar(
                    ts=stamp,
                    open=_d(row["Open"]),
                    high=_d(row["High"]),
                    low=_d(row["Low"]),
                    close=_d(row["Close"]),
                    volume=int(row["Volume"]),
                )
            )
        bars.sort(key=lambda b: b.ts)
        try:
            validate_bars(bars)
        except DataQualityError:
            log.warning("rejected low-quality data", extra={"symbol": symbol, "day": str(day)})
            raise
        self._cache[key] = bars
        return list(bars)


def _d(x: Any) -> Decimal:
    return Decimal(str(round(float(x), 4)))
