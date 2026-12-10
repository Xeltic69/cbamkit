"""CSV input for :func:`cbamkit.calculate`: parse a file of import lines and an optional precursor file."""

from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation

from .calc import CalcError, ImportLine, Precursor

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

PRECURSOR_COLUMNS = {
    "line_id": "line_id of the complex good in the import CSV (required)",
    "cn_code": "CN code of the precursor (required)",
    "specific_mass": "m_i: tonnes of precursor consumed per tonne of good, incl. losses (required)",
    "origin": "country of production (ISO code or name); empty or 'unknown' = Annex IV defaults; "
    "EU Member State (code or English name) = zero",
    "actual_direct_see": "verified actual direct SEE of the precursor, tCO2e/t (else default value)",
    "actual_indirect_see": "verified actual indirect SEE of the precursor, tCO2e/t (only with actual_direct_see)",
    "actual_sefa": "specific embedded free allocation of the precursor, tCO2e/t",
    "production_route": "benchmark route letter(s) A-L of the precursor",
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


def _extra(row: dict[str, str | None]) -> list[str]:
    """Non-empty cells beyond the header (DictReader puts them under the key None)."""
    surplus = row.get(None)  # type: ignore[call-overload]
    return [c for c in surplus if isinstance(c, str) and c.strip()] if isinstance(surplus, list) else []


def _dec(row: dict[str, str | None], key: str, n: int, what: str = "input CSV") -> Decimal | None:
    v = _cell(row, key)
    if not v:
        return None
    try:
        return parse_decimal(v)
    except ValueError:
        raise CalcError(f"{what} row {n}: column {key} is not a finite number: {v!r}") from None


def _date(row: dict[str, str | None], n: int) -> date | None:
    v = _cell(row, "import_date")
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise CalcError(f"input CSV row {n}: invalid import_date {v!r} (expected YYYY-MM-DD)") from None


def _rows(text: str, required: tuple[str, ...], what: str) -> Iterator[tuple[int, dict[str, str | None]]]:
    """Yield (row number, row) of a comma- or semicolon-separated CSV, skipping blank lines."""
    text = text.lstrip("﻿")
    first = next((ln for ln in text.splitlines() if ln.strip()), None)
    if first is None:
        raise CalcError(f"{what} is empty (expected a header row: {','.join(required)},...)")
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(first, delimiters=",;")
    except csv.Error:
        dialect = csv.excel  # single column or unknown delimiter: report missing columns below
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    try:
        fields = [f.strip() for f in reader.fieldnames or []]
        reader.fieldnames = fields
        dupes = sorted({f for f in fields if f and fields.count(f) > 1})
        if dupes:
            # DictReader would silently keep the last of two equal columns
            raise CalcError(f"{what}: duplicate column(s) in the header: {', '.join(dupes)}")
        missing = set(required) - set(fields)
        if missing:
            raise CalcError(
                f"{what}: missing required column(s): {', '.join(sorted(missing))} "
                "(header must be comma- or semicolon-separated)"
            )
        for n, row in enumerate(reader, 2):
            if not any(_cell(row, k) for k in fields) and not _extra(row):
                continue  # blank line
            extra = _extra(row)
            if extra:
                # DictReader would silently drop the surplus cells; a typical cause is an unquoted
                # decimal comma ("1,5" read as 1 plus a stray 5) in a comma-separated file.
                sep = getattr(dialect, "delimiter", ",")
                cells = len(fields) + len(row.get(None) or ())  # type: ignore[call-overload]
                raise CalcError(
                    f"{what} row {n}: {cells} cells but the header has {len(fields)} columns "
                    f"(surplus: {', '.join(repr(x) for x in extra[:3])})"
                    + (
                        "; a decimal comma in a comma-separated file must be quoted (\"1,5\") or use ';' as separator"
                        if sep == ","
                        else ""
                    )
                )
            for key in required:
                if not _cell(row, key):
                    raise CalcError(f"{what} row {n}: {key} is empty")
            yield n, row
    except csv.Error as exc:
        raise CalcError(f"{what}: malformed CSV after line {reader.line_num}: {exc}") from None


def read_lines(text: str) -> list[ImportLine]:
    """Parse import lines from CSV text (comma or semicolon separated).

    Raises CalcError with the row number for any malformed input.
    """
    out = []
    for n, row in _rows(text, ("cn_code", "origin", "net_mass_t"), "input CSV"):
        mass = _dec(row, "net_mass_t", n)
        assert mass is not None
        out.append(_line(row, n, mass))
    return out


def read_precursors(text: str) -> dict[str, tuple[Precursor, ...]]:
    """Parse a precursor CSV (see ``PRECURSOR_COLUMNS``) into precursors grouped by ``line_id``."""
    out: dict[str, list[Precursor]] = {}
    for n, row in _rows(text, ("line_id", "cn_code", "specific_mass"), "precursor CSV"):
        mass = _dec(row, "specific_mass", n, "precursor CSV")
        assert mass is not None
        if mass < 0:
            raise CalcError(f"precursor CSV row {n}: specific_mass must not be negative")
        vals = {
            k: _dec(row, k, n, "precursor CSV") for k in ("actual_direct_see", "actual_indirect_see", "actual_sefa")
        }
        for k, v in vals.items():
            if v is not None and v < 0:
                raise CalcError(f"precursor CSV row {n}: {k} must not be negative")
        out.setdefault(_cell(row, "line_id"), []).append(
            Precursor(
                cn_code=_cell(row, "cn_code"),
                specific_mass=mass,
                origin=_cell(row, "origin"),
                actual_direct_see=vals["actual_direct_see"],
                actual_indirect_see=vals["actual_indirect_see"],
                actual_sefa=vals["actual_sefa"],
                production_route=_cell(row, "production_route").upper() or None,
            )
        )
    return {k: tuple(v) for k, v in out.items()}


def attach_precursors(lines: list[ImportLine], precursors: dict[str, tuple[Precursor, ...]]) -> list[ImportLine]:
    """Return ``lines`` with the precursors of each ``line_id`` attached.

    Raises CalcError for a precursor whose line_id is missing from, or not unique in, the import lines.
    """
    ids = Counter(ln.line_id for ln in lines)
    for key in precursors:
        if ids[key] != 1:
            problem = "not found" if not ids[key] else "not unique"
            raise CalcError(f"precursor CSV: line_id {key!r} is {problem} in the import CSV")
    return [replace(ln, precursors=precursors[ln.line_id]) if ln.line_id in precursors else ln for ln in lines]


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
