"""Quarterly holding obligation (Reg. (EU) 2023/956 Art. 22(2))."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from cbamkit import CalcError, ImportLine, quarterly_holding, read_lines
from cbamkit.calc import q3
from cbamkit.cli import main

ROOT = Path(__file__).parent
GOLDEN = json.loads((ROOT / "vectors" / "golden_holding.json").read_text(encoding="utf-8"))
EXAMPLE = ROOT.parent / "examples" / "importer_2027.csv"


def _golden_lines() -> list[ImportLine]:
    return [
        ImportLine(
            cn_code=d["cn_code"],
            origin=d["origin"],
            net_mass_t=Decimal(d["net_mass_t"]),
            import_date=date.fromisoformat(d["import_date"]),
        )
        for d in GOLDEN["lines"]
    ]


def test_golden_q1() -> None:
    rep = quarterly_holding(_golden_lines(), GOLDEN["year"])
    q1 = rep.quarters[0]
    exp = GOLDEN["expect_q1"]
    assert str(q3(q1.embedded_emissions)) == exp["embedded_emissions"]
    assert str(q3(q1.free_allocation_adjustment)) == exp["free_allocation_adjustment"]
    assert str(q3(q1.required_certificates)) == exp["required_certificates"]
    assert q1.required_certificates_whole == exp["required_whole"]
    assert rep.skipped == []


def test_no_markup_applied() -> None:
    # default total 3.187 x 420 t, not x 1.20 (2027 mark-up for iron and steel)
    rep = quarterly_holding(_golden_lines()[:1], 2027)
    assert q3(rep.quarters[0].embedded_emissions) == Decimal("1338.540")


def test_cumulative_and_quarter_boundaries() -> None:
    lines = [
        ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(10), import_date=date(2027, 3, 31)),
        ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(10), import_date=date(2027, 4, 1)),
        ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(10), import_date=date(2027, 12, 31)),
    ]
    rep = quarterly_holding(lines, 2027)
    assert [q.lines for q in rep.quarters] == [1, 2, 2, 3]
    req = [q.required_certificates for q in rep.quarters]
    assert req == sorted(req)
    assert rep.quarters[1].required_certificates == 2 * rep.quarters[0].required_certificates


def test_skipped_lines_are_reported() -> None:
    lines = [
        ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(10), import_date=date(2027, 2, 1)),
        ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(10)),  # no date
        ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(10), import_date=date(2026, 12, 1)),
        ImportLine(cn_code="01012100", origin="CN", net_mass_t=Decimal(10), import_date=date(2027, 2, 1)),
        ImportLine(cn_code="72083900", origin="NO", net_mass_t=Decimal(10), import_date=date(2027, 2, 1)),
        ImportLine(cn_code="27160000", origin="CN", net_mass_t=Decimal(10), import_date=date(2027, 2, 1)),
    ]
    rep = quarterly_holding(lines, 2027)
    assert rep.quarters[0].lines == 1
    assert len(rep.skipped) == 5
    assert any("no import_date" in s for s in rep.skipped)
    assert any("not a CBAM good" in s for s in rep.skipped)
    assert any("Annex III" in s for s in rep.skipped)
    assert any("electricity" in s for s in rep.skipped)


@pytest.mark.parametrize("year", [2025, 2026, 2031])
def test_year_out_of_range(year: int) -> None:
    with pytest.raises(CalcError, match=r"Art. 22"):
        quarterly_holding([], year)


def test_empty_input() -> None:
    rep = quarterly_holding([], 2027)
    assert all(q.required_certificates == 0 for q in rep.quarters)


def test_read_lines_public_api() -> None:
    lines = read_lines(EXAMPLE.read_text(encoding="utf-8"))
    assert len(lines) == 5
    assert lines[0].import_date == date(2027, 2, 10)


def test_to_dict_is_json_ready() -> None:
    d = quarterly_holding(_golden_lines(), 2027).to_dict()
    json.dumps(d)
    assert d["quarters"][0]["end"] == "2027-03-31"


def test_cli_text_and_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["holding", str(EXAMPLE), "--year", "2027"]) == 0
    out = capsys.readouterr().out
    assert "quarterly holding 2027" in out
    assert "Q4" in out
    assert main(["holding", str(EXAMPLE), "--year", "2027", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [q["quarter"] for q in data["quarters"]] == ["Q1", "Q2", "Q3", "Q4"]


def test_cli_rejects_2026_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["holding", str(EXAMPLE), "--year", "2026"]) == 2
    assert "Art. 22(2)" in capsys.readouterr().err


def test_cli_malformed_input(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    p = tmp_path / "x.csv"
    p.write_text("", encoding="utf-8")
    assert main(["holding", str(p), "--year", "2027"]) == 2
    assert "empty" in capsys.readouterr().err


# --- Art. 22(2a): timing after the 50 t threshold is first exceeded ------------------------------------------


def _hrc(mass: int, d: date) -> ImportLine:
    return ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(mass), import_date=d)


def test_threshold_exceeded_in_q1_due_from_q2() -> None:
    rep = quarterly_holding(_golden_lines(), GOLDEN["year"])
    assert rep.threshold_exceeded_quarter == "Q1"
    assert [q.due for q in rep.quarters] == [False, True, True, True]
    assert "exceeded in Q1" in rep.notes[0]


def test_threshold_exceeded_later_in_year() -> None:
    # 30 t in Q1 (below 50 t), +30 t in Q3 -> 60 t: exceeded in Q3, due from the end of Q4
    rep = quarterly_holding([_hrc(30, date(2027, 2, 1)), _hrc(30, date(2027, 8, 1))], 2027)
    assert rep.threshold_exceeded_quarter == "Q3"
    assert [q.due for q in rep.quarters] == [False, False, False, True]
    # the Q4 requirement is cumulative since 1 January (both lines)
    assert rep.quarters[3].lines == 2


def test_exactly_50_t_is_not_exceeded() -> None:
    rep = quarterly_holding([_hrc(50, date(2027, 2, 1))], 2027)
    assert rep.threshold_exceeded_quarter is None
    assert not any(q.due for q in rep.quarters)
    assert "not exceeded" in rep.notes[0] and "Art. 23(2)" in rep.notes[0]


def test_exceeded_in_q4_nothing_due_this_year() -> None:
    rep = quarterly_holding([_hrc(10, date(2027, 1, 5)), _hrc(45, date(2027, 11, 5))], 2027)
    assert rep.threshold_exceeded_quarter == "Q4"
    assert not any(q.due for q in rep.quarters)
    assert "outside this year" in rep.notes[0]


def test_cli_text_shows_due_column(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["holding", str(EXAMPLE), "--year", "2027"]) == 0
    out = capsys.readouterr().out
    assert " due " in out
    q1 = next(ln for ln in out.splitlines() if ln.startswith("Q1"))
    assert " no " in q1


def test_hydrogen_is_outside_the_threshold() -> None:
    h2 = ImportLine(cn_code="28041000", origin="CN", net_mass_t=Decimal(1), import_date=date(2027, 2, 1))
    rep = quarterly_holding([h2], 2027)
    assert rep.skipped == []
    assert all(q.due for q in rep.quarters)
    assert "hydrogen" in rep.notes[0]


def test_hydrogen_does_not_make_earlier_quarters_due() -> None:
    steel = ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(10), import_date=date(2027, 2, 1))
    h2 = ImportLine(cn_code="28041000", origin="CN", net_mass_t=Decimal(1), import_date=date(2027, 8, 1))
    rep = quarterly_holding([steel, h2], 2027)
    assert rep.skipped == []
    assert [q.due for q in rep.quarters] == [False, False, True, True]
    assert "from the end of Q3" in rep.notes[0] and "hydrogen" in rep.notes[0]


def test_threshold_before_hydrogen_keeps_threshold_timing() -> None:
    steel = ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(60), import_date=date(2027, 1, 10))
    h2 = ImportLine(cn_code="28041000", origin="CN", net_mass_t=Decimal(1), import_date=date(2027, 11, 1))
    rep = quarterly_holding([steel, h2], 2027)
    assert [q.due for q in rep.quarters] == [False, True, True, True]
    assert "first exceeded in Q1" in rep.notes[0]


def test_hydrogen_alone_due_while_other_goods_stay_under_threshold() -> None:
    # Art. 2a(4): the threshold article does not apply to hydrogen; 30 t steel stays exempt (Art. 2a(1))
    steel = ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(30), import_date=date(2027, 2, 1))
    h2 = ImportLine(cn_code="28041000", origin="CN", net_mass_t=Decimal(1), import_date=date(2027, 11, 1))
    rep = quarterly_holding([steel, h2], 2027)
    assert [q.due for q in rep.quarters] == [False, False, False, True]
    q4 = rep.quarters[3]
    assert q4.due_scope == "hydrogen" and q4.lines == 1 and q4.net_mass_t == Decimal(1)
    h_only = quarterly_holding([h2], 2027).quarters[3]
    assert q4.required_certificates == h_only.required_certificates
    assert rep.quarters[0].due_scope == "all" and rep.quarters[0].lines == 1  # figures for information


def test_hydrogen_scope_switches_to_all_goods_once_threshold_applies() -> None:
    h2 = ImportLine(cn_code="28041000", origin="CN", net_mass_t=Decimal(1), import_date=date(2027, 1, 15))
    steel = ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal(60), import_date=date(2027, 5, 1))
    rep = quarterly_holding([h2, steel], 2027)  # threshold exceeded in Q2 -> all goods due from Q3
    assert [q.due for q in rep.quarters] == [True, True, True, True]
    assert [q.due_scope for q in rep.quarters] == ["hydrogen", "hydrogen", "all", "all"]
    assert rep.quarters[1].lines == 1 and rep.quarters[2].lines == 2


def test_cli_marks_hydrogen_only_quarters(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "h.csv"
    f.write_text(
        "cn_code,origin,net_mass_t,import_date\n72083900,CN,30,2027-02-01\n28041000,CN,1,2027-11-01\n",
        encoding="utf-8",
    )
    assert main(["holding", str(f), "--year", "2027"]) == 0
    out = capsys.readouterr().out
    q4 = next(ln for ln in out.splitlines() if ln.startswith("Q4"))
    assert " H2 " in q4 and "only the hydrogen lines are due" in out
