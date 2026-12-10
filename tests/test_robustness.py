"""Property and fuzz tests (v0.3.2): hostile CSV, CLI and library input must never raise past the API.

CLI: exit code 0, 1 or 2, and on 2 a one-line "cbamkit: error:" message. Library: ``calculate`` and
``quarterly_holding`` turn every bad line into an error/skipped entry instead of aborting the whole call.
"""

from __future__ import annotations

import contextlib
import io
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from cbamkit import ImportLine, Precursor, calculate, quarterly_holding
from cbamkit import dataset as ds
from cbamkit.calc import CalcError, q2, q3
from cbamkit.cli import main, render_csv, render_text
from cbamkit.inputs import COLUMNS, PRECURSOR_COLUMNS, parse_decimal, read_lines

# --- strategies ------------------------------------------------------------------------------------------

NUMBERS = st.one_of(
    st.decimals(min_value=0, max_value=10**6, places=3, allow_nan=False).map(str),
    st.sampled_from(["", "NaN", "inf", "-1", "1e40", "1e-40", "1,5", "1.000,5", "0", "-0", "1_000", "٣", "0x10"]),
    st.text(max_size=8),
)
CELLS = st.one_of(
    NUMBERS,
    st.sampled_from(["72083900", "7208 39 00", "2507008080", "27160000", "28041000", "72031000", "1234"]),
    st.sampled_from(["CN", "IN", "Türkiye", "unknown", "NO", "XI", "Germany", "ZZ", "", "Q", "Ö"]),
    st.dates(min_value=date(2025, 1, 1), max_value=date(2031, 12, 31)).map(date.isoformat),
    st.sampled_from(["2026-13-40", "14.02.2026", "A", "BCD", "'", '"', '"a,b"', "\\", "\x00", "\r"]),
    st.text(max_size=12),
)
HEADER_NAMES = st.lists(st.one_of(st.sampled_from(sorted(COLUMNS)), st.text(max_size=6)), min_size=1, max_size=12).map(
    lambda h: ["cn_code", "origin", "net_mass_t", *h]
)


@st.composite
def csv_texts(draw: st.DrawFn) -> str:
    header = draw(st.one_of(HEADER_NAMES, st.lists(st.text(max_size=8), max_size=5)))
    sep = draw(st.sampled_from([",", ";", "\t"]))
    rows = draw(st.lists(st.lists(CELLS, max_size=len(header) + 2), max_size=6))
    lines = [sep.join(header), *(sep.join(r) for r in rows)]
    return draw(st.sampled_from(["\n", "\r\n"])).join(lines) + draw(st.sampled_from(["", "\n"]))


ANY_VALUE = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(10**15), max_value=10**15),
    st.floats(allow_nan=True, allow_infinity=True),
    st.decimals(allow_nan=True, allow_infinity=True),
    st.text(max_size=10),
    st.dates(),
    st.datetimes(),
    st.just(()),
)


@st.composite
def hostile_lines(draw: st.DrawFn) -> ImportLine:
    def pick(good: st.SearchStrategy[object]) -> object:
        return draw(st.one_of(good, ANY_VALUE))

    return ImportLine(
        cn_code=pick(st.sampled_from(["72083900", "28041000", "2507008080", "27160000"])),  # type: ignore[arg-type]
        origin=pick(st.sampled_from(["CN", "IN", "NO", "unknown"])),  # type: ignore[arg-type]
        net_mass_t=pick(st.decimals(min_value=0, max_value=10**4, places=2)),  # type: ignore[arg-type]
        line_id=pick(st.text(max_size=4)),  # type: ignore[arg-type]
        import_date=pick(st.dates(min_value=date(2026, 1, 1), max_value=date(2027, 12, 31))),  # type: ignore[arg-type]
        actual_direct_see=pick(st.none()),  # type: ignore[arg-type]
        actual_indirect_see=pick(st.none()),  # type: ignore[arg-type]
        actual_sefa=pick(st.none()),  # type: ignore[arg-type]
        carbon_price_eff_eur_per_t=pick(st.none()),  # type: ignore[arg-type]
        default_carbon_price_eur_per_tco2e=pick(st.none()),  # type: ignore[arg-type]
        production_route=pick(st.none()),  # type: ignore[arg-type]
        precursors=draw(
            st.one_of(st.just(()), st.none(), st.lists(st.just(Precursor("72031000", Decimal(1)))), ANY_VALUE)
        ),  # type: ignore[arg-type]
    )


# --- CLI fuzz --------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def fuzz_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("fuzz")


def _run(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str, str]:
    rc = main(argv)
    out, err = capsys.readouterr()
    assert rc in (0, 1, 2), (rc, err)
    if rc == 2:
        assert err.startswith("cbamkit: error:"), err
        assert "Traceback" not in err
    return rc, out, err


@given(text=csv_texts(), year=st.sampled_from(["2025", "2026", "2028"]), fmt=st.sampled_from(["text", "json", "csv"]))
def test_fuzz_calc_csv(fuzz_dir: Path, capsys: pytest.CaptureFixture[str], text: str, year: str, fmt: str) -> None:
    p = fuzz_dir / "in.csv"
    p.write_text(text, encoding="utf-8", errors="surrogatepass", newline="")
    rc, out, _ = _run(capsys, ["calc", str(p), "--year", year, "--format", fmt])
    if rc != 2 and fmt == "json":
        json.loads(out)


@given(text=csv_texts(), year=st.sampled_from(["2026", "2027", "2030"]))
def test_fuzz_holding_csv(fuzz_dir: Path, capsys: pytest.CaptureFixture[str], text: str, year: str) -> None:
    p = fuzz_dir / "in.csv"
    p.write_text(text, encoding="utf-8", errors="surrogatepass", newline="")
    rc, _, _ = _run(capsys, ["holding", str(p), "--year", year, "--format", "json"])
    assert rc != 1  # holding skips bad lines instead of failing


@given(data=st.binary(max_size=300))
def test_fuzz_calc_raw_bytes(fuzz_dir: Path, capsys: pytest.CaptureFixture[str], data: bytes) -> None:
    p = fuzz_dir / "raw.csv"
    p.write_bytes(b"cn_code,origin,net_mass_t\n" + data)
    _run(capsys, ["calc", str(p), "--year", "2026", "--brief"])


@given(
    rows=st.lists(st.lists(CELLS, min_size=3, max_size=len(PRECURSOR_COLUMNS) + 1), max_size=5),
)
def test_fuzz_precursor_csv(fuzz_dir: Path, capsys: pytest.CaptureFixture[str], rows: list[list[str]]) -> None:
    goods = fuzz_dir / "goods.csv"
    goods.write_text("line_id,cn_code,origin,net_mass_t,actual_direct_see\ng1,72083900,CN,10,0.5\n", encoding="utf-8")
    pre = fuzz_dir / "pre.csv"
    lines = [",".join(PRECURSOR_COLUMNS), *(",".join(["g1", *r[1:]]) for r in rows)]
    pre.write_text("\n".join(lines) + "\n", encoding="utf-8", errors="surrogatepass")
    _run(capsys, ["calc", str(goods), "--year", "2026", "--precursors", str(pre), "--format", "csv"])


@given(cn=st.text(max_size=14), country=st.text(max_size=12))
def test_fuzz_lookup(capsys: pytest.CaptureFixture[str], cn: str, country: str) -> None:
    # "--country=" keeps a country that looks like an option (e.g. "--country") from being parsed as one
    rc, out, _ = _run(capsys, ["lookup", f"--country={country}", "--", cn])
    assert rc != 1
    if rc == 2:
        assert out == ""  # errors are found before anything is printed


# --- library fuzz ----------------------------------------------------------------------------------------


@given(lines=st.lists(hostile_lines(), max_size=4), year=st.sampled_from([2026, 2027]))
def test_fuzz_calculate_never_raises(lines: list[ImportLine], year: int) -> None:
    rep = calculate(lines, year, price=Decimal(80), ref_price=Decimal(75))
    assert len(rep.lines) == len(lines)
    for r in rep.lines:
        assert r.status in ("ok", "out_of_scope", "exempt_origin", "error")
        if r.status == "error":
            assert r.steps[-1].startswith("error: ")
    render_text(rep)
    render_csv(rep)
    json.dumps(rep.to_dict(), default=str)


@given(lines=st.lists(hostile_lines(), max_size=4))
def test_fuzz_holding_never_raises(lines: list[ImportLine]) -> None:
    rep = quarterly_holding(lines, 2027)
    assert len(rep.quarters) == 4
    assert rep.quarters[-1].lines + len(rep.skipped) == len(lines)


VALID_AMOUNT = st.decimals(min_value=0, max_value=Decimal("999999999999.999"), places=3)


@given(
    mass=VALID_AMOUNT,
    direct=st.one_of(st.none(), VALID_AMOUNT),
    sefa=st.one_of(st.none(), VALID_AMOUNT),
    price=VALID_AMOUNT,
    cn=st.sampled_from(["72083900", "72142000", "31021019", "25232900", "28041000", "76011090"]),
    origin=st.sampled_from(["CN", "IN", "TR", "ZZ"]),
)
def test_valid_input_properties(
    mass: Decimal, direct: Decimal | None, sefa: Decimal | None, price: Decimal, cn: str, origin: str
) -> None:
    """Any valid line in range gives a result: no negative certificates or cost, embedded = SEE x mass."""
    line = ImportLine(cn, origin, mass, actual_direct_see=direct, actual_sefa=sefa)
    rep = calculate([line], 2026, price=price)
    r = rep.lines[0]
    assert r.status == "ok", r.steps
    assert r.certificates >= 0
    assert r.cost_eur >= 0
    assert r.embedded_emissions == r.see * mass
    assert rep.total_certificates_whole >= rep.total_certificates
    q2(r.cost_eur), q3(r.embedded_emissions)  # never raises, however large
    render_text(rep)


@given(text=st.text(max_size=30))
def test_parse_decimal_is_total(text: str) -> None:
    try:
        d = parse_decimal(text)
    except ValueError:
        return
    assert d.is_finite()
    assert abs(d) < Decimal(10) ** 12


@given(text=st.text(max_size=16))
def test_normalize_cn_is_total(text: str) -> None:
    try:
        cn = ds.normalize_cn(text)
    except ds.DataError:
        return
    assert len(cn) in (8, 10)
    assert set(cn) <= set("0123456789")


@given(text=csv_texts())
def test_read_lines_raises_only_calcerror(text: str) -> None:
    with contextlib.suppress(CalcError):
        read_lines(text)


# --- regressions for crashes found by the fuzzer (0.3.1) --------------------------------------------------

GOOD = "cn_code,origin,net_mass_t,actual_direct_see,carbon_price_eff_eur_per_t\n72083900,CN,10,2,5\n"


def _write(tmp_path: Path, text: str) -> str:
    p = tmp_path / "in.csv"
    p.write_text(text, encoding="utf-8")
    return str(p)


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--ref-price", "0"], "ref_price must be greater than zero"),  # was decimal.DivisionByZero
        (["--ref-price", "-1"], "ref_price must not be negative"),  # gave negative cost
        (["--price", "-5"], "price must not be negative"),  # gave negative cost
    ],
)
def test_bad_prices_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: list[str], message: str) -> None:
    rc = main(["calc", _write(tmp_path, GOOD), "--year", "2026", *extra])
    err = capsys.readouterr().err
    assert rc == 2
    assert message in err


def test_huge_values_do_not_crash_rounding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1e12 t x 1e12 tCO2e/t x 1e12 EUR = 1e36 EUR: Decimal.quantize used to raise InvalidOperation
    text = "cn_code,origin,net_mass_t,actual_direct_see\n72083900,CN,999999999999,999999999999\n"
    rc = main(["calc", _write(tmp_path, text), "--year", "2026", "--price", "999999999999", "--format", "csv"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "999999999998" in out


def test_negative_actual_value_is_a_line_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = "cn_code,origin,net_mass_t,actual_direct_see\n72083900,CN,10,-1\n"
    rc = main(["calc", _write(tmp_path, text), "--year", "2026"])
    assert rc == 1
    assert "actual_direct_see must not be negative" in capsys.readouterr().out


def test_duplicate_column_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(
        ["calc", _write(tmp_path, "cn_code,origin,net_mass_t,net_mass_t\n72083900,CN,10,1000\n"), "--year", "2026"]
    )
    assert rc == 2
    assert "duplicate column(s) in the header: net_mass_t" in capsys.readouterr().err


def test_non_ascii_digits_in_cn_code(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["lookup", "٧٢٠٨٣٩٠٠"])  # Arabic-Indic 72083900
    assert rc == 2
    assert "non-ASCII digits" in capsys.readouterr().err


def test_lookup_electricity_with_country(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["lookup", "27160000", "--country", "CN"])
    out, err = capsys.readouterr()
    assert rc == 0, err
    assert "not shipped" in out


def test_unreadable_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["calc", str(tmp_path / "missing.csv"), "--year", "2026"])
    assert rc == 2
    assert capsys.readouterr().err.startswith("cbamkit: error: cannot read ")


def test_broken_pipe_is_quiet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Closed(io.StringIO):
        def write(self, s: str) -> int:
            raise BrokenPipeError(32, "Broken pipe")

    err = io.StringIO()
    monkeypatch.setattr("sys.stdout", Closed())
    monkeypatch.setattr("sys.stderr", err)
    assert main(["calc", _write(tmp_path, GOOD), "--year", "2026"]) == 141
    assert err.getvalue() == ""


def test_help_lists_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["calc", "--help"])
    assert "141  output pipe closed" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"net_mass_t": 1.5}, "net_mass_t must be a Decimal, got float"),
        ({"net_mass_t": Decimal("NaN")}, "net_mass_t must be a finite number"),
        ({"net_mass_t": None}, "net_mass_t must be a Decimal, got NoneType"),
        ({"net_mass_t": Decimal("1e20")}, "net_mass_t must be below 1e12"),
        ({"origin": None}, "origin must be a string"),
        ({"import_date": "2026-01-01"}, "import_date must be a datetime.date"),
        ({"actual_direct_see": 2.0}, "actual_direct_see must be a Decimal"),
        ({"production_route": 7}, "production_route must be a string"),
        ({"precursors": [1]}, "precursors must be a tuple of Precursor"),
    ],
)
def test_library_bad_line_is_a_line_error(kwargs: dict[str, object], message: str) -> None:
    base: dict[str, object] = {"cn_code": "72083900", "origin": "CN", "net_mass_t": Decimal(10)}
    base.update(kwargs)
    good = ImportLine("72083900", "CN", Decimal(10))
    rep = calculate([ImportLine(**base), good], 2026)  # type: ignore[arg-type]
    assert rep.lines[0].status == "error"
    assert message in rep.lines[0].steps[-1]
    assert rep.lines[1].status == "ok"  # the other line is still calculated


def test_library_bad_ref_price_raises_calcerror() -> None:
    with pytest.raises(CalcError, match="ref_price must be greater than zero"):
        calculate([], 2026, ref_price=Decimal(0))


def test_holding_accepts_datetime_import_date() -> None:
    # comparing a datetime with the quarter-end dates used to raise TypeError
    lines = [ImportLine("72083900", "CN", Decimal(60), import_date=datetime(2027, 2, 1, 12, 0))]
    rep = quarterly_holding(lines, 2027)
    assert rep.quarters[0].lines == 1
    assert rep.threshold_exceeded_quarter == "Q1"


def test_holding_bad_import_date_is_skipped() -> None:
    rep = quarterly_holding([ImportLine("72083900", "CN", Decimal(60), import_date="2027-02-01")], 2027)  # type: ignore[arg-type]
    assert rep.skipped and "import_date must be a datetime.date" in rep.skipped[0]


def test_control_characters_are_escaped_in_text_and_csv(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # ESC sequences and BEL from the input reached the terminal unchanged
    p = tmp_path / "in.csv"
    p.write_bytes(b"line_id,cn_code,origin,net_mass_t\nX\x1b[2J,72083900,C\x07N,10\n")
    for fmt in ("csv", "text"):
        rc = main(["calc", str(p), "--year", "2026", "--format", fmt])
        out = capsys.readouterr().out
        assert rc == 1
        assert "\x1b" not in out
        assert "\x07" not in out
        assert r"X\u001b[2J" in out


def test_nul_in_output_does_not_crash_csv_writer() -> None:
    # Python >= 3.11 reads NUL from a CSV; csv.writer then raised "need to escape" in render_csv
    rep = calculate([ImportLine("72083900", "C\x00N", Decimal(10), line_id="a\x00")], 2026)
    out = render_csv(rep) + render_text(rep)
    assert "\x00" not in out
    assert r"a\u0000" in out


def test_csv_output_survives_nul_in_bad_library_mass() -> None:
    # found by the fuzz test: an invalid net_mass_t is echoed into the CSV row and csv.writer cannot write NUL
    # (since 0.4.0 the wrong-typed mass is reported as 0 in the error line, so the report keeps its schema;
    # a NUL in a string field that is echoed must still be escaped)
    bad = ImportLine(cn_code="72083900", origin="CN", net_mass_t="\x00", line_id="a\x00")  # type: ignore[arg-type]
    rep = calculate([bad], 2026)
    assert rep.lines[0].status == "error"
    assert rep.lines[0].net_mass_t == 0
    assert "net_mass_t must be a Decimal, got str" in rep.lines[0].steps[-1]
    assert r"a\u0000" in render_csv(rep)
