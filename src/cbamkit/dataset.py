"""Access to the versioned legal data shipped in ``cbamkit/data``.

Every lookup returns the record together with its legal citation so callers
can show where a number comes from.
"""

from __future__ import annotations

import csv
import io
import json
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from importlib import resources
from typing import Any

OTHER = "OTHER"


class DataError(LookupError):
    """Raised when the legal data does not contain a requested value."""


@dataclass(frozen=True)
class ScopeEntry:
    cn: str
    ex: bool
    description: str
    sector: str
    ghg: str
    exclusions: tuple[str, ...]
    direct_emissions_only: bool
    source: str


@dataclass(frozen=True)
class DefaultValue:
    country_iso: str
    country_name: str
    sector: str
    cn_code: str
    description: str
    direct: Decimal | None
    indirect: Decimal | None
    total: Decimal | None
    production_route: str
    source: str


@dataclass(frozen=True)
class Benchmark:
    sector: str
    cn_code: str
    description: str
    column: str
    production_route: str
    production_years: str
    value: Decimal
    source: str


def _read(name: str) -> str:
    return resources.files("cbamkit.data").joinpath(name).read_text(encoding="utf-8")


def _dec(s: str) -> Decimal | None:
    return Decimal(s) if s else None


@cache
def parameters() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(_read("parameters.json"))
    return data


def data_version() -> str:
    return str(parameters()["data_version"])


@cache
def scope_entries() -> tuple[ScopeEntry, ...]:
    raw = json.loads(_read("cn_scope.json"))
    return tuple(
        ScopeEntry(
            cn=e["cn"],
            ex=e["ex"],
            description=e["description"],
            sector=e["sector"],
            ghg=e["ghg"],
            exclusions=tuple(e["exclusions"]),
            direct_emissions_only=e["direct_emissions_only"],
            source=e["source"],
        )
        for e in raw
    )


@cache
def default_values() -> dict[str, tuple[DefaultValue, ...]]:
    """Default values grouped by country ISO code (``OTHER`` = other countries)."""
    out: dict[str, list[DefaultValue]] = {}
    for r in csv.DictReader(io.StringIO(_read("default_values.csv"))):
        out.setdefault(r["country_iso"], []).append(
            DefaultValue(
                country_iso=r["country_iso"],
                country_name=r["country_name"],
                sector=r["sector"],
                cn_code=r["cn_code"],
                description=r["description"],
                direct=_dec(r["direct_tco2e_per_t"]),
                indirect=_dec(r["indirect_tco2e_per_t"]),
                total=_dec(r["total_tco2e_per_t"]),
                production_route=r["production_route"],
                source=r["source"],
            )
        )
    return {k: tuple(v) for k, v in out.items()}


@cache
def benchmarks() -> dict[str, tuple[Benchmark, ...]]:
    out: dict[str, list[Benchmark]] = {}
    for r in csv.DictReader(io.StringIO(_read("benchmarks.csv"))):
        out.setdefault(r["cn_code"], []).append(
            Benchmark(
                sector=r["sector"],
                cn_code=r["cn_code"],
                description=r["description"],
                column=r["column"],
                production_route=r["production_route"],
                production_years=r["production_years"],
                value=Decimal(r["bm_tco2e_per_t"]),
                source=r["source"],
            )
        )
    return {k: tuple(v) for k, v in out.items()}


def normalize_cn(code: str) -> str:
    text = str(code)
    if any(ch.isdigit() and ch not in "0123456789" for ch in text):
        # str.isdigit() is also true for superscripts and Arabic-Indic digits; those used to be kept
        # and gave a code that silently matched nothing in Annex I.
        raise DataError(f"CN code {code!r} contains non-ASCII digits; use 0-9")
    digits = "".join(ch for ch in text if ch in "0123456789")
    if len(digits) not in (8, 10):
        raise DataError(f"CN code {code!r} must have 8 digits (or a 10-digit TARIC code)")
    return digits


def fold_name(s: str) -> str:
    """Fold a country name for lookup: ASCII, lower case, single spaces."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return " ".join(s.lower().split())


_fold = fold_name


@cache
def _country_index() -> dict[str, str]:
    idx: dict[str, str] = {}
    for iso, rows in default_values().items():
        idx[_fold(iso)] = iso
        idx[_fold(rows[0].country_name)] = iso
    p = parameters()["exempt_origins"]
    for group in ("countries", "territories"):
        for code, name in p[group].items():
            idx[_fold(code)] = code
            idx[_fold(name)] = code
    return idx


def resolve_origin(origin: str) -> str:
    """Map an ISO 3166 alpha-2 code or a country name as printed in the act to a key.

    Unknown but well-formed two-letter codes are returned upper-cased; they fall back
    to the 'Other countries and territories' table when default values are needed.
    """
    key = _fold(origin)
    idx = _country_index()
    if key in idx:
        return idx[key]
    if len(key) == 2 and key.isalpha():
        return key.upper()
    raise DataError(f"unknown country of origin {origin!r}; use an ISO 3166 alpha-2 code")


def exempt_origin(origin_key: str) -> str | None:
    p = parameters()["exempt_origins"]
    for group in ("countries", "territories"):
        if origin_key in p[group]:
            name: str = p[group][origin_key]
            return name
    return None


def find_scope(cn: str) -> ScopeEntry | None:
    """Longest-prefix match of a CN code against Annex I of Reg. 2023/956."""
    best: ScopeEntry | None = None
    for e in scope_entries():
        covered = cn.startswith(e.cn) and not any(cn.startswith(x) for x in e.exclusions)
        if covered and (best is None or len(e.cn) > len(best.cn)):
            best = e
    return best


def _match(rows: tuple[DefaultValue, ...], cn: str) -> DefaultValue | None:
    """Longest prefix match. Raises if only longer (TARIC) codes exist for the input."""
    cands = [r for r in rows if cn.startswith(r.cn_code)]
    if cands:
        return max(cands, key=lambda r: len(r.cn_code))
    longer = [r for r in rows if r.cn_code.startswith(cn)]
    if longer:
        codes = ", ".join(sorted({r.cn_code for r in longer}))
        raise DataError(
            f"CN {cn} is split into TARIC codes in the default-value table ({codes}); give the 10-digit code"
        )
    return None


def find_default(origin_key: str, cn: str) -> tuple[DefaultValue, list[str]]:
    """Default value for a good, applying the fallback rule of Annex I.

    Returns the record and audit notes. Fallback: if the country is not listed, or it
    is listed without a value ('-'), the 'Other countries and territories' table applies.
    """
    notes: list[str] = []
    table = default_values()
    rec = _match(table[origin_key], cn) if origin_key in table else None
    if rec is not None and rec.total is not None:
        return rec, notes
    if origin_key not in table:
        notes.append(f"{origin_key} has no own table in Annex I; 'Other countries and territories' applies")
    else:
        notes.append(f"{origin_key} table has no value for CN {cn}; 'Other countries and territories' applies")
    other = _match(table[OTHER], cn)
    if other is None or other.total is None:
        raise DataError(f"no default value for CN {cn} in Annex I (not even in 'Other countries and territories')")
    return other, notes


def _years_match(label: str, year: int) -> bool:
    lo, hi = (int(x) for x in label.split("-"))
    return lo <= year <= hi


def find_benchmark(cn: str, column: str, routes: str, year: int) -> tuple[Benchmark, list[str]]:
    """Select the CBAM benchmark per point 5.1 of the Annex to Impl. Reg. 2025/2620."""
    notes: list[str] = []
    rows = benchmarks().get(cn[:8], ())
    rows = tuple(b for b in rows if b.column == column and _years_match(b.production_years, year))
    if not rows:
        raise DataError(f"no CBAM benchmark (column {column}) for CN {cn[:8]} and production year {year}")
    if len(rows) == 1:
        return rows[0], notes
    no_route = [b for b in rows if not b.production_route]
    if no_route:
        return max(no_route, key=lambda b: b.value), notes
    routed = [b for b in rows if b.production_route in routes] if routes else []
    if len(routed) > 1:
        notes.append(f"several benchmarks for routes {routes}; highest used (point 5.1, alloy grades rule)")
    if routed:
        return max(routed, key=lambda b: b.value), notes
    chosen = max(rows, key=lambda b: b.value)
    notes.append(
        f"ASSUMPTION: no benchmark for route '{routes or 'none given'}' on CN {cn[:8]}; "
        f"highest value used (route {chosen.production_route})"
    )
    return chosen, notes


@dataclass(frozen=True)
class PrecursorDefault:
    """Annex IV of Impl. Reg. 2025/2621: precursor whose country of production cannot be identified."""

    sector: str
    cn_code: str
    description: str
    highest_default: Decimal
    production_route: str
    source: str


@cache
def precursor_defaults_unknown_origin() -> tuple[PrecursorDefault, ...]:
    out = []
    for r in csv.DictReader(io.StringIO(_read("precursor_defaults_unknown_origin.csv"))):
        value = _dec(r["highest_default_tco2e_per_t"])
        if value is None:
            continue
        out.append(
            PrecursorDefault(
                sector=r["sector"],
                cn_code=r["cn_code"],
                description=r["description"],
                highest_default=value,
                production_route=r["production_route"],
                source=r["source"],
            )
        )
    return tuple(out)


def find_precursor_default(cn: str) -> PrecursorDefault:
    """Annex IV default for a precursor of unknown country of production (longest CN prefix match)."""
    rows = precursor_defaults_unknown_origin()
    cands = [r for r in rows if cn.startswith(r.cn_code)]
    if cands:
        return max(cands, key=lambda r: len(r.cn_code))
    longer = sorted({r.cn_code for r in rows if r.cn_code.startswith(cn)})
    if longer:
        raise DataError(f"CN {cn} is split into TARIC codes in Annex IV ({', '.join(longer)}); give the 10-digit code")
    raise DataError(f"no Annex IV default value (unknown country of production) for CN {cn}")
