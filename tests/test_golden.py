"""Golden tests: hand-computed examples stored in tests/vectors/golden_calc.json."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from cbamkit import ImportLine, calculate
from cbamkit.calc import q2, q3

VECTORS = json.loads((Path(__file__).parent / "vectors" / "golden_calc.json").read_text(encoding="utf-8"))


def make_line(d: dict[str, Any]) -> ImportLine:
    kw: dict[str, Any] = {}
    for k, v in d.items():
        if k == "import_date":
            kw[k] = date.fromisoformat(v)
        elif k in ("cn_code", "origin", "line_id", "production_route"):
            kw[k] = v
        else:
            kw[k] = Decimal(v)
    return ImportLine(**kw)


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda c: c["name"])
def test_golden_case(case: dict[str, Any]) -> None:
    price = Decimal(case["price"]) if "price" in case else None
    rep = calculate([make_line(case["line"])], case["year"], price=price)
    (r,) = rep.lines
    assert r.status == "ok", r.steps
    exp = case["expect"]
    assert str(q3(r.see)) == exp["see"]
    assert str(q3(r.embedded_emissions)) == exp["embedded_emissions"]
    assert str(q3(r.free_allocation_adjustment)) == exp["free_allocation_adjustment"]
    assert str(q3(r.carbon_price_reduction)) == exp["carbon_price_reduction"]
    assert str(q3(r.certificates)) == exp["certificates"]
    assert str(q2(r.cost_eur)) == exp["cost_eur"]
    assert rep.data_version in rep.disclaimer


@pytest.mark.parametrize(
    "case", VECTORS["status_cases"], ids=lambda c: c["line"]["cn_code"] + "-" + c["line"]["origin"]
)
def test_status(case: dict[str, Any]) -> None:
    rep = calculate([make_line(case["line"])], 2026)
    assert rep.lines[0].status == case["status"], rep.lines[0].steps


@pytest.mark.parametrize("case", VECTORS["de_minimis_cases"], ids=lambda c: "+".join(c["masses"]))
def test_de_minimis(case: dict[str, Any]) -> None:
    lines = [
        ImportLine(cn_code=cn, origin="CN", net_mass_t=Decimal(m))
        for cn, m in zip(case["cn"], case["masses"], strict=True)
    ]
    assert calculate(lines, 2026).de_minimis_exempt is case["exempt"]


def test_hydrogen_never_de_minimis() -> None:
    rep = calculate([ImportLine(cn_code="28041000", origin="CW", net_mass_t=Decimal("1"))], 2026)
    assert rep.de_minimis_exempt is False
    # hydrogen default 10.820 * 1.10, benchmark 5.089 * 0.975
    assert q3(rep.lines[0].certificates) == Decimal("6.940")
