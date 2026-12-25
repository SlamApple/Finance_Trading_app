"""Request bodies. All inputs are validated (type, range, allow-lists); unknown fields are rejected."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_SIM_DAYS = 40
MAX_BACKTEST_DAYS = 120


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SettingsUpdate(_Body):
    starting_capital: Decimal | None = Field(default=None, gt=0, le=10_000_000, decimal_places=2)
    capital_reason: str = Field(default="", max_length=200)
    depot: Literal["pure", "classic"] | None = None
    profile: str | None = Field(default=None, max_length=32)
    data_source: Literal["synthetic", "delayed"] | None = None
    win_probability: dict[str, Decimal] | None = None

    @model_validator(mode="after")
    def _check_probabilities(self) -> SettingsUpdate:
        for name, p in (self.win_probability or {}).items():
            if not (Decimal("0.05") <= p <= Decimal("0.95")):
                raise ValueError(f"win probability for {name} must be between 0.05 and 0.95")
        return self


class DateRange(_Body):
    start: date
    end: date

    @model_validator(mode="after")
    def _order(self) -> DateRange:
        if self.end < self.start:
            raise ValueError("end must not be before start")
        return self


class SimulationRequest(DateRange):
    @model_validator(mode="after")
    def _span(self) -> SimulationRequest:
        if (self.end - self.start).days >= MAX_SIM_DAYS * 2:
            raise ValueError("range too long for one simulation run")
        return self


class BacktestRequest(DateRange):
    capital: Decimal | None = Field(default=None, gt=0, le=10_000_000)


class ModeRequest(_Body):
    mode: Literal["TEST", "ACTIVE"]
    confirm: str = Field(default="", max_length=64)
