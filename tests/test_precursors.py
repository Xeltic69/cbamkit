"""Complex goods: precursors with actual or default values (Annex IV point 3; 2025/2547; 2025/2620)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from cbamkit import CalcError, ImportLine, Precursor, attach_precursors, calculate, read_lines, read_precursors
from cbamkit.calc import q3
from cbamkit.cli import main

ROOT = Path(__file__).parent
GOLDEN = json.loads((ROOT / "vectors" / "golden_complex.json").read_text(encoding="utf-8"))
EXAMPLES = ROOT.parent / "examples"

TEXT_KEYS = ("cn_code", "origin", "line_id", "production_route")


def _kw(d: dict[str, Any]) -> dict[str, Any]:
    return {k: (v if k in TEXT_KEYS else Decimal(v)) for k, v in d.items()}


def _line(case: dict[str, Any]) -> ImportLine:
    pre = tuple(Precursor(**_kw(p)) for p in case["precursors"])
    return ImportLine(**_kw(case["line"]), precursors=pre)


@pytest.mark.parametrize("case", GOLDEN["cases"], ids=lambda c: c["line"]["line_id"])
def test_golden_complex(case: dict[str, Any]) -> None:
    r = calculate([_line(case)], GOLDEN["year"]).lines[0]
    assert r.status == "ok", r.steps
    for key, want in case["expect"].items():
        assert str(q3(getattr(r, key))) == want, (key, r.steps)


def _hrc_sheet(*pre: Precursor, **kw: Any) -> ImportLine:
    return ImportLine(
        cn_code="72104900",
        origin="IN",
        net_mass_t=Decimal(100),
        actual_direct_see=Decimal("0.1"),
        precursors=pre,
        **kw,
    )


def test_no_precursors_unchanged() -> None:
    # without precursors the actual values are the full SEE and Column B approximates SEFA, as before
    r = calculate([_hrc_sheet()], 2026).lines[0]
    assert r.see == Decimal("0.1") and r.precursor_see == 0
    assert any("ASSUMPTION: no actual SEFA" in s for s in r.steps)


def test_union_and_exempt_precursors_count_zero() -> None:
    for origin in ("DE", "EU", "NO", "CH"):
        r = calculate([_hrc_sheet(Precursor("72083900", Decimal(1), origin))], 2026).lines[0]
        assert r.precursor_see == 0, origin
        # SEFA = own process only: 0.975 x 0.112
        assert q3(r.sefa) == Decimal("0.109")


def test_unknown_origin_uses_annex_iv_highest_default() -> None:
    r = calculate([_hrc_sheet(Precursor("72083900", Decimal(1), "unknown"))], 2026).lines[0]
    hrc_iv = Decimal("1.10") * _annex_iv("72083900")
    assert r.precursor_see == hrc_iv
    assert any("2025/2621 Art. 1(5)" in s for s in r.steps)


def _annex_iv(cn: str) -> Decimal:
    from cbamkit import dataset

    return dataset.find_precursor_default(cn).highest_default


def test_unknown_origin_not_lower_than_country_default() -> None:
    # Annex IV holds the highest country default for unknown countries of production (2025/2621 Art. 1(5))
    china = calculate([_hrc_sheet(Precursor("72083900", Decimal(1), "CN"))], 2026).lines[0]
    unknown = calculate([_hrc_sheet(Precursor("72083900", Decimal(1), ""))], 2026).lines[0]
    assert unknown.precursor_see >= china.precursor_see


def test_annex_ii_precursor_indirect_dropped_non_annex_ii_kept() -> None:
    steel = Precursor("72083900", Decimal(1), "CN", actual_direct_see=Decimal(2), actual_indirect_see=Decimal(1))
    r = calculate([_hrc_sheet(steel)], 2026).lines[0]
    assert r.precursor_see == 2
    # ammonia (not in Annex II) keeps its indirect emissions even in a fertiliser good
    amm = Precursor("28141000", Decimal(1), "DZ", actual_direct_see=Decimal(2), actual_indirect_see=Decimal(1))
    line = ImportLine("31023090", "MA", Decimal(10), actual_direct_see=Decimal(1), precursors=(amm,))
    assert calculate([line], 2026).lines[0].precursor_see == 3


def test_markup_year_follows_reporting_year() -> None:
    p = Precursor("72083900", Decimal(1), "CN")
    r26 = calculate([_hrc_sheet(p)], 2026).lines[0]
    r28 = calculate([_hrc_sheet(p)], 2028, price=Decimal(80)).lines[0]
    assert r26.precursor_see == Decimal("3.187") * Decimal("1.10")
    assert r28.precursor_see == Decimal("3.187") * Decimal("1.30")


def test_actual_sefa_on_line_wins() -> None:
    p = Precursor("72083900", Decimal(1), "CN")
    r = calculate([_hrc_sheet(p, actual_sefa=Decimal("1.2"))], 2026).lines[0]
    assert r.sefa == Decimal("1.2")
    assert any("must already include the precursors" in s for s in r.steps)


@pytest.mark.parametrize(
    ("pre", "msg"),
    [
        (Precursor("39012010", Decimal(1), "CN"), "not an Annex I good"),
        (Precursor("27160000", Decimal(1), "CN"), "electricity"),
        (Precursor("72083900", Decimal(-1), "CN"), "negative"),
        (Precursor("72083900", Decimal(1), "Atlantis"), "unknown country"),
    ],
)
def test_bad_precursor_makes_line_error(pre: Precursor, msg: str) -> None:
    r = calculate([_hrc_sheet(pre)], 2026).lines[0]
    assert r.status == "error"
    assert msg in r.steps[-1]


def test_precursors_require_actual_values() -> None:
    line = ImportLine("72104900", "IN", Decimal(10), precursors=(Precursor("72083900", Decimal(1), "CN"),))
    r = calculate([line], 2026).lines[0]
    assert r.status == "error" and "default values already include precursors" in r.steps[-1]


def test_read_and_attach_precursors() -> None:
    lines = read_lines((EXAMPLES / "complex_goods_2026.csv").read_text(encoding="utf-8"))
    pre = read_precursors((EXAMPLES / "complex_goods_2026_precursors.csv").read_text(encoding="utf-8"))
    assert sorted(pre) == ["ALU-TR-02", "AN-MA-03", "HDG-IN-01"]
    assert len(pre["AN-MA-03"]) == 2 and pre["ALU-TR-02"][0].origin == "unknown"
    joined = attach_precursors(lines, pre)
    assert [len(x.precursors) for x in joined] == [1, 1, 2]


def test_attach_rejects_unknown_or_duplicate_line_id() -> None:
    lines = read_lines("line_id,cn_code,origin,net_mass_t\nA,72104900,IN,1\nA,72104900,IN,2\nB,72104900,IN,3\n")
    with pytest.raises(CalcError, match="not found"):
        attach_precursors(lines, {"X": (Precursor("72083900", Decimal(1)),)})
    with pytest.raises(CalcError, match="not unique"):
        attach_precursors(lines, {"A": (Precursor("72083900", Decimal(1)),)})


@pytest.mark.parametrize(
    ("text", "msg"),
    [
        ("", "precursor CSV is empty"),
        ("line_id,cn_code\nA,72083900\n", "missing required column"),
        ("line_id,cn_code,specific_mass\nA,72083900,\n", "specific_mass is empty"),
        ("line_id,cn_code,specific_mass\nA,72083900,abc\n", "not a finite number"),
        ("line_id,cn_code,specific_mass\nA,72083900,-1\n", "must not be negative"),
    ],
)
def test_read_precursors_malformed(text: str, msg: str) -> None:
    with pytest.raises(CalcError, match=msg):
        read_precursors(text)


def test_cli_precursors(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(
        [
            "calc",
            str(EXAMPLES / "complex_goods_2026.csv"),
            "--year",
            "2026",
            "--precursors",
            str(EXAMPLES / "complex_goods_2026_precursors.csv"),
            "--format",
            "json",
        ]
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_certificates_whole"] == 1126
    assert data["lines"][0]["precursor_see"].startswith("3.61")


def test_cli_precursors_bad_line_id(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    pre = tmp_path / "p.csv"
    pre.write_text("line_id,cn_code,specific_mass\nNOPE,72083900,1\n", encoding="utf-8")
    rc = main(["calc", str(EXAMPLES / "complex_goods_2026.csv"), "--year", "2026", "--precursors", str(pre)])
    assert rc == 2
    assert "'NOPE' is not found" in capsys.readouterr().err


def test_cli_help_lists_precursor_columns(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["calc", "--help"])
    assert "specific_mass" in capsys.readouterr().out


def test_fully_actual_precursor_needs_no_default_value() -> None:
    # clinker 2523 10 00 is split into TARIC codes in the default table; with actual SEE and SEFA no lookup is needed
    clinker = Precursor("25231000", Decimal("0.8"), "TR", actual_direct_see=Decimal("0.85"), actual_sefa=Decimal("0.7"))
    line = ImportLine("25232900", "TR", Decimal(10), actual_direct_see=Decimal("0.05"), precursors=(clinker,))
    r = calculate([line], 2026).lines[0]
    assert r.status == "ok", r.steps
    assert r.see == Decimal("0.730") and r.precursor_see == Decimal("0.680")
