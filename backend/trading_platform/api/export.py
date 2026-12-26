"""Transaction export (CSV and XLSX). Text cells are neutralised against spreadsheet formula injection."""

from __future__ import annotations

import csv
import io
from decimal import Decimal
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font

# (key, header, kind) where kind is text | int | money | price
COLUMNS: list[tuple[str, str, str]] = [
    ("id", "ID", "int"),
    ("ts_berlin", "Time (Europe/Berlin)", "text"),
    ("ts_utc", "Time (UTC)", "text"),
    ("mode", "Mode", "text"),
    ("data_source", "Data source", "text"),
    ("symbol", "Symbol", "text"),
    ("isin", "ISIN", "text"),
    ("name", "Name", "text"),
    ("side", "Side", "text"),
    ("quantity", "Quantity", "int"),
    ("price", "Price (EUR)", "price"),
    ("gross_amount", "Gross amount (EUR)", "money"),
    ("commission", "Commission (EUR)", "money"),
    ("exchange_fee", "Exchange fee (EUR)", "money"),
    ("third_party_fee", "Third-party fee (EUR)", "money"),
    ("fees_total", "Total fees (EUR)", "money"),
    ("net_amount", "Net cash movement (EUR)", "money"),
    ("realized_pnl", "Realized P&L (EUR)", "money"),
    ("strategy", "Strategy", "text"),
    ("order_id", "Order ID", "text"),
    ("client_order_id", "Client order ID", "text"),
    ("reversal_of", "Reversal of", "int"),
    ("note", "Note", "text"),
]
_DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def neutralize(value: object) -> str:
    """Prefix text that a spreadsheet could interpret as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_DANGEROUS_PREFIXES) else text


def _number(value: Any, kind: str) -> Decimal | int | None:
    if value is None or value == "":
        return None
    return int(value) if kind == "int" else Decimal(str(value))


def _cell_values(
    row: dict[str, Any], columns: list[tuple[str, str, str]] = COLUMNS
) -> list[object]:
    out: list[object] = []
    for key, _header, kind in columns:
        out.append(neutralize(row.get(key)) if kind == "text" else _number(row.get(key), kind))
    return out


def _totals_row(totals: dict[str, Any]) -> list[object]:
    values: dict[str, object] = {
        "ts_berlin": "TOTAL",
        "fees_total": Decimal(totals["fees_total"]),
        "net_amount": Decimal(totals["net_amount"]),
        "realized_pnl": Decimal(totals["realized_pnl"]),
    }
    return [values.get(key) for key, _h, _k in COLUMNS]


def to_csv(rows: list[dict[str, Any]], totals: dict[str, Any]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([h for _k, h, _t in COLUMNS])
    for row in rows:
        writer.writerow(["" if v is None else v for v in _cell_values(row)])
    writer.writerow(["" if v is None else v for v in _totals_row(totals)])
    return buf.getvalue().encode("utf-8-sig")  # BOM so Excel detects UTF-8


DAILY_BOOK_COLUMNS: list[tuple[str, str, str]] = [
    ("day", "Day", "text"),
    ("mode", "Mode", "text"),
    ("data_source", "Data source", "text"),
    ("profile", "Profile", "text"),
    ("depot", "Depot", "text"),
    ("opening_equity", "Opening equity (EUR)", "money"),
    ("closing_equity", "Closing equity (EUR)", "money"),
    ("gross_pnl", "Gross P&L (EUR)", "money"),
    ("fees", "Fees (EUR)", "money"),
    ("net_pnl", "Net P&L (EUR)", "money"),
    ("trades", "Trades", "int"),
    ("reconciled", "Reconciled", "text"),
    ("locked", "Locked", "text"),
    ("reconciliation_notes", "Notes", "text"),
    ("closed_at", "Closed at", "text"),
]
AUDIT_COLUMNS: list[tuple[str, str, str]] = [
    ("id", "ID", "int"),
    ("ts", "Time (UTC)", "text"),
    ("mode", "Mode", "text"),
    ("category", "Category", "text"),
    ("action", "Action", "text"),
    ("actor", "Actor", "text"),
    ("details", "Details", "text"),
]


def table_csv(columns: list[tuple[str, str, str]], rows: list[dict[str, Any]]) -> bytes:
    """Generic CSV: text cells are neutralised, numbers stay numbers (so a negative stays valid)."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([header for _k, header, _t in columns])
    for row in rows:
        writer.writerow(["" if v is None else v for v in _cell_values(row, columns)])
    return buf.getvalue().encode("utf-8-sig")


def to_xlsx(rows: list[dict[str, Any]], totals: dict[str, Any]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Transactions"
    ws.append([h for _k, h, _t in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ws.freeze_panes = "A2"
    for row in rows:
        ws.append(_cell_values(row))
    ws.append(_totals_row(totals))
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for idx, (_key, header, kind) in enumerate(COLUMNS, start=1):
        letter = ws.cell(row=1, column=idx).column_letter
        ws.column_dimensions[letter].width = max(12, min(40, len(header) + 2))
        if kind in ("money", "price"):
            fmt = "0.0000" if kind == "price" else "0.00"
            for r in range(2, ws.max_row + 1):
                ws.cell(row=r, column=idx).number_format = fmt
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
