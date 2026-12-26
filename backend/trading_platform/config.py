"""Runtime configuration, loaded from environment variables (prefix TP_)."""

from __future__ import annotations

from datetime import time
from decimal import Decimal
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DISCLAIMER = (
    "Trading involves the risk of losing money. Profit is NOT guaranteed. "
    "Backtest and paper-trading results do not predict live results. "
    "Use at your own risk; this is not investment or tax advice."
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TP_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./trading.db"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    cors_origin: str = "http://127.0.0.1:5173"

    viewer_token: SecretStr | None = None
    operator_token: SecretStr | None = None
    admin_token: SecretStr | None = None
    # While the mode is TEST, the local dashboard may work without a token (operator rights only).
    # Switching to ACTIVE always needs the admin token. Off by default (everything needs a token).
    open_test_mode: bool = False

    # comdirect REST API (only needed for ACTIVE mode); secrets come from the environment only
    comdirect_client_id: SecretStr | None = None
    comdirect_client_secret: SecretStr | None = None
    comdirect_username: SecretStr | None = None
    comdirect_password: SecretStr | None = None
    comdirect_live_orders: bool = False  # False = dry run: no order is ever sent

    start_capital: Decimal = Decimal("2000")
    depot_type: Literal["pure", "classic"] = "pure"
    risk_profile: str = "conservative"

    # Europe/Berlin local times
    entry_cutoff: time = time(16, 30)
    flatten_by: time = time(17, 15)

    rate_limit_per_minute: int = Field(default=240, ge=1)

    # Auto trade worker: seconds between replayed 5-minute bars (0 = as fast as possible)
    worker_bar_seconds: float = Field(default=0.2, ge=0, le=300)
    # Serve the built dashboard (frontend/dist) from this API, so only one process is needed
    serve_frontend: bool = False

    @field_validator("host")
    @classmethod
    def _no_wildcard_bind(cls, v: str) -> str:
        # Security rule: never bind to all interfaces.
        if v in {"0.0.0.0", "::", ""}:  # noqa: S104 - this is the rejection list
            raise ValueError("binding to all interfaces is not allowed; use 127.0.0.1")
        return v

    @field_validator("start_capital")
    @classmethod
    def _capital_positive(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("start capital must be positive")
        return v
