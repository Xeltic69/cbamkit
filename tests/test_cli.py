from __future__ import annotations

import json
from pathlib import Path

import pytest

from cbamkit.cli import main, read_lines

EXAMPLE = Path(__file__).parent.parent / "examples" / "importer_2026.csv"


def test_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["calc", "--help"])
    out = capsys.readouterr().out
    assert "net_mass_t" in out and "--year" in out


def test_calc_text_example(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["calc", str(EXAMPLE), "--year", "2026"]) == 0
    out = capsys.readouterr().out
    assert "NOT LEGAL OR TAX ADVICE" in out
    assert "data version 2026.12.10" in out
    assert "HRC-CN-01" in out and "911.379 certificates" in out


def test_calc_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["calc", str(EXAMPLE), "--year", "2026", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["data_version"] == "2026.12.10"
    statuses = {r["line_id"]: r["status"] for r in data["lines"]}
    assert statuses["HRC-NO-15"] == "exempt_origin"
    assert statuses["PLASTIC-CN-16"] == "out_of_scope"


def test_calc_csv(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["calc", str(EXAMPLE), "--year", "2026", "--format", "csv"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("line_id,cn_code")
    assert len(lines) == 17


def test_semicolon_and_decimal_comma() -> None:
    lines = read_lines("cn_code;origin;net_mass_t\n72083900;CN;12,5\n")
    assert str(lines[0].net_mass_t) == "12.5"


def test_missing_column(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    p = tmp_path / "x.csv"
    p.write_text("cn_code,origin\n72083900,CN\n", encoding="utf-8")
    assert main(["calc", str(p), "--year", "2026"]) == 2
    assert "net_mass_t" in capsys.readouterr().err


def test_unsupported_year(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["calc", str(EXAMPLE), "--year", "2035"]) == 2


def test_lookup_and_info(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lookup", "72083900", "--country", "CN"]) == 0
    out = capsys.readouterr().out
    assert "3.187" in out and "1.370" in out
    assert main(["info"]) == 0
    assert "2026/1862" in capsys.readouterr().out
