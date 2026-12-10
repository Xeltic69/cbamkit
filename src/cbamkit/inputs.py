"""Input for :func:`cbamkit.calculate`: CSV or JSON files of import lines, precursor CSV, and plain records."""

from __future__ import annotations

import csv
import io
import json
import math
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import replace
from datetime import date, datetime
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


def _cell(row: Mapping[str, str | None], key: str) -> str:
    v = row.get(key)
    return v.strip() if isinstance(v, str) else ""


def _extra(row: dict[str, str | None]) -> list[str]:
    """Non-empty cells beyond the header (DictReader puts them under the key None)."""
    surplus = row.get(None)  # type: ignore[call-overload]
    return [c for c in surplus if isinstance(c, str) and c.strip()] if isinstance(surplus, list) else []


def _dec(row: Mapping[str, str | None], key: str, loc: str, noun: str = "column") -> Decimal | None:
    v = _cell(row, key)
    if not v:
        return None
    try:
        return parse_decimal(v)
    except ValueError:
        raise CalcError(f"{loc}: {noun} {key} is not a finite number: {v!r}") from None


def _date(row: Mapping[str, str | None], loc: str) -> date | None:
    v = _cell(row, "import_date")
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise CalcError(f"{loc}: invalid import_date {v!r} (expected YYYY-MM-DD)") from None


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
    return [_line(row, f"input CSV row {n}", str(n - 1)) for n, row in _rows(text, REQUIRED, "input CSV")]


def read_precursors(text: str) -> dict[str, tuple[Precursor, ...]]:
    """Parse a precursor CSV (see ``PRECURSOR_COLUMNS``) into precursors grouped by ``line_id``."""
    out: dict[str, list[Precursor]] = {}
    for n, row in _rows(text, ("line_id", "cn_code", "specific_mass"), "precursor CSV"):
        out.setdefault(_cell(row, "line_id"), []).append(_precursor(row, f"precursor CSV row {n}"))
    return {k: tuple(v) for k, v in out.items()}


def attach_precursors(lines: list[ImportLine], precursors: dict[str, tuple[Precursor, ...]]) -> list[ImportLine]:
    """Return ``lines`` with the precursors of each ``line_id`` attached.

    Raises CalcError for a precursor whose line_id is missing from, or not unique in, the import lines, or whose
    line already carries precursors (for example nested in a JSON input file).
    """
    ids = Counter(ln.line_id for ln in lines)
    for key in precursors:
        if ids[key] != 1:
            problem = "not found" if not ids[key] else "not unique"
            raise CalcError(f"precursor CSV: line_id {key!r} is {problem} in the import CSV")
    for ln in lines:
        if ln.precursors and ln.line_id in precursors:
            raise CalcError(
                f"precursor CSV: line_id {ln.line_id!r} already has precursors in the import file; give them in "
                "one place only"
            )
    return [replace(ln, precursors=precursors[ln.line_id]) if ln.line_id in precursors else ln for ln in lines]


def _line(row: Mapping[str, str | None], loc: str, default_id: str, noun: str = "column") -> ImportLine:
    mass = _dec(row, "net_mass_t", loc, noun)
    assert mass is not None  # required, checked by the caller
    return ImportLine(
        line_id=_cell(row, "line_id") or default_id,
        cn_code=_cell(row, "cn_code"),
        origin=_cell(row, "origin"),
        net_mass_t=mass,
        import_date=_date(row, loc),
        actual_direct_see=_dec(row, "actual_direct_see", loc, noun),
        actual_indirect_see=_dec(row, "actual_indirect_see", loc, noun),
        actual_sefa=_dec(row, "actual_sefa", loc, noun),
        carbon_price_eff_eur_per_t=_dec(row, "carbon_price_eff_eur_per_t", loc, noun),
        default_carbon_price_eur_per_tco2e=_dec(row, "default_carbon_price_eur_per_tco2e", loc, noun),
        production_route=_cell(row, "production_route").upper() or None,
    )


def _precursor(row: Mapping[str, str | None], loc: str, noun: str = "column") -> Precursor:
    mass = _dec(row, "specific_mass", loc, noun)
    assert mass is not None  # required, checked by the caller
    if mass < 0:
        raise CalcError(f"{loc}: specific_mass must not be negative")
    vals = {k: _dec(row, k, loc, noun) for k in ("actual_direct_see", "actual_indirect_see", "actual_sefa")}
    for k, v in vals.items():
        if v is not None and v < 0:
            raise CalcError(f"{loc}: {k} must not be negative")
    return Precursor(
        cn_code=_cell(row, "cn_code"),
        specific_mass=mass,
        origin=_cell(row, "origin"),
        actual_direct_see=vals["actual_direct_see"],
        actual_indirect_see=vals["actual_indirect_see"],
        actual_sefa=vals["actual_sefa"],
        production_route=_cell(row, "production_route").upper() or None,
    )


# --- records and JSON -------------------------------------------------------------------------------------

REQUIRED = ("cn_code", "origin", "net_mass_t")
LINE_FIELDS = (*COLUMNS, "precursors")
PRECURSOR_FIELDS = tuple(k for k in PRECURSOR_COLUMNS if k != "line_id")
PRECURSOR_REQUIRED = ("cn_code", "specific_mass")


def _scalar(v: object, loc: str, key: str) -> str:
    """One record value as the text a CSV cell would hold; None (and a float NaN, the pandas gap) is empty."""
    if v is None:
        return ""
    if isinstance(v, bool):
        raise CalcError(f"{loc}: {key} must be a number or a string, got a boolean")
    if isinstance(v, str):
        return v
    if isinstance(v, (int, Decimal)):
        if isinstance(v, int) and abs(v) >= MAX_ABS:  # str() of a huge int can fail; the bound applies anyway
            raise CalcError(f"{loc}: field {key} is not a finite number below 1e12")
        return str(v)
    if isinstance(v, float):
        return "" if math.isnan(v) else repr(v)  # repr is the shortest exact round trip ("0.1", not 0.1000...)
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    raise CalcError(f"{loc}: {key} has an unsupported type {type(v).__name__}")


def _record(rec: object, loc: str, allowed: tuple[str, ...], required: tuple[str, ...]) -> dict[str, str | None]:
    if not isinstance(rec, Mapping):
        raise CalcError(f"{loc}: expected an object with fields, got {type(rec).__name__}")
    unknown = [k for k in rec if k not in allowed]
    if unknown:
        # a misspelt optional field (e.g. "actual_direct_SEE") would otherwise fall back to default values
        raise CalcError(
            f"{loc}: unknown field(s) {', '.join(repr(k) for k in unknown[:3])}; allowed: {', '.join(allowed)}"
        )
    row: dict[str, str | None] = {k: _scalar(v, loc, k) for k, v in rec.items() if k != "precursors"}
    for key in required:
        if not _cell(row, key):
            raise CalcError(f"{loc}: {key} is missing or empty")
    return row


def lines_from_records(records: Iterable[Mapping[str, object]], what: str = "record") -> list[ImportLine]:
    """Build import lines from mappings with the CSV column names (``COLUMNS``) as keys.

    Values may be strings (decimal comma accepted), ints, Decimals, floats (converted via ``repr``; NaN means
    empty, as in ``pandas.DataFrame.to_dict("records")``), ``None``, and ``datetime.date`` for ``import_date``.
    An optional ``precursors`` key holds a list of mappings with the ``PRECURSOR_COLUMNS`` names (without
    ``line_id``) or ``Precursor`` objects. Unknown keys are an error, so a misspelt field cannot be ignored.
    ``line_id`` defaults to the 1-based position. Raises CalcError naming the record for any malformed value.
    """
    if isinstance(records, (str, bytes, Mapping)):
        raise CalcError(f"expected a list of {what}s, got {type(records).__name__}")
    out = []
    for i, rec in enumerate(records, 1):
        loc = f"{what} {i}"
        row = _record(rec, loc, LINE_FIELDS, REQUIRED)
        line = _line(row, loc, str(i), "field")
        pre = rec.get("precursors")  # type: ignore[union-attr]
        if pre is not None:
            if isinstance(pre, (str, bytes, Mapping)) or not isinstance(pre, (list, tuple)):
                raise CalcError(f"{loc}: precursors must be a list, got {type(pre).__name__}")
            items = []
            for j, p in enumerate(pre, 1):
                ploc = f"{loc} precursor {j}"
                if isinstance(p, Precursor):
                    items.append(p)
                else:
                    items.append(_precursor(_record(p, ploc, PRECURSOR_FIELDS, PRECURSOR_REQUIRED), ploc, "field"))
            line = replace(line, precursors=tuple(items))
        out.append(line)
    return out


def _no_constant(name: str) -> object:
    raise CalcError(f"input JSON: {name} is not a number (numbers must be finite)")


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    dupes = sorted(k for k, c in Counter(k for k, _ in pairs).items() if c > 1)
    if dupes:
        # json.loads would silently keep the last value of a repeated key
        raise CalcError(f"input JSON: duplicate key(s) in an object: {', '.join(repr(k) for k in dupes[:3])}")
    return dict(pairs)


def read_json(text: str) -> list[ImportLine]:
    """Parse import lines from JSON text: a list of line objects, or ``{"lines": [...]}``.

    Field names are the CSV column names; a line may nest its ``precursors`` (see :func:`lines_from_records`).
    Numbers are read as exact decimals (JSON numbers or strings). The shape is published as JSON Schema
    (``cbamkit schema input``). Raises CalcError for invalid JSON, NaN/Infinity, repeated keys or bad fields.
    """
    try:
        data = json.loads(
            text.lstrip("\ufeff"), parse_float=Decimal, parse_constant=_no_constant, object_pairs_hook=_unique_keys
        )
    except CalcError:
        raise
    except json.JSONDecodeError as exc:
        raise CalcError(f"input JSON: invalid JSON at line {exc.lineno} column {exc.colno}: {exc.msg}") from None
    except (ValueError, RecursionError) as exc:  # e.g. an integer with more than 4300 digits, deep nesting
        raise CalcError(f"input JSON: cannot be read: {type(exc).__name__}: {exc}") from None
    if isinstance(data, dict):
        extra = sorted(set(data) - {"lines", "$schema"})
        if extra or "lines" not in data:
            raise CalcError(
                'input JSON: the top-level object must have a "lines" list (and optionally "$schema")'
                + (f"; unknown key(s): {', '.join(repr(k) for k in extra[:3])}" if extra else "")
            )
        data = data["lines"]
    if not isinstance(data, list):
        raise CalcError(f'input JSON: expected a list of lines or {{"lines": [...]}}, got {type(data).__name__}')
    return lines_from_records(data, "input JSON line")


def looks_like_json(text: str) -> bool:
    """True if ``text`` starts (after a BOM and whitespace) with ``[`` or ``{``, which no valid CSV header does."""
    return text.lstrip("\ufeff \t\r\n")[:1] in ("[", "{")
