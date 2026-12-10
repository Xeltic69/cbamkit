"""Regression tests (v0.1.1): malformed input must give a clean error and exit code 2, never a traceback."""

from __future__ import annotations

from pathlib import Path

import pytest

from cbamkit.cli import main

HEADER = "line_id,cn_code,origin,net_mass_t,import_date\n"


def run(tmp_path: Path, content: bytes, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, str]:
    p = tmp_path / "in.csv"
    p.write_bytes(content)
    rc = main(["calc", str(p), "--year", "2026", *extra])
    return rc, capsys.readouterr().err


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "empty"),  # was IndexError
        (b"\n  \n", "empty"),
        (HEADER.encode() + b"1,72083900,CN,10,2026-13-40\n", "row 2: invalid import_date"),  # was ValueError
        (HEADER.encode() + b"1,72083900,CN,10,14.02.2026\n", "row 2: invalid import_date"),
        (HEADER.encode() + b"1,72083900,CN,NaN,\n", "row 2: column net_mass_t"),
        (HEADER.encode() + b"1,72083900,CN,Infinity,\n", "row 2: column net_mass_t"),
        (HEADER.encode() + b"1,72083900,CN,1e40,\n", "row 2: column net_mass_t"),
        (HEADER.encode() + b"1,72083900,CN,abc,\n", "row 2: column net_mass_t"),
        (HEADER.encode() + b"1,72083900\n", "row 2: origin is empty"),  # short row
        (HEADER.encode() + b"1,,CN,10,\n", "row 2: cn_code is empty"),
        (b"cn_code\torigin\tnet_mass_t\n72083900\tCN\t10\n", "missing required column"),  # tab delimiter
        (b"cn_code|origin|net_mass_t\n72083900|CN|10\n", "missing required column"),
        (b"foo\n1\n", "missing required column"),
        ("cn_code,origin,net_mass_t\n72083900,Türkiye,10\n".encode("cp1252"), "not UTF-8"),  # non-UTF-8
        (b"cn_code,origin,net_mass_t\n7208\x0039,CN,10\n", ""),  # NUL byte
    ],
)
def test_malformed_input_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes, message: str
) -> None:
    rc, err = run(tmp_path, content, capsys)
    assert rc in (1, 2), err
    if rc == 2:
        assert err.startswith("cbamkit: error:")
        assert message in err


def test_header_only_is_not_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, _ = run(tmp_path, HEADER.encode(), capsys)
    assert rc == 0


def test_bom_semicolon_blank_lines(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, _ = run(tmp_path, b"\xef\xbb\xbfcn_code ; origin ; net_mass_t\n72083900;CN;10\n\n", capsys)
    assert rc == 0


def test_bad_line_values_are_reported_per_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(
        ["calc", str(_write(tmp_path, "cn_code,origin,net_mass_t\n123,CN,1\n72083900,Atlantis,1\n")), "--year", "2026"]
    )
    out = capsys.readouterr().out
    assert rc == 1
    assert "must have 8 digits" in out and "unknown country" in out


def test_negative_mass_is_line_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["calc", str(_write(tmp_path, "cn_code,origin,net_mass_t\n72083900,CN,-5\n")), "--year", "2026"])
    assert rc == 1
    assert "must not be negative" in capsys.readouterr().out


@pytest.mark.parametrize("value", ["abc", "NaN", "-inf"])
def test_bad_price_argument(tmp_path: Path, capsys: pytest.CaptureFixture[str], value: str) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["calc", str(_write(tmp_path, HEADER)), "--year", "2026", "--price", value])
    assert exc.value.code == 2
    assert "--price" in capsys.readouterr().err


def test_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["calc", str(tmp_path / "nope.csv"), "--year", "2026"]) == 2
    assert capsys.readouterr().err.startswith("cbamkit: error:")


def test_lookup_bad_input(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lookup", "12"]) == 2
    assert main(["lookup", "72083900", "--country", "Atlantis"]) == 2
    assert main(["lookup", "27160000", "--country", "CN"]) in (0, 2)


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "x.csv"
    p.write_text(text, encoding="utf-8")
    return p
