"""Robustness of v0.3.3: silent misreads of CSV input, production routes, and the CLI's last-resort error path."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from cbamkit import CalcError, ImportLine, Precursor, calculate, cli, quarterly_holding, read_lines, read_precursors
from cbamkit.calc import _route
from cbamkit.cli import main

HEADER = "cn_code,origin,net_mass_t"


def _write(tmp_path: Path, text: str, name: str = "in.csv") -> str:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return str(p)


# --- surplus cells -----------------------------------------------------------------------------------------


def test_unquoted_decimal_comma_is_not_read_as_integer(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # "1,5" in a comma-separated file used to give 1 t (the 5 was dropped without a word)
    rc = main(["calc", _write(tmp_path, f"{HEADER}\n72083900,CN,1,5\n"), "--year", "2026"])
    out, err = capsys.readouterr()
    assert rc == 2
    assert out == ""
    assert "input CSV row 2: 4 cells but the header has 3 columns (surplus: '5')" in err
    assert 'must be quoted ("1,5")' in err


def test_quoted_decimal_comma_still_works() -> None:
    (line,) = read_lines(f'{HEADER}\n72083900,CN,"1,5"\n')
    assert line.net_mass_t == Decimal("1.5")


def test_trailing_empty_cells_are_allowed() -> None:
    # spreadsheets often write trailing separators
    (line,) = read_lines(f"{HEADER}\n72083900,CN,10,,\n")
    assert line.net_mass_t == 10


def test_semicolon_surplus_has_no_comma_hint() -> None:
    with pytest.raises(CalcError, match=r"row 3: 4 cells but the header has 3 columns \(surplus: 'x'\)$"):
        read_lines("cn_code;origin;net_mass_t\n72083900;CN;1,5\n72083900;CN;2;x\n")


def test_precursor_csv_surplus_is_rejected() -> None:
    with pytest.raises(CalcError, match="precursor CSV row 2: 4 cells"):
        read_precursors("line_id,cn_code,specific_mass\ng1,72031000,1,1\n")


def test_surplus_on_otherwise_blank_row_is_rejected() -> None:
    with pytest.raises(CalcError, match="row 2: 5 cells"):
        read_lines(f"{HEADER}\n,,,,stray\n")


# --- production routes -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "norm"), [("C", "C"), (" c ", "C"), ("cf", "CF"), ("C F", "CF"), ("", None), (None, None)]
)
def test_route_normalised(raw: str | None, norm: str | None) -> None:
    assert _route(raw, "production_route") == norm


@pytest.mark.parametrize("raw", ["ZZZ", "M", "C,F", "route C", chr(0xFF23), "1", "C-F"])  # FF23: fullwidth C
def test_route_invalid(raw: str) -> None:
    with pytest.raises(CalcError, match="is not a benchmark route"):
        _route(raw, "production_route")


@given(st.one_of(st.none(), st.text(max_size=8), st.integers(), st.floats()))
def test_route_is_total(v: object) -> None:
    try:
        r = _route(v, "production_route")
    except CalcError:
        return
    assert r is None or (r.isascii() and r.isalpha() and set(r) <= set("ABCDEFGHIJKL"))


def test_bad_route_is_a_line_error_not_a_silent_fallback(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 'ZZZ' used to match no benchmark and silently fall back to the highest one
    text = f"{HEADER},production_route\n72083900,CN,10,ZZZ\n72083900,CN,10,c\n"
    rc = main(["calc", _write(tmp_path, text), "--year", "2026", "--brief"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "production_route 'ZZZ' is not a benchmark route" in out
    assert "[2] CN 72083900 from CN, 10 t: ok" in out


def test_library_route_case_and_spaces_are_normalised() -> None:
    lower = calculate([ImportLine("72083900", "CN", Decimal(10), production_route=" c ")], 2026).lines[0]
    upper = calculate([ImportLine("72083900", "CN", Decimal(10), production_route="C")], 2026).lines[0]
    assert lower.status == "ok" and lower.certificates == upper.certificates
    assert not any("no benchmark for route" in s for s in lower.steps)


def test_bad_precursor_route_is_a_line_error() -> None:
    line = ImportLine(
        "72104900",
        "IN",
        Decimal(10),
        line_id="g",
        actual_direct_see=Decimal("0.1"),
        precursors=(Precursor("72083900", Decimal(1), "CN", production_route="X"),),
    )
    r = calculate([line], 2026).lines[0]
    assert r.status == "error"
    assert "precursor 1: production_route 'X' is not a benchmark route" in r.steps[-1]


def test_holding_skips_bad_route() -> None:
    from datetime import date

    rep = quarterly_holding(
        [ImportLine("72083900", "CN", Decimal(60), import_date=date(2027, 2, 1), production_route="?")], 2027
    )
    assert any("is not a benchmark route" in s for s in rep.skipped)


# --- CLI error paths ---------------------------------------------------------------------------------------


def test_directory_as_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["calc", str(tmp_path), "--year", "2026"])
    assert rc == 2
    assert "is a directory, expected a CSV or JSON file" in capsys.readouterr().err


@pytest.mark.parametrize("country", ["", "  ", "Atlantis"])
def test_lookup_bad_country_prints_only_the_error(capsys: pytest.CaptureFixture[str], country: str) -> None:
    rc = main(["lookup", "72083900", "--country", country])
    out, err = capsys.readouterr()
    assert rc == 2
    assert out == ""  # used to print the scope lines first, or ignore an empty country
    assert err.startswith("cbamkit: error: unknown country")


def test_unexpected_exception_exit_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("kaputt\x1b[31m")

    monkeypatch.setattr(cli, "calculate", boom)
    monkeypatch.delenv("CBAMKIT_DEBUG", raising=False)
    rc = main(["calc", _write(tmp_path, f"{HEADER}\n72083900,CN,10\n"), "--year", "2026"])
    err = capsys.readouterr().err
    assert rc == 3
    assert err.startswith("cbamkit: internal error: RuntimeError: kaputt\\u001b[31m")  # escaped
    assert "Traceback" not in err and "\x1b" not in err
    assert "CBAMKIT_DEBUG=1" in err

    monkeypatch.setenv("CBAMKIT_DEBUG", "1")
    with pytest.raises(RuntimeError, match="kaputt"):
        main(["calc", _write(tmp_path, f"{HEADER}\n72083900,CN,10\n"), "--year", "2026"])
