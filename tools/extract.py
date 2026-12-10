"""Build the cbamkit data package from the official legal texts.

Reads the XHTML documents downloaded by tools/fetch_sources.py and writes the
CSV/JSON files in src/cbamkit/data/. Every record carries a citation
(act, annex, table, version date). Standard library only.

Usage:
    python tools/fetch_sources.py _sources
    python tools/extract.py _sources src/cbamkit/data [tests/vectors]

Not extracted on purpose: Annexes II and III of Implementing Regulation
(EU) 2025/2621 (grid emission factors, electricity default values). They are
IEA data under CC BY-NC-SA 4.0 per the disclaimer in the act, which is not
compatible with shipping them in an MIT-licensed package.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Country / territory names as printed in Annex I of Impl. Reg. 2025/2621 as
# replaced by Impl. Reg. 2026/1740 -> ISO 3166-1 alpha-2 code.
COUNTRY_CODES = {
    "Albania": "AL", "Algeria": "DZ", "Angola": "AO", "Argentina": "AR", "Armenia": "AM",
    "Australia": "AU", "Azerbaijan": "AZ", "Bahrain": "BH", "Bangladesh": "BD", "Belarus": "BY",
    "Benin": "BJ", "Bolivia": "BO", "Bosnia and Herzegovina": "BA", "Brazil": "BR", "Brunei": "BN",
    "Cambodia": "KH", "Cameroon": "CM", "Canada": "CA", "Chile": "CL", "China": "CN",
    "Colombia": "CO", "Congo": "CG", "Congo, Democratic Republic of": "CD", "Costa Rica": "CR",
    "Cuba": "CU", "Curaçao": "CW", "Dominican Republic": "DO", "Ecuador": "EC", "Egypt": "EG",
    "El Salvador": "SV", "Equatorial Guinea": "GQ", "Eritrea": "ER", "Eswatini": "SZ",
    "Ethiopia": "ET", "Gabon": "GA", "Georgia": "GE", "Ghana": "GH", "Guatemala": "GT",
    "Haiti": "HT", "Honduras": "HN", "Hong Kong": "HK", "India": "IN", "Indonesia": "ID",
    "Iran, Islamic Republic of": "IR", "Iraq": "IQ", "Israel": "IL", "Ivory Coast": "CI",
    "Jamaica": "JM", "Japan": "JP", "Jordan": "JO", "Kazakhstan": "KZ", "Kenya": "KE",
    "Korea, Republic of (South Korea)": "KR", "Kuwait": "KW", "Kyrgyzstan": "KG", "Laos": "LA",
    "Lebanon": "LB", "Liberia": "LR", "Libya": "LY", "Madagascar": "MG", "Malaysia": "MY",
    "Mali": "ML", "Mauritania": "MR", "Mauritius": "MU", "Mexico": "MX",
    "Moldova, Republic of": "MD", "Mongolia": "MN", "Montenegro": "ME", "Morocco": "MA",
    "Mozambique": "MZ", "Myanmar": "MM", "Namibia": "NA", "Nepal": "NP",
    "New Caledonia and dependencies": "NC", "New Zealand": "NZ", "Nicaragua": "NI",
    "Niger": "NE", "Nigeria": "NG",
    "North Korea (Democratic People’s Republic of Korea)": "KP",
    "North Macedonia": "MK", "Oman": "OM", "Pakistan": "PK", "Panama": "PA",
    "Papua New Guinea": "PG", "Paraguay": "PY", "Peru": "PE", "Philippines": "PH", "Qatar": "QA",
    "Russian Federation": "RU", "Rwanda": "RW", "Saudi Arabia": "SA", "Senegal": "SN",
    "Serbia": "RS", "Sierra Leone": "SL", "Singapore": "SG", "South Africa": "ZA",
    "Sri Lanka": "LK", "Sudan": "SD", "Suriname": "SR", "Syria": "SY", "Taiwan": "TW",
    "Tajikistan": "TJ", "Tanzania, United Republic of": "TZ", "Thailand": "TH", "Togo": "TG",
    "Trinidad and Tobago": "TT", "Tunisia": "TN", "Türkiye": "TR", "Turkmenistan": "TM",
    "Uganda": "UG", "Ukraine": "UA", "United Arab Emirates": "AE", "United Kingdom": "GB",
    "United States": "US", "Uruguay": "UY", "Uzbekistan": "UZ", "Venezuela": "VE",
    "Viet Nam": "VN", "Yemen": "YE", "Zambia": "ZM", "Zimbabwe": "ZW",
    "Other Countries and Territories": "OTHER",
}  # fmt: skip

ANNEX1_SECTORS = {
    "Cement": "cement",
    "Electricity": "electricity",
    "Fertilisers": "fertilisers",
    "Iron and steel": "iron_steel",
    "Aluminium": "aluminium",
    "Chemicals": "hydrogen",
    "Hydrogen": "hydrogen",
    "Iron & Steel": "iron_steel",
}


class DocParser(HTMLParser):
    """Flatten an OJ XHTML document into ('text', str) and ('table', rows) events."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[tuple[str, object]] = []
        self._tables: list[list[list[str]]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._text: list[str] = []

    def _flush_text(self) -> None:
        txt = norm(" ".join(self._text))
        if txt:
            self.events.append(("text", txt))
        self._text = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            if not self._tables:
                self._flush_text()
            self._tables.append([])
        elif tag == "tr" and self._tables:
            self._row = []
        elif tag in ("td", "th") and self._tables:
            self._cell = []
        elif tag in ("p", "div", "br") and not self._tables:
            self._flush_text()

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._tables:
            rows = self._tables.pop()
            if not self._tables:
                self.events.append(("table", rows))
            elif rows:
                # nested table: emit it on its own and merge its text into the enclosing cell
                self.events.append(("table", rows))
                flat = " ".join(" ".join(r) for r in rows)
                if self._cell is not None:
                    self._cell.append(" " + flat + " ")
        elif tag == "tr" and self._row is not None and self._tables:
            self._tables[-1].append(self._row)
            self._row = None
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(norm("".join(self._cell)))
            self._cell = None
        elif tag in ("p", "div") and not self._tables:
            self._flush_text()

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)
        elif not self._tables:
            self._text.append(data)


def norm(s: str) -> str:
    s = s.replace("\xa0", " ").replace(" ", " ")
    s = re.sub(r"[►◄]\s*M\d+|[►◄]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def parse(path: Path) -> list[tuple[str, object]]:
    p = DocParser()
    p.feed(path.read_text(encoding="utf-8"))
    p._flush_text()
    return p.events


def num(s: str) -> str | None:
    """Return a decimal string ('0.870') or None for '-', '–', 'N/A', ''."""
    s = s.strip()
    if s in ("", "-", "–", "—", "N/A", "n/a"):
        return None
    if not re.fullmatch(r"\d+(,\d+)?", s):
        raise ValueError(f"unexpected numeric cell: {s!r}")
    return s.replace(",", ".")


def cn_digits(s: str) -> str:
    d = re.sub(r"\s+", "", s)
    if not re.fullmatch(r"\d{2,10}", d):
        raise ValueError(f"unexpected CN code cell: {s!r}")
    return d


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    print(f"wrote {path} ({len(rows)} rows)")


# --------------------------------------------------------------------------- scope


CODE_RE = re.compile(r"(?:(ex)\s+)?(\d{2,4}(?: \d{1,2}){0,3})\s+[–-]\s+")


def extract_scope(events: list[tuple[str, object]]) -> list[dict[str, object]]:
    """Annex I (goods + GHG) and Annex II (direct-only goods) of Reg. 2023/956."""
    annex = None
    sector = None
    entries: dict[str, dict[str, object]] = {}
    direct_only: set[str] = set()
    for kind, val in events:
        if kind == "text":
            t = str(val)
            if t == "ANNEX I":
                annex = "I"
            elif t == "ANNEX II":
                annex = "II"
            elif t == "ANNEX III":
                break
            elif t in ANNEX1_SECTORS:
                sector = ANNEX1_SECTORS[t]
            continue
        if annex is None:
            continue
        rows = val  # type: ignore[assignment]
        for row in rows:  # type: ignore[union-attr]
            if len(row) < 2 or row[0] in ("CN code", ""):
                continue
            cell, ghg = row[0], row[1]
            if ghg in ANNEX1_SECTORS:
                continue
            main, _, excl = cell.partition("Except:")
            m = CODE_RE.search(main)
            if not m:
                raise ValueError(f"cannot parse Annex {annex} cell: {cell!r}")
            code = cn_digits(m.group(2))
            exclusions = [cn_digits(x.group(2)) for x in CODE_RE.finditer(excl)]
            if annex == "I":
                entries[code] = {
                    "cn": code,
                    "ex": bool(m.group(1)),
                    "description": norm(main[m.end() :]),
                    "sector": sector,
                    "ghg": ghg,
                    "exclusions": exclusions,
                    "source": "Reg. (EU) 2023/956 Annex I, point 1 table '"
                    + str(sector)
                    + "' (consolidated 2025-10-20)",
                }
            else:
                direct_only.add(code)
    for code, e in entries.items():
        e["direct_emissions_only"] = code in direct_only
    missing = direct_only - set(entries)
    if missing:
        raise ValueError(f"Annex II codes not in Annex I: {sorted(missing)}")
    return list(entries.values())


# ------------------------------------------------------------------ default values

DV_SRC = "Impl. Reg. (EU) 2025/2621 Annex I as replaced by Impl. Reg. (EU) 2026/1740 Annex I"
P_SRC = "Impl. Reg. (EU) 2025/2621 Annex IV as replaced by Impl. Reg. (EU) 2026/1740 Annex II"
SECTOR_ROWS = {"Cement", "Fertilisers", "Hydrogen", "Iron and steel", "Aluminium"}
SECTOR_KEY = {
    "Cement": "cement",
    "Fertilisers": "fertilisers",
    "Hydrogen": "hydrogen",
    "Iron and steel": "iron_steel",
    "Aluminium": "aluminium",
}


def _route(s: str) -> str:
    letters = re.findall(r"\(([A-L])\)", s)
    if s and not letters:
        raise ValueError(f"unexpected production route cell: {s!r}")
    return "".join(letters)


def extract_defaults(events: list[tuple[str, object]]) -> tuple[list[list[object]], list[list[object]]]:
    defaults: list[list[object]] = []
    precursors: list[list[object]] = []
    for kind, val in events:
        if kind != "table":
            continue
        rows: list[list[str]] = val  # type: ignore[assignment]
        if len(rows) >= 2 and len(rows[0]) == 1 and rows[1] and rows[1][0].startswith("Product CN"):
            name = rows[0][0]
            if name not in COUNTRY_CODES:
                raise ValueError(f"unknown country name in Annex I: {name!r}")
            iso = COUNTRY_CODES[name]
            sector = None
            for r in rows[2:]:
                if r[0] in SECTOR_ROWS and not any(r[1:]):
                    sector = SECTOR_KEY[r[0]]
                    continue
                if len(r) != 6:
                    raise ValueError(f"unexpected row width in {name}: {r}")
                if r[2] == "see below":
                    continue
                defaults.append(
                    [
                        iso,
                        name,
                        sector,
                        cn_digits(r[0]),
                        r[1],
                        num(r[2]),
                        num(r[3]),
                        num(r[4]),
                        _route(r[5]),
                        f"{DV_SRC}, table '{name}'",
                    ]
                )
        elif rows and rows[0] and rows[0][0].startswith("Product CN") and "Highest default value" in rows[0][2]:
            sector = None
            for r in rows[1:]:
                if r[0] in SECTOR_ROWS and not any(r[1:]):
                    sector = SECTOR_KEY[r[0]]
                    continue
                if r[2] == "see below":
                    continue
                precursors.append([sector, cn_digits(r[0]), r[1], num(r[2]), _route(r[3]), P_SRC])
    return defaults, precursors


def extract_original_markups(events: list[tuple[str, object]]) -> list[list[object]]:
    """Original 2025/2621 Annex I tables including the (since deleted) mark-up columns."""
    out: list[list[object]] = []
    for kind, val in events:
        if kind != "table":
            continue
        rows: list[list[str]] = val  # type: ignore[assignment]
        if len(rows) >= 2 and len(rows[0]) == 1 and rows[1] and rows[1][0].startswith("Product CN"):
            name = rows[0][0]
            for r in rows[2:]:
                if len(r) != 9 or not re.match(r"\d", r[0]) or r[2] == "see below":
                    continue
                try:
                    vals = [num(x) for x in r[4:8]]
                except ValueError:
                    continue
                if all(v is not None for v in vals):
                    out.append([name, cn_digits(r[0]), *vals])
    return out


# ---------------------------------------------------------------------- benchmarks

BM_SRC = "Impl. Reg. (EU) 2025/2620 Annex point 5.3"
BM_TOKEN = re.compile(r"(\d+,\d+)\s*((?:\([A-L]\))?)\s*((?:\([12]\))?)")


def _bm_cell(cell: str) -> list[tuple[str, str, str]]:
    """'1,288 (C) 0,424 (D)' -> [(value, route, period)], period '' = all years."""
    if not cell.strip():
        return []
    toks = BM_TOKEN.findall(cell)
    rebuilt = " ".join("".join(t) for t in toks)
    if re.sub(r"\s", "", rebuilt) != re.sub(r"\s", "", cell):
        raise ValueError(f"unparsed benchmark cell: {cell!r}")
    return [(v.replace(",", "."), r.strip("()"), p.strip("()")) for v, r, p in toks]


def extract_benchmarks(events: list[tuple[str, object]]) -> list[list[object]]:
    out: list[list[object]] = []
    for kind, val in events:
        if kind != "table":
            continue
        rows: list[list[str]] = val  # type: ignore[assignment]
        if len(rows) < 3 or len(rows[0]) != 4 or not rows[0][0].startswith("CN code"):
            continue
        sector = None
        for r in rows[1:]:
            if r[0] and not any(r[1:]):
                sector = {
                    "Cement": "cement",
                    "Hydrogen": "hydrogen",
                    "Fertilisers": "fertilisers",
                    "Iron & Steel": "iron_steel",
                    "Iron and steel": "iron_steel",
                    "Aluminium": "aluminium",
                }.get(r[0], r[0])
                continue
            if not re.match(r"\d", r[0]):
                continue
            code = cn_digits(r[0])
            for column, cell in (("A", r[2]), ("B", r[3])):
                for value, route, period in _bm_cell(cell):
                    years = {"": "2026-2030", "1": "2026-2027", "2": "2028-2030"}[period]
                    out.append([sector, code, r[1], column, route, years, value, f"{BM_SRC}, Column {column}"])
    return out


# ---------------------------------------------------------------------------- main


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4):
        print(__doc__)
        return 2
    src, dst = Path(argv[1]), Path(argv[2])
    vectors = Path(argv[3]) if len(argv) == 4 else None
    dst.mkdir(parents=True, exist_ok=True)
    meta = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
    for doc in meta["documents"]:
        got = sha256(src / f"{doc['celex']}.xhtml")
        if got != doc["sha256"]:
            raise SystemExit(f"{doc['celex']}: hash mismatch, refusing to extract")

    scope = extract_scope(parse(src / "02023R0956-20251020.xhtml"))
    with (dst / "cn_scope.json").open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(scope, indent=1, ensure_ascii=False) + "\n")
    print(f"wrote cn_scope.json ({len(scope)} entries)")

    defaults, precursors = extract_defaults(parse(src / "32026R1740.xhtml"))
    write_csv(
        dst / "default_values.csv",
        [
            "country_iso",
            "country_name",
            "sector",
            "cn_code",
            "description",
            "direct_tco2e_per_t",
            "indirect_tco2e_per_t",
            "total_tco2e_per_t",
            "production_route",
            "source",
        ],
        defaults,
    )
    write_csv(
        dst / "precursor_defaults_unknown_origin.csv",
        ["sector", "cn_code", "description", "highest_default_tco2e_per_t", "production_route", "source"],
        precursors,
    )
    bms = extract_benchmarks(parse(src / "32025R2620.xhtml"))
    write_csv(
        dst / "benchmarks.csv",
        [
            "sector",
            "cn_code",
            "description",
            "column",
            "production_route",
            "production_years",
            "bm_tco2e_per_t",
            "source",
        ],
        bms,
    )
    if vectors is not None:
        orig = extract_original_markups(parse(src / "32025R2621.xhtml"))
        totals = {(r[1], r[3]): r[7] for r in defaults}
        names = {v: k for k, v in COUNTRY_CODES.items()}
        rows = []
        for i, (name, cn, total, m26, m27, m28) in enumerate(orig):
            iso = COUNTRY_CODES.get(name)
            if iso and totals.get((names[iso], cn)) == total and i % 5 == 0:
                rows.append([iso, cn, total, m26, m27, m28])
        write_csv(
            vectors / "markup_crosscheck_2025_2621.csv",
            ["country_iso", "cn_code", "total", "with_markup_2026", "with_markup_2027", "with_markup_2028"],
            rows,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
