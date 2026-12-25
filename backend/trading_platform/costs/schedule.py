"""Versioned comdirect fee schedule, loaded from JSON (not hard-coded in logic)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from trading_platform.domain import LiquidityClass, Venue
from trading_platform.money import D

DEFAULT_SCHEDULE_PATH = Path(__file__).with_name("fee_schedule.json")


@dataclass(frozen=True)
class ExchangeFee:
    pct: Decimal
    minimum: Decimal


@dataclass(frozen=True)
class FeeSchedule:
    version: str
    effective_date: str
    source: str
    classic_base: Decimal
    classic_pct: Decimal
    classic_min: Decimal
    classic_max: Decimal
    pure_flat: Decimal
    exchange_fees: dict[Venue, ExchangeFee]
    slippage_bps: dict[LiquidityClass, Decimal]

    @classmethod
    def from_dict(cls, raw: dict) -> FeeSchedule:  # type: ignore[type-arg]
        classic = raw["classic"]
        schedule = cls(
            version=raw["version"],
            effective_date=raw["effective_date"],
            source=raw["source"],
            classic_base=D(classic["base"]),
            classic_pct=D(classic["pct"]),
            classic_min=D(classic["min"]),
            classic_max=D(classic["max"]),
            pure_flat=D(raw["pure"]["flat"]),
            exchange_fees={
                Venue(k): ExchangeFee(D(v["pct"]), D(v["min"]))
                for k, v in raw["exchange_fees"].items()
            },
            slippage_bps={
                LiquidityClass(k): D(v)
                for k, v in raw["assumptions"]["slippage_bps_per_side"].items()
            },
        )
        schedule.validate()
        return schedule

    @classmethod
    def load(cls, path: Path = DEFAULT_SCHEDULE_PATH) -> FeeSchedule:
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def validate(self) -> None:
        if not (0 < self.classic_min <= self.classic_max):
            raise ValueError("classic min/max fee invalid")
        for venue in Venue:
            if venue not in self.exchange_fees:
                raise ValueError(f"missing exchange fee for {venue}")
        for cls_ in LiquidityClass:
            if cls_ not in self.slippage_bps:
                raise ValueError(f"missing slippage assumption for {cls_}")
        if any(v < 0 for v in self.slippage_bps.values()):
            raise ValueError("slippage must not be negative")
