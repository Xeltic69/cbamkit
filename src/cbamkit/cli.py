"""Command line interface: ``cbamkit calc imports.csv --year 2026``."""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import __version__
from . import dataset as ds
from .calc import CalcError, ImportLine, Report, calculate, markup, q2, q3

COLUMNS = {
    "line_id": "free text identifier",
    "cn_code": "8-digit CN code or 10-digit TARIC code (required)",
    "origin": "country of origin, ISO 3166 alpha-2 or name as printed in the act (required)",
    "net_mass_t": "net mass in tonnes (required)",
    "import_date": "YYYY-MM-DD, selects the quarterly certificate price in 2026",
    "actual_direct_see": "verified actual direct specific embedded emissions, tCO2e/t",
    "actual_indirect_see": "verified actual indirect specific embedded emissions, tCO2e/t",
    "actual_sefa": "specific embedded free allocation from the operator, tCO2e/t",
    "carbon_price_eff_eur_per_t": "certified effective carbon price paid, EUR per tonne of good",
    "default_carbon_price_eur_per_tco2e": "Commission default carbon price for the country, EUR/tCO2e",
    "production_route": "benchmark route letter(s) A-L overriding the default-table route",
}


MAX_ABS = Decimal(10) ** 12


def parse_decimal(v: str) -> Decimal:
    """Parse a finite decimal number of sane magnitude (decimal comma accepted)."""
    try:
        d = Decimal(v.strip().replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"not a number: {v!r}") from None
    if not d.is_finite() or abs(d) >= MAX_ABS:
        raise ValueError(f"not a finite number below 1e12: {v!r}")
    return d


def _arg_decimal(v: str) -> Decimal:
    try:
        return parse_decimal(v)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _cell(row: dict[str, str | None], key: str) -> str:
    v = row.get(key)
    return v.strip() if isinstance(v, str) else ""


def _dec(row: dict[str, str | None], key: str, n: int) -> Decimal | None:
    v = _cell(row, key)
    if not v:
        return None
    try:
        return parse_decimal(v)
    except ValueError:
        raise CalcError(f"row {n}: column {key} is not a finite number: {v!r}") from None


def _date(row: dict[str, str | None], n: int) -> date | None:
    v = _cell(row, "import_date")
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise CalcError(f"row {n}: invalid import_date {v!r} (expected YYYY-MM-DD)") from None


def read_lines(text: str) -> list[ImportLine]:
    """Parse import lines from CSV text (comma or semicolon separated).

    Raises CalcError with the row number for any malformed input.
    """
    text = text.lstrip("﻿")
    first = next((ln for ln in text.splitlines() if ln.strip()), None)
    if first is None:
        raise CalcError("input CSV is empty (expected a header row: cn_code,origin,net_mass_t,...)")
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(first, delimiters=",;")
    except csv.Error:
        dialect = csv.excel  # single column or unknown delimiter: report missing columns below
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    try:
        fields = [f.strip() for f in reader.fieldnames or []]
        reader.fieldnames = fields
        missing = {"cn_code", "origin", "net_mass_t"} - set(fields)
        if missing:
            raise CalcError(
                f"missing required column(s): {', '.join(sorted(missing))} "
                "(header must be comma- or semicolon-separated)"
            )
        out = []
        for n, row in enumerate(reader, 2):
            if not any(_cell(row, k) for k in fields):
                continue  # blank line
            for key in ("cn_code", "origin"):
                if not _cell(row, key):
                    raise CalcError(f"row {n}: {key} is empty")
            mass = _dec(row, "net_mass_t", n)
            if mass is None:
                raise CalcError(f"row {n}: net_mass_t is empty")
            out.append(_line(row, n, mass))
    except csv.Error as exc:
        raise CalcError(f"malformed CSV: {exc}") from None
    return out


def _line(row: dict[str, str | None], n: int, mass: Decimal) -> ImportLine:
    return ImportLine(
        line_id=_cell(row, "line_id") or str(n - 1),
        cn_code=_cell(row, "cn_code"),
        origin=_cell(row, "origin"),
        net_mass_t=mass,
        import_date=_date(row, n),
        actual_direct_see=_dec(row, "actual_direct_see", n),
        actual_indirect_see=_dec(row, "actual_indirect_see", n),
        actual_sefa=_dec(row, "actual_sefa", n),
        carbon_price_eff_eur_per_t=_dec(row, "carbon_price_eff_eur_per_t", n),
        default_carbon_price_eur_per_tco2e=_dec(row, "default_carbon_price_eur_per_tco2e", n),
        production_route=_cell(row, "production_route").upper() or None,
    )


def render_text(rep: Report, explain: bool = True) -> str:
    w = []
    w.append(f"cbamkit {__version__} | data version {rep.data_version} | year {rep.year}")
    w.append(rep.disclaimer)
    w.append("")
    for r in rep.lines:
        head = f"[{r.line_id}] CN {r.cn_code} from {r.origin}, {r.net_mass_t} t: {r.status}"
        if r.status == "ok":
            head += f" ({r.method}) -> {q3(r.certificates)} certificates, {q2(r.cost_eur)} EUR"
        w.append(head)
        if explain or r.status != "ok":
            w.extend("    " + s for s in r.steps)
    w.append("")
    w.extend("note: " + n for n in rep.notes)
    w.append("")
    w.append(f"total embedded emissions      {q3(rep.total_embedded_emissions)} tCO2e")
    w.append(f"total free allocation adj.    {q3(rep.total_free_allocation_adjustment)} tCO2e")
    w.append(f"total carbon price reduction  {q3(rep.total_carbon_price_reduction)} certificates")
    w.append(f"total certificates            {q3(rep.total_certificates)} (whole: {rep.total_certificates_whole})")
    w.append(f"estimated cost                {q2(rep.total_cost_eur)} EUR")
    if rep.de_minimis_exempt:
        w.append("de minimis: EXEMPT - no certificates due if the 50 t threshold is not exceeded during the year")
    return "\n".join(w) + "\n"


def render_csv(rep: Report) -> str:
    buf = io.StringIO()
    wr = csv.writer(buf, lineterminator="\n")
    wr.writerow(
        [
            "line_id", "cn_code", "origin", "net_mass_t", "status", "sector", "method", "see_tco2e_per_t",
            "embedded_tco2e", "faa_tco2e", "carbon_price_reduction", "certificates", "price_eur", "cost_eur",
            "data_version",
        ]
    )  # fmt: skip
    for r in rep.lines:
        wr.writerow(
            [
                r.line_id, r.cn_code, r.origin, r.net_mass_t, r.status, r.sector, r.method, q3(r.see),
                q3(r.embedded_emissions), q3(r.free_allocation_adjustment), q3(r.carbon_price_reduction),
                q3(r.certificates), r.certificate_price, q2(r.cost_eur), rep.data_version,
            ]
        )  # fmt: skip
    return buf.getvalue()


def cmd_calc(a: argparse.Namespace) -> int:
    try:
        raw = sys.stdin.buffer.read() if a.input == "-" else Path(a.input).read_bytes()
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CalcError("input is not UTF-8 encoded; save the CSV as UTF-8") from None
    rep = calculate(read_lines(text), a.year, price=a.price, ref_price=a.ref_price)
    if a.format == "json":
        out = json.dumps(rep.to_dict(), indent=2, ensure_ascii=False) + "\n"
    elif a.format == "csv":
        out = render_csv(rep)
    else:
        out = render_text(rep, explain=not a.brief)
    sys.stdout.write(out)
    return 1 if any(r.status == "error" for r in rep.lines) else 0


def cmd_lookup(a: argparse.Namespace) -> int:
    cn = ds.normalize_cn(a.cn)
    entry = ds.find_scope(cn)
    print(f"data version {ds.data_version()} - not legal advice")
    if entry is None:
        print(f"CN {cn}: not in Annex I of Reg. (EU) 2023/956")
        return 0
    print(f"CN {cn}: {entry.sector} - {entry.description}")
    print(f"  GHG: {entry.ghg}; direct emissions only: {entry.direct_emissions_only}  [{entry.source}]")
    if a.country:
        origin = ds.resolve_origin(a.country)
        dv, notes = ds.find_default(origin, cn)
        for n in notes:
            print("  note:", n)
        print(
            f"  default ({dv.country_name}, {dv.cn_code}): direct {dv.direct} indirect {dv.indirect} "
            f"total {dv.total} tCO2e/t, route '{dv.production_route}'  [{dv.source}]"
        )
        assert dv.total is not None
        for y in (2026, 2027, 2028):
            print(f"  with mark-up {y}: {q3(dv.total * (1 + markup(entry.sector, y)))} tCO2e/t")
        for y in (2026, 2028):
            try:
                bm, _ = ds.find_benchmark(cn, "B", dv.production_route, y)
                print(f"  CBAM benchmark column B ({y}): {bm.value} route '{bm.production_route}'  [{bm.source}]")
            except ds.DataError as exc:
                print(f"  CBAM benchmark ({y}): {exc}")
    return 0


def cmd_info(a: argparse.Namespace) -> int:
    p = ds.parameters()
    print(f"cbamkit {__version__}, data version {p['data_version']}")
    print(p["data_version_note"])
    for key in (
        "single_mass_threshold_t",
        "default_value_markup",
        "cbam_factor",
        "cross_sectoral_correction_factor",
        "certificate_price_eur_per_tco2e",
        "exempt_origins",
    ):
        print(f"- {key}: {p[key]['source']}")
    print(
        f"- default values: {sum(len(v) for v in ds.default_values().values())} records, "
        f"{len(ds.default_values())} tables"
    )
    print(f"- CBAM benchmarks: {sum(len(v) for v in ds.benchmarks().values())} records")
    print(f"- CN scope entries: {len(ds.scope_entries())}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="cbamkit",
        description="EU CBAM (Reg. (EU) 2023/956, definitive period) embedded emissions and certificate "
        "estimates with legal data as versioned, cited code. Not legal or tax advice.",
    )
    ap.add_argument("--version", action="version", version=f"cbamkit {__version__} (data {ds.data_version()})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser(
        "calc",
        help="estimate certificates and cost for a CSV of import lines",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="CSV columns:\n" + "\n".join(f"  {k:<36} {v}" for k, v in COLUMNS.items()),
    )
    c.add_argument("input", help="CSV file ('-' for stdin)")
    c.add_argument("--year", type=int, required=True, help="calendar year of import (2026-2030)")
    c.add_argument("--price", type=_arg_decimal, help="certificate price EUR/tCO2e for the cost (default: published)")
    c.add_argument("--ref-price", type=_arg_decimal, help="yearly reference price for carbon-price deductions")
    c.add_argument("--format", choices=("text", "json", "csv"), default="text")
    c.add_argument("--brief", action="store_true", help="text output without the per-step audit trail")
    c.set_defaults(func=cmd_calc)
    lk = sub.add_parser("lookup", help="show scope, default value and benchmark for a CN code")
    lk.add_argument("cn", help="CN or TARIC code")
    lk.add_argument("--country", help="origin (ISO alpha-2 or name)")
    lk.set_defaults(func=cmd_lookup)
    inf = sub.add_parser("info", help="show data version and legal sources")
    inf.set_defaults(func=cmd_info)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        rc: int = args.func(args)
    except (CalcError, ds.DataError, OSError) as exc:
        print(f"cbamkit: error: {exc}", file=sys.stderr)
        return 2
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
