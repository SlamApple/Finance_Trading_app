"""Xetra trading calendar (Europe/Berlin).

Defaults follow the published Xetra schedule (continuous trading 09:00-17:30 and the
holidays below). VERIFY against Deutsche Boerse before live use; `early_close` and
`extra_holidays` let you apply corrections without code changes.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")


def to_berlin(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        raise ValueError("naive datetime not allowed")
    return ts.astimezone(BERLIN)


def to_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        raise ValueError("naive datetime not allowed")
    return ts.astimezone(UTC)


def easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = (h + ell - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def xetra_holidays(year: int) -> set[date]:
    easter = easter_sunday(year)
    return {
        date(year, 1, 1),
        easter - timedelta(days=2),  # Good Friday
        easter + timedelta(days=1),  # Easter Monday
        date(year, 5, 1),
        date(year, 12, 24),
        date(year, 12, 25),
        date(year, 12, 26),
        date(year, 12, 31),
    }


@dataclass
class XetraCalendar:
    open_time: time = time(9, 0)
    close_time: time = time(17, 30)
    early_close: dict[date, time] = field(default_factory=dict)
    extra_holidays: set[date] = field(default_factory=set)

    def is_holiday(self, day: date) -> bool:
        return day in xetra_holidays(day.year) or day in self.extra_holidays

    def is_trading_day(self, day: date) -> bool:
        return day.weekday() < 5 and not self.is_holiday(day)

    def trading_days(self, start: date, end: date) -> Iterator[date]:
        """All trading days from start to end, both inclusive."""
        day = start
        while day <= end:
            if self.is_trading_day(day):
                yield day
            day += timedelta(days=1)

    def close_at(self, day: date) -> time:
        return self.early_close.get(day, self.close_time)

    def session(self, day: date) -> tuple[datetime, datetime] | None:
        if not self.is_trading_day(day):
            return None
        return (
            datetime.combine(day, self.open_time, BERLIN),
            datetime.combine(day, self.close_at(day), BERLIN),
        )

    def entry_cutoff(self, day: date, configured: time) -> datetime:
        """No new entries after this moment (never later than 60 min before close)."""
        sess = self.session(day)
        if sess is None:
            raise ValueError(f"{day} is not a trading day")
        latest = sess[1] - timedelta(minutes=60)
        return min(datetime.combine(day, configured, BERLIN), latest)

    def flatten_at(self, day: date, configured: time) -> datetime:
        """All positions must be closed by this moment (never later than 15 min before close)."""
        sess = self.session(day)
        if sess is None:
            raise ValueError(f"{day} is not a trading day")
        latest = sess[1] - timedelta(minutes=15)
        return min(datetime.combine(day, configured, BERLIN), latest)
