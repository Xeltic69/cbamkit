"""CSV input for :func:`cbamkit.calculate`: parse a file of import lines."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation

from .calc import CalcError, ImportLine

COLUMNS = {
    "line_id": "free text identifier",
    "cn_code": "8-digit CN code or 10-digit TARIC code (required)",
    "origin": "country of origin, ISO 3166 alpha-2 or name as printed in the act (required)",
    "net_mass_t": "net mass in tonnes (required)",
    "import_date": "YYYY-MM-DD, selects the quarterly certificate price in 2026",
    "actual_direct_see": "verified actual direct specific embedded emissions, tCO2e/t",
    "actual_indirect_see": "verified actual indirect specific embedded emissions, tCO2e/t",
    "actual_sefa": "specific embedded free allocation from the operator, tCO2e/t",
    "carbon_price_eff_eur_per_t": "certified effective carbon price paid, EUR per tonne of good",
    "default_carbon_price_eur_per_tco2e": "Commission default carbon price for the country, EUR/tCO2e",
    "production_route": "benchmark route letter(s) A-L overriding the default-table route",
}


MAX_ABS = Decimal(10) ** 12


def parse_decimal(v: str) -> Decimal:
    """Parse a finite decimal number of sane magnitude (decimal comma accepted)."""
    try:
        d = Decimal(v.strip().replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"not a number: {v!r}") from None
    if not d.is_finite() or abs(d) >= MAX_ABS:
        raise ValueError(f"not a finite number below 1e12: {v!r}")
    return d


def _cell(row: dict[str, str | None], key: str) -> str:
    v = row.get(key)
    return v.strip() if isinstance(v, str) else ""


def _dec(row: dict[str, str | None], key: str, n: int) -> Decimal | None:
    v = _cell(row, key)
    if not v:
        return None
    try:
        return parse_decimal(v)
    except ValueError:
        raise CalcError(f"row {n}: column {key} is not a finite number: {v!r}") from None


def _date(row: dict[str, str | None], n: int) -> date | None:
    v = _cell(row, "import_date")
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise CalcError(f"row {n}: invalid import_date {v!r} (expected YYYY-MM-DD)") from None


def read_lines(text: str) -> list[ImportLine]:
    """Parse import lines from CSV text (comma or semicolon separated).

    Raises CalcError with the row number for any malformed input.
    """
    text = text.lstrip("﻿")
    first = next((ln for ln in text.splitlines() if ln.strip()), None)
    if first is None:
        raise CalcError("input CSV is empty (expected a header row: cn_code,origin,net_mass_t,...)")
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(first, delimiters=",;")
    except csv.Error:
        dialect = csv.excel  # single column or unknown delimiter: report missing columns below
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    try:
        fields = [f.strip() for f in reader.fieldnames or []]
        reader.fieldnames = fields
        missing = {"cn_code", "origin", "net_mass_t"} - set(fields)
        if missing:
            raise CalcError(
                f"missing required column(s): {', '.join(sorted(missing))} "
                "(header must be comma- or semicolon-separated)"
            )
        out = []
        for n, row in enumerate(reader, 2):
            if not any(_cell(row, k) for k in fields):
                continue  # blank line
            for key in ("cn_code", "origin"):
                if not _cell(row, key):
                    raise CalcError(f"row {n}: {key} is empty")
            mass = _dec(row, "net_mass_t", n)
            if mass is None:
                raise CalcError(f"row {n}: net_mass_t is empty")
            out.append(_line(row, n, mass))
    except csv.Error as exc:
        raise CalcError(f"malformed CSV: {exc}") from None
    return out


def _line(row: dict[str, str | None], n: int, mass: Decimal) -> ImportLine:
    return ImportLine(
        line_id=_cell(row, "line_id") or str(n - 1),
        cn_code=_cell(row, "cn_code"),
        origin=_cell(row, "origin"),
        net_mass_t=mass,
        import_date=_date(row, n),
        actual_direct_see=_dec(row, "actual_direct_see", n),
        actual_indirect_see=_dec(row, "actual_indirect_see", n),
        actual_sefa=_dec(row, "actual_sefa", n),
        carbon_price_eff_eur_per_t=_dec(row, "carbon_price_eff_eur_per_t", n),
        default_carbon_price_eur_per_tco2e=_dec(row, "default_carbon_price_eur_per_tco2e", n),
        production_route=_cell(row, "production_route").upper() or None,
    )
