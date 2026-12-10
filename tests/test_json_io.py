"""JSON input (read_json, lines_from_records), the published JSON Schemas, and the CLI around them."""

from __future__ import annotations

import io
import json
import math
from dataclasses import fields
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from hypothesis import given
from hypothesis import strategies as st

from cbamkit import (
    HoldingQuarter,
    HoldingReport,
    ImportLine,
    LineResult,
    Precursor,
    Report,
    attach_precursors,
    calculate,
    json_schema,
    lines_from_records,
    quarterly_holding,
    read_json,
    read_lines,
    read_precursors,
)
from cbamkit.calc import CalcError
from cbamkit.cli import main
from cbamkit.inputs import COLUMNS, LINE_FIELDS, PRECURSOR_COLUMNS, PRECURSOR_FIELDS
from cbamkit.schema import SCHEMAS

EX = Path(__file__).resolve().parent.parent / "examples"


def text(name: str) -> str:
    return (EX / name).read_text(encoding="utf-8")


def validate(instance: Any, name: str) -> None:
    schema = json_schema(name)
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.Draft202012Validator(schema).validate(instance)


# --- parity with the CSV input ------------------------------------------------------------------------------


def test_json_example_matches_csv_example() -> None:
    assert read_json(text("importer_2026.json")) == read_lines(text("importer_2026.csv"))
    a = calculate(read_json(text("importer_2026.json")), 2026).to_dict()
    b = calculate(read_lines(text("importer_2026.csv")), 2026).to_dict()
    assert a == b


def test_nested_precursors_match_precursor_csv() -> None:
    nested = read_json(text("complex_goods_2026.json"))
    linked = attach_precursors(
        read_lines(text("complex_goods_2026.csv")), read_precursors(text("complex_goods_2026_precursors.csv"))
    )
    assert nested == linked
    assert calculate(nested, 2026).to_dict() == calculate(linked, 2026).to_dict()


def test_numbers_are_exact_decimals() -> None:
    (ln,) = read_json('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": 0.1, "actual_direct_see": "1,25"}]')
    assert ln.net_mass_t == Decimal("0.1") and str(ln.net_mass_t) == "0.1"
    assert ln.actual_direct_see == Decimal("1.25")
    assert ln.line_id == "1"


def test_object_form_bom_and_schema_key() -> None:
    doc = '﻿{"$schema": "x", "lines": [{"cn_code": "72083900", "origin": "CN", "net_mass_t": 5}]}'
    (ln,) = read_json(doc)
    assert ln.net_mass_t == 5 and ln.precursors == ()


# --- malformed JSON input is an error, never a silent misread -----------------------------------------------

GOOD = '"cn_code": "72083900", "origin": "CN", "net_mass_t": 5'


@pytest.mark.parametrize(
    ("doc", "msg"),
    [
        ("", "invalid JSON at line 1 column 1"),
        ("[{" + GOOD + "}", "invalid JSON"),
        ('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": NaN}]', "NaN is not a number"),
        ('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": -Infinity}]', "-Infinity is not a number"),
        ('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": 5, "net_mass_t": 50}]', "duplicate key"),
        ("[{" + GOOD + ', "actual_direct_SEE": 1}]', "input JSON line 1: unknown field(s) 'actual_direct_SEE'"),
        ('[{"cn_code": "72083900", "net_mass_t": 5}]', "input JSON line 1: origin is missing or empty"),
        ('[{"cn_code": "72083900", "origin": "", "net_mass_t": 5}]', "origin is missing or empty"),
        ('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": true}]', "got a boolean"),
        ('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": [5]}]', "unsupported type list"),
        ('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": "5 t"}]', "field net_mass_t is not a finite number"),
        ('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": 1e12}]', "is not a finite number"),
        ("[{" + GOOD + ', "import_date": "14.02.2026"}]', "invalid import_date"),
        ("[5]", "input JSON line 1: expected an object"),
        ('{"lines": [], "extra": 1}', "unknown key(s): 'extra'"),
        ('{"rows": []}', 'must have a "lines" list'),
        ('{"lines": {}}', "expected a list of lines"),
        ('"lines"', "expected a list of lines"),
        ("[{" + GOOD + ', "precursors": {"cn_code": "x"}}]', "precursors must be a list"),
        (
            "[{" + GOOD + ', "precursors": [{"cn_code": "72083900", "specific_mass": 1, "line_id": "A"}]}]',
            "input JSON line 1 precursor 1: unknown field(s) 'line_id'",
        ),
        ("[{" + GOOD + ', "precursors": [{"cn_code": "72083900"}]}]', "precursor 1: specific_mass is missing"),
        (
            "[{" + GOOD + ', "precursors": [{"cn_code": "72083900", "specific_mass": -1}]}]',
            "precursor 1: specific_mass must not be negative",
        ),
        ("[" * 100_000 + "]" * 100_000, "cannot be read"),
        ('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": ' + "9" * 5000 + "}]", "input JSON"),
    ],
)
def test_malformed_json_is_rejected(doc: str, msg: str) -> None:
    with pytest.raises(CalcError) as exc:
        read_json(doc)
    assert msg in str(exc.value)


@given(
    st.recursive(
        st.none() | st.booleans() | st.integers() | st.floats() | st.text(),
        lambda c: st.lists(c) | st.dictionaries(st.text(), c),
        max_leaves=20,
    )
)
def test_read_json_fuzz_only_raises_calc_error(value: object) -> None:
    for doc in (json.dumps(value), json.dumps([value]), json.dumps({"lines": [value]})):
        try:
            lines = read_json(doc)
        except CalcError:
            continue
        rep = calculate(lines, 2026)  # whatever parsed must calculate (per-line errors are fine)
        validate(json.loads(json.dumps(rep.to_dict())), "report")


# --- lines_from_records (library) ---------------------------------------------------------------------------


def test_records_accept_python_values() -> None:
    recs = [
        {
            "line_id": "A",
            "cn_code": "72083900",
            "origin": "CN",
            "net_mass_t": 420.5,  # float via repr: exactly 420.5
            "import_date": datetime(2026, 2, 14, 10, 30),
            "actual_direct_see": math.nan,  # pandas gap = empty
            "actual_sefa": None,
            "production_route": "c",
            "precursors": (Precursor(cn_code="72083900", specific_mass=Decimal("1.03"), origin="CN"),),
        },
        {"cn_code": "72071114", "origin": "IN", "net_mass_t": 310, "import_date": date(2026, 3, 2)},
    ]
    a, b = lines_from_records(recs)
    assert a.net_mass_t == Decimal("420.5") and a.import_date == date(2026, 2, 14)
    assert a.actual_direct_see is None and a.production_route == "C"
    assert a.precursors[0].specific_mass == Decimal("1.03")
    assert b.line_id == "2" and b.net_mass_t == Decimal(310)


@pytest.mark.parametrize(
    ("records", "msg"),
    [
        ("cn_code,origin", "expected a list of records, got str"),
        ({"cn_code": "72083900"}, "expected a list of records, got dict"),
        ([{"cn_code": "72083900", "origin": "CN", "net_mass_t": math.inf}], "record 1: field net_mass_t"),
        ([{"cn_code": "72083900", "origin": "CN", "net_mass_t": 10**5000}], "record 1: field net_mass_t"),
        ([{"cn_code": "72083900", "origin": "CN", "net_mass_t": 5, 7: 1}], "unknown field(s) 7"),
        ([{"cn_code": "72083900", "origin": "CN", "net_mass_t": object()}], "unsupported type object"),
    ],
)
def test_records_reject_bad_input(records: Any, msg: str) -> None:
    with pytest.raises(CalcError) as exc:
        lines_from_records(records)
    assert msg in str(exc.value)


def test_attach_precursors_refuses_a_second_source() -> None:
    lines = read_json(text("complex_goods_2026.json"))
    with pytest.raises(CalcError, match="already has precursors in the import file"):
        attach_precursors(lines, read_precursors(text("complex_goods_2026_precursors.csv")))


# --- schemas ------------------------------------------------------------------------------------------------


def test_example_inputs_conform_to_input_schema() -> None:
    validate(json.loads(text("importer_2026.json")), "input")
    validate(json.loads(text("complex_goods_2026.json")), "input")


def test_reports_conform_to_schemas() -> None:
    validate(json.loads(json.dumps(calculate(read_json(text("importer_2026.json")), 2026).to_dict())), "report")
    validate(json.loads(json.dumps(calculate(read_json(text("complex_goods_2026.json")), 2026).to_dict())), "report")
    hold = quarterly_holding(read_lines(text("importer_2027.csv")), 2027)
    validate(json.loads(json.dumps(hold.to_dict())), "holding")


def test_error_lines_conform_to_report_schema() -> None:
    bad = [
        ImportLine(cn_code=5, origin=None, net_mass_t=1.5),  # type: ignore[arg-type]
        ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal("NaN")),
        ImportLine(cn_code="72083900", origin="CN", net_mass_t=7, line_id=3),  # type: ignore[arg-type]
        "not a line",
    ]
    rep = calculate(bad, 2026)  # type: ignore[arg-type]
    assert [r.status for r in rep.lines] == ["error"] * 4
    validate(json.loads(json.dumps(rep.to_dict())), "report")


def _props(schema: dict[str, Any], ref: str | None = None) -> dict[str, Any]:
    node = schema["$defs"][ref] if ref else schema
    return node


@pytest.mark.parametrize(
    ("name", "ref", "cls"),
    [
        ("report", None, Report),
        ("report", "line", LineResult),
        ("holding", None, HoldingReport),
        ("holding", "quarter", HoldingQuarter),
    ],
)
def test_output_schemas_list_every_field(name: str, ref: str | None, cls: type) -> None:
    # a new dataclass field must be added to the published schema (additionalProperties is false)
    node = _props(json_schema(name), ref)
    names = [f.name for f in fields(cls)]
    assert list(node["properties"]) == names
    assert node["required"] == names
    assert node["additionalProperties"] is False


def test_input_schema_lists_every_column() -> None:
    s = json_schema("input")
    assert list(s["$defs"]["line"]["properties"]) == list(LINE_FIELDS) == [*COLUMNS, "precursors"]
    assert list(s["$defs"]["precursor"]["properties"]) == list(PRECURSOR_FIELDS)
    assert set(PRECURSOR_FIELDS) == set(PRECURSOR_COLUMNS) - {"line_id"}


def test_input_schema_rejects_what_read_json_rejects() -> None:
    v = jsonschema.Draft202012Validator(json_schema("input"))
    assert not v.is_valid([{"cn_code": "72083900", "origin": "CN", "net_mass_t": 5, "actual_direct_SEE": 1}])
    assert not v.is_valid([{"cn_code": "72083900", "net_mass_t": 5}])
    assert not v.is_valid({"lines": [], "extra": 1})


# --- CLI ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", SCHEMAS)
def test_cli_schema_prints_the_schema(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["schema", name]) == 0
    assert json.loads(capsys.readouterr().out) == json_schema(name)


def test_cli_calc_reads_json_file_and_stdin(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["calc", str(EX / "complex_goods_2026.json"), "--year", "2026", "--format", "json"]) == 0
    from_file = json.loads(capsys.readouterr().out)
    validate(from_file, "report")
    monkeypatch.setattr(
        "sys.stdin", io.TextIOWrapper(io.BytesIO(text("complex_goods_2026.json").encode()))
    )  # detected by its first "["
    assert main(["calc", "-", "--year", "2026", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out) == from_file


def test_cli_holding_reads_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    recs = [{k: v for k, v in r.items() if v} for r in _csv_dicts(text("importer_2027.csv"))]
    p = tmp_path / "imports.txt"  # no .json name: detected from the content
    p.write_text(json.dumps(recs), encoding="utf-8")
    assert main(["holding", str(p), "--year", "2027", "--format", "json"]) == 0
    a = json.loads(capsys.readouterr().out)
    assert main(["holding", str(EX / "importer_2027.csv"), "--year", "2027", "--format", "json"]) == 0
    assert a == json.loads(capsys.readouterr().out)
    validate(a, "holding")


def _csv_dicts(t: str) -> list[dict[str, str]]:
    import csv

    return list(csv.DictReader(io.StringIO(t)))


def test_cli_input_format_override_and_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "x.json"
    p.write_text('[{"cn_code": "72083900", "origin": "CN", "net_mass_t": NaN}]', encoding="utf-8")
    assert main(["calc", str(p), "--year", "2026"]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "cbamkit: error: input JSON: NaN is not a number" in out.err
    assert main(["calc", str(EX / "importer_2026.json"), "--year", "2026", "--input-format", "csv"]) == 2
    assert "missing required column" in capsys.readouterr().err
    c = tmp_path / "c.json"  # a CSV with a .json name is read as CSV when forced
    c.write_text(text("importer_2026.csv"), encoding="utf-8")
    assert main(["calc", str(c), "--year", "2026", "--brief", "--input-format", "csv"]) == 0
    capsys.readouterr()
    assert main(["calc", str(c), "--year", "2026", "--brief"]) == 2
    assert "invalid JSON" in capsys.readouterr().err


_VALUES = (
    st.none()
    | st.booleans()
    | st.integers(-(10**13), 10**13)
    | st.floats()
    | st.decimals()
    | st.text(max_size=12)
    | st.sampled_from(["72083900", "2716000000", "31021019", "CN", "EU", "unknown", "2026-05-01", "C", "1,5", "-0"])
    | st.dates()
)
_PRECURSOR = st.dictionaries(st.sampled_from(PRECURSOR_FIELDS), _VALUES, max_size=7)
_RECORD = st.dictionaries(
    st.sampled_from(LINE_FIELDS), _VALUES | st.lists(_PRECURSOR | _VALUES, max_size=3), min_size=2, max_size=8
)


@given(st.lists(_RECORD, max_size=4))
def test_records_fuzz_only_raises_calc_error(records: list[dict[str, Any]]) -> None:
    try:
        lines = lines_from_records(records)
    except CalcError:
        return
    rep = calculate(lines, 2026)
    validate(json.loads(json.dumps(rep.to_dict())), "report")
