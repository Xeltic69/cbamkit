"""Data package tests: manual spot checks against the official text and integrity checks."""

from __future__ import annotations

import csv
import io
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from cbamkit import dataset as ds

VEC = Path(__file__).parent / "vectors"


def read_vec(name: str) -> list[dict[str, str]]:
    text = "\n".join(line for line in (VEC / name).read_text(encoding="utf-8").splitlines() if not line.startswith("#"))
    return list(csv.DictReader(io.StringIO(text)))


def dec(s: str) -> Decimal | None:
    return Decimal(s) if s else None


@pytest.mark.parametrize(
    "row", read_vec("spot_checks_default_values.csv"), ids=lambda r: r["country_iso"] + r["cn_code"]
)
def test_default_value_spot_check(row: dict[str, str]) -> None:
    rec = next(r for r in ds.default_values()[row["country_iso"]] if r.cn_code == row["cn_code"])
    assert rec.direct == dec(row["direct"])
    assert rec.indirect == dec(row["indirect"])
    assert rec.total == dec(row["total"])
    assert rec.production_route == row["production_route"]


@pytest.mark.parametrize(
    "row", read_vec("spot_checks_benchmarks.csv"), ids=lambda r: r["cn_code"] + r["column"] + r["production_route"]
)
def test_benchmark_spot_check(row: dict[str, str]) -> None:
    bm, _ = ds.find_benchmark(row["cn_code"], row["column"], row["production_route"], int(row["production_year"]))
    assert bm.value == Decimal(row["value"])


def test_markup_reproduces_original_2025_2621_columns() -> None:
    """2025/2621 originally printed values incl. mark-ups; 2026/1740 deleted them (recital 10, rounding).

    Recomputing total x (1 + mark-up) rounded half-up to 3 decimals must reproduce the
    original printed columns for the vast majority, and stay within 0.001 otherwise.
    """
    sectors = {(r.country_iso, r.cn_code): r.sector for v in ds.default_values().values() for r in v}
    rows = read_vec("markup_crosscheck_2025_2621.csv")
    exact = off_by_one = other = 0
    for r in rows:
        sector = sectors[(r["country_iso"], r["cn_code"])]
        total = Decimal(r["total"])
        for year, col in ((2026, "with_markup_2026"), (2027, "with_markup_2027"), (2028, "with_markup_2028")):
            from cbamkit.calc import markup

            got = (total * (1 + markup(sector, year))).quantize(Decimal("0.001"), ROUND_HALF_UP)
            diff = abs(got - Decimal(r[col]))
            if diff == 0:
                exact += 1
            elif diff <= Decimal("0.001"):
                off_by_one += 1
            else:
                other += 1
    n = exact + off_by_one + other
    assert n > 5000
    assert exact / n > 0.97
    assert other / n < 0.005


def test_scope() -> None:
    steel = ds.find_scope("72083900")
    assert steel is not None and steel.sector == "iron_steel" and steel.direct_emissions_only
    assert ds.find_scope("72023000") is None  # ferro-silico-manganese excluded
    assert ds.find_scope("72044100") is None  # scrap excluded
    fert = ds.find_scope("31056000")
    assert fert is None  # excluded from 3105
    cement = ds.find_scope("25232900")
    assert cement is not None and not cement.direct_emissions_only
    elec = ds.find_scope("27160000")
    assert elec is not None and elec.direct_emissions_only


def test_every_default_value_has_benchmark() -> None:
    """Each 'Other countries' default row resolves to a Column B benchmark for 2026."""
    missing = []
    for r in ds.default_values()[ds.OTHER]:
        codes = [c for c in ds.benchmarks() if c.startswith(r.cn_code[:8]) or r.cn_code.startswith(c)]
        if not codes:
            missing.append(r.cn_code)
    assert missing == []


def test_records_are_cited() -> None:
    for rows in ds.default_values().values():
        for r in rows:
            assert "2026/1740" in r.source
    for rows in ds.benchmarks().values():
        for b in rows:
            assert "2025/2620" in b.source
    for e in ds.scope_entries():
        assert "2023/956" in e.source


def test_origin_resolution() -> None:
    assert ds.resolve_origin("cn") == "CN"
    assert ds.resolve_origin("Türkiye") == "TR"
    assert ds.resolve_origin("Turkiye") == "TR"
    assert ds.resolve_origin("Korea, Republic of (South Korea)") == "KR"
    assert ds.resolve_origin("ZZ") == "ZZ"
    with pytest.raises(ds.DataError):
        ds.resolve_origin("Atlantis")


def test_unlisted_country_uses_other() -> None:
    rec, notes = ds.find_default("ZZ", "72083900")
    assert rec.country_iso == ds.OTHER and rec.total == Decimal("4.049")
    assert notes


def test_taric_split_requires_10_digits() -> None:
    with pytest.raises(ds.DataError):
        ds.find_default("CN", "25231000")
    rec, _ = ds.find_default("CN", "2523100090")
    assert rec.total == Decimal("1.390")
