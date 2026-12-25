"""Money helpers. The platform is EUR only and always uses Decimal, never float."""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

CURRENCY = "EUR"
ZERO = Decimal("0")
CENT = Decimal("0.01")


def D(value: object) -> Decimal:  # noqa: N802 - short constructor, used everywhere
    """Convert to Decimal without going through float for str/int/Decimal inputs."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    return Decimal(str(value))


def eur(value: Decimal) -> Decimal:
    """Round to whole cents (half up), the way invoices are rounded."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def floor_int(value: Decimal) -> int:
    """Round toward zero to an integer (used for share quantities)."""
    return int(value.quantize(Decimal("1"), rounding=ROUND_DOWN))


def format_eur_de(value: Decimal) -> str:
    """German formatting, for example 1.234,56 EUR."""
    q = eur(value)
    s = f"{q:,.2f}"
    s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} {CURRENCY}"
