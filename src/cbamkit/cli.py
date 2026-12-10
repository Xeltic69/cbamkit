"""Command line interface: ``cbamkit calc imports.csv --year 2026``."""

from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import os
import sys
import unicodedata
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from . import __version__
from . import dataset as ds
from .calc import (
    CalcError,
    HoldingQuarter,
    HoldingReport,
    ImportLine,
    Report,
    calculate,
    markup,
    q2,
    q3,
    quarterly_holding,
)
from .inputs import (
    COLUMNS,
    PRECURSOR_COLUMNS,
    attach_precursors,
    looks_like_json,
    parse_decimal,
    read_json,
    read_lines,
    read_precursors,
)
from .schema import SCHEMAS, schema_text


def _arg_decimal(v: str) -> Decimal:
    try:
        return parse_decimal(v)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def clean(text: object) -> str:
    """Escape control and format characters (category C*) in text echoed from the input.

    A hostile CSV could otherwise put terminal escape sequences, bidi overrides or NUL into the text
    output (and csv.writer cannot write NUL at all).
    """
    s = str(text)
    if s.isprintable():
        return s
    return "".join(ch if ch == " " or not unicodedata.category(ch).startswith("C") else f"\\u{ord(ch):04x}" for ch in s)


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
    return "\n".join(clean(x) for x in w) + "\n"


def render_csv(rep: Report) -> str:
    buf = io.StringIO()
    wr = csv.writer(buf, lineterminator="\n")
    wr.writerow(
        [
            "line_id", "cn_code", "origin", "net_mass_t", "status", "sector", "method", "see_tco2e_per_t",
            "embedded_tco2e", "faa_tco2e", "carbon_price_reduction", "certificates", "price_eur", "cost_eur",
            "data_version", "precursor_see_tco2e_per_t",
        ]
    )  # fmt: skip
    for r in rep.lines:
        wr.writerow(
            [
                clean(r.line_id), clean(r.cn_code), clean(r.origin), clean(r.net_mass_t), r.status, r.sector, r.method,
                q3(r.see), q3(r.embedded_emissions), q3(r.free_allocation_adjustment), q3(r.carbon_price_reduction),
                q3(r.certificates), r.certificate_price, q2(r.cost_eur), rep.data_version, q3(r.precursor_see),
            ]
        )  # fmt: skip
    return buf.getvalue()


def _read_input(path: str) -> str:
    name = "stdin" if path == "-" else path
    if path != "-" and Path(path).is_dir():
        raise CalcError(f"cannot read {name}: is a directory, expected a CSV or JSON file")
    try:
        raw = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
    except OSError as exc:
        raise CalcError(f"cannot read {name}: {exc.strerror or exc}") from None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CalcError(f"{name} is not UTF-8 encoded (byte {exc.start}); save the file as UTF-8") from None


def _due_label(q: HoldingQuarter) -> str:
    if not q.due:
        return "no"
    return "H2" if q.due_scope == "hydrogen" else "yes"


def render_holding(rep: HoldingReport) -> str:
    w = [f"cbamkit {__version__} | data version {rep.data_version} | quarterly holding {rep.year} (Art. 22(2))"]
    w.append(rep.disclaimer)
    w.append("")
    w.append("quarter  end         lines  mass t        embedded tCO2e  FAA tCO2e   due  certificates to hold (whole)")
    for q in rep.quarters:
        w.append(
            f"{q.quarter:<8} {q.end.isoformat()}  {q.lines:>5}  {q3(q.net_mass_t):>12}  "
            f"{q3(q.embedded_emissions):>14}  {q3(q.free_allocation_adjustment):>10}  "
            f"{_due_label(q):<3}  {q3(q.required_certificates)} ({q.required_certificates_whole})"
        )
    if any(q.due_scope == "hydrogen" and q.due for q in rep.quarters):
        w.append("due 'H2': only the hydrogen lines are due (Art. 2a(4)); the figures of that row cover them only")
    if rep.skipped:
        w.append("")
        w.extend("skipped: " + s for s in rep.skipped)
    w.append("")
    w.extend("note: " + n for n in rep.notes)
    return "\n".join(clean(x) for x in w) + "\n"


def _load_lines(path: str, fmt: str) -> list[ImportLine]:
    """Read import lines as CSV or JSON; ``auto`` picks JSON for a ``.json`` name or text starting with [ or {."""
    text = _read_input(path)
    if fmt == "json" or (fmt == "auto" and (path.lower().endswith(".json") or looks_like_json(text))):
        return read_json(text)
    return read_lines(text)


def cmd_schema(a: argparse.Namespace) -> int:
    sys.stdout.write(schema_text(a.name))
    return 0


def cmd_holding(a: argparse.Namespace) -> int:
    rep = quarterly_holding(_load_lines(a.input, a.input_format), a.year)
    if a.format == "json":
        sys.stdout.write(json.dumps(rep.to_dict(), indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(render_holding(rep))
    return 0


def cmd_calc(a: argparse.Namespace) -> int:
    if a.precursors == "-" and a.input == "-":
        raise CalcError("only one of the input and --precursors can be read from stdin")
    lines = _load_lines(a.input, a.input_format)
    if a.precursors:
        lines = attach_precursors(lines, read_precursors(_read_input(a.precursors)))
    rep = calculate(lines, a.year, price=a.price, ref_price=a.ref_price)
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
    found = None
    if entry is not None and a.country is not None and entry.sector != "electricity":
        # resolve before printing anything, so a bad country gives only the error (exit 2)
        found = ds.find_default(ds.resolve_origin(a.country), cn)
    print(f"data version {ds.data_version()} - not legal advice")
    if entry is None:
        print(f"CN {cn}: not in Annex I of Reg. (EU) 2023/956")
        return 0
    print(f"CN {cn}: {entry.sector} - {entry.description}")
    print(f"  GHG: {entry.ghg}; direct emissions only: {entry.direct_emissions_only}  [{entry.source}]")
    if a.country is not None and entry.sector == "electricity":
        print(
            "  default values for electricity (Annex III of 2025/2621) are IEA data under CC BY-NC-SA and not "
            "shipped; use actual values"
        )
    elif found is not None:
        dv, notes = found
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


EXIT_CODES = """exit codes:
  0    success
  1    calc: at least one line has status "error" (see the output; totals exclude it)
  2    usage or input error (bad option, unreadable or malformed CSV or JSON, unsupported year); message on stderr
  3    internal error (a bug in cbamkit; please report it, CBAMKIT_DEBUG=1 shows the traceback)
  130  interrupted (Ctrl+C)
  141  output pipe closed early (e.g. '| head'); output stops quietly"""


INPUT_FORMATS = ("auto", "csv", "json")
INPUT_FORMAT_HELP = "input file format (default auto: JSON for a .json name or text starting with [ or {)"
JSON_INPUT = (
    'JSON input: a list of line objects (or {"lines": [...]}) with the CSV column names as keys; a line may\n'
    'nest "precursors": [{...}] with the precursor columns (without line_id). Unknown keys are an error.\n'
    "Schema: cbamkit schema input\n\n"
)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="cbamkit",
        epilog=EXIT_CODES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="EU CBAM (Reg. (EU) 2023/956, definitive period) embedded emissions and certificate "
        "estimates with legal data as versioned, cited code. Not legal or tax advice.",
    )
    ap.add_argument("--version", action="version", version=f"cbamkit {__version__} (data {ds.data_version()})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser(
        "calc",
        help="estimate certificates and cost for a CSV or JSON file of import lines",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="CSV columns:\n"
        + "\n".join(f"  {k:<36} {v}" for k, v in COLUMNS.items())
        + "\n\n--precursors CSV columns (complex goods with actual values; the good's actual_direct_see and"
        "\nactual_indirect_see are then the emissions of its own process, ae_g, without precursors):\n"
        + "\n".join(f"  {k:<36} {v}" for k, v in PRECURSOR_COLUMNS.items())
        + "\n\n"
        + JSON_INPUT
        + EXIT_CODES,
    )
    c.add_argument("input", help="CSV or JSON file ('-' for stdin)")
    c.add_argument("--year", type=int, required=True, help="calendar year of import (2026-2030)")
    c.add_argument("--price", type=_arg_decimal, help="certificate price EUR/tCO2e for the cost (default: published)")
    c.add_argument("--ref-price", type=_arg_decimal, help="yearly reference price for carbon-price deductions")
    c.add_argument(
        "--precursors",
        metavar="CSV",
        help="precursors of complex goods, linked by line_id (Annex IV point 3; 2025/2547 Equation 62)",
    )
    c.add_argument("--input-format", choices=INPUT_FORMATS, default="auto", help=INPUT_FORMAT_HELP)
    c.add_argument("--format", choices=("text", "json", "csv"), default="text")
    c.add_argument("--brief", action="store_true", help="text output without the per-step audit trail")
    c.set_defaults(func=cmd_calc)
    h = sub.add_parser(
        "holding",
        help="certificates to hold at each quarter end (Art. 22(2), from 2027) for a CSV of import lines",
        epilog="Uses the same CSV or JSON input as 'calc'; import_date (in the given year) is required on every line.",
    )
    h.add_argument("input", help="CSV or JSON file ('-' for stdin)")
    h.add_argument("--input-format", choices=INPUT_FORMATS, default="auto", help=INPUT_FORMAT_HELP)
    h.add_argument("--year", type=int, required=True, help="calendar year of import (2027-2030)")
    h.add_argument("--format", choices=("text", "json"), default="text")
    h.set_defaults(func=cmd_holding)
    lk = sub.add_parser("lookup", help="show scope, default value and benchmark for a CN code")
    lk.add_argument("cn", help="CN or TARIC code")
    lk.add_argument("--country", help="origin (ISO alpha-2 or name)")
    lk.set_defaults(func=cmd_lookup)
    inf = sub.add_parser("info", help="show data version and legal sources")
    inf.set_defaults(func=cmd_info)
    sc = sub.add_parser("schema", help="print a JSON Schema (draft 2020-12) of the JSON input or a JSON report")
    sc.add_argument("name", choices=SCHEMAS, help="input: JSON input; report: calc --format json; holding: holding")
    sc.set_defaults(func=cmd_schema)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        rc: int = args.func(args)
        sys.stdout.flush()
    except BrokenPipeError:
        # The reader went away (e.g. `cbamkit calc ... | head`). Point stdout at devnull so the
        # interpreter's final flush does not print a second error, then stop quietly.
        with contextlib.suppress(OSError, ValueError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141
    except KeyboardInterrupt:
        print("cbamkit: interrupted", file=sys.stderr)
        return 130
    except (CalcError, ds.DataError, OSError) as exc:
        print(f"cbamkit: error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        # Last resort: never show a bare traceback for hostile input, but keep it one switch away.
        if os.environ.get("CBAMKIT_DEBUG"):
            raise
        print(
            f"cbamkit: internal error: {type(exc).__name__}: {clean(exc)}\n"
            "this is a bug in cbamkit; please report it with the input that caused it at "
            "https://github.com/Xeltic69/cbamkit/issues (set CBAMKIT_DEBUG=1 for the traceback)",
            file=sys.stderr,
        )
        return 3
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
