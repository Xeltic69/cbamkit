# cbamkit

> **Not legal or tax advice.** cbamkit produces estimates. A wrong number in a CBAM declaration
> is a tax liability. Check every figure against the official acts, your accredited verifier and
> your competent authority. Every output prints the data version it was computed with.

cbamkit is a Python library and CLI for the definitive period (from 2026) of the EU Carbon
Border Adjustment Mechanism (CBAM), Regulation (EU) 2023/956 as amended by Regulation (EU) 2025/2083.
It ships the legal data as versioned, cited records: the CN scope from Annex I/II, the default values
from Implementing Regulation (EU) 2025/2621 as corrected by 2026/1740, and the CBAM benchmarks from
2025/2620. It turns a CSV of import lines into embedded emissions, free allocation adjustment,
carbon-price deductions, certificates and cost. Each step is explained in an audit trail that names
the article, annex or table it comes from. A reproducible pipeline (`tools/`) rebuilds all data from
the official documents, checked by SHA-256.

Status: **alpha** (v0.2.0). Data version `2026.12.10`.

## Why this exists / what exists already

- [ia-climateops/opencbam-core](https://github.com/ia-climateops/opencbam-core) is the closest
  open-source toolkit (validation + calculation). It is the open core of a commercial product.
- [vedacta/cbam-default-values](https://github.com/vedacta/cbam-default-values) is a data-only
  repository. It is built from the Commission's Excel file, which the Commission marks "for information only".
- Commercial tools (SAP, CarbonChain, Assent and others) and the Commission's Excel files are not
  open or embeddable.

cbamkit puts the legal data and the calculation together. Every number is traced to the
binding act: the Official Journal text, not the Excel file. The extraction runs from the
downloaded documents, and the test vectors can be reused by ports to other languages.

## Install

```bash
pip install git+https://github.com/Xeltic69/cbamkit
```

Python >= 3.10. There are no runtime dependencies.

## Quickstart (CLI)

```bash
cbamkit calc examples/importer_2026.csv --year 2026          # audit trail per line
cbamkit calc imports.csv --year 2026 --format json            # or csv; --brief for a short text report
cbamkit calc imports.csv --year 2027 --price 80 --ref-price 78
cbamkit holding imports.csv --year 2027                       # certificates to hold at each quarter end (Art. 22(2))
cbamkit lookup 72083900 --country CN                          # scope, default value, mark-ups, benchmark
cbamkit info                                                  # data version and legal sources
```

The input is a CSV with a header (comma or semicolon; a decimal comma is accepted):

| column | required | meaning |
|---|---|---|
| `cn_code` | yes | 8-digit CN code, or the 10-digit TARIC code where the default table splits a code (clinker, hydraulic cement, calcined clay) |
| `origin` | yes | ISO 3166 alpha-2 code, or the country name as printed in the act |
| `net_mass_t` | yes | net mass in tonnes |
| `line_id`, `import_date` | no | `import_date` (YYYY-MM-DD) selects the quarterly certificate price in 2026 |
| `actual_direct_see`, `actual_indirect_see` | no | verified actual specific embedded emissions, tCO2e/t. If absent, default values are used |
| `actual_sefa` | no | specific embedded free allocation from the operator, tCO2e/t |
| `carbon_price_eff_eur_per_t` | no | certified effective carbon price paid, EUR per tonne of good (actual emissions only) |
| `default_carbon_price_eur_per_tco2e` | no | Commission default carbon price for the country |
| `production_route` | no | benchmark route letter(s) A-L, overriding the route in the default table |

Excerpt of the audit trail:

```
[HRC-CN-01] CN 72083900 from CN, 420 t: ok (default) -> 911.379 certificates, 68681.52 EUR
    1 scope: CN 72083900 -> 'Iron and steel' (iron_steel, Carbon dioxide); direct emissions only (Annex II) [...]
    2 SEE: default total 3.187 tCO2e/t for China / 7208 x (1 + 0.10 mark-up 2026) = 3.506 tCO2e/t [Impl. Reg. (EU) 2025/2621 Annex I as replaced by Impl. Reg. (EU) 2026/1740 Annex I, table 'China']
    3 embedded emissions: 3.506 x 420 t = 1472.394 tCO2e
    4 FAA: SEFA = CBAM factor 0.975 x CSCF 1.00 x BM 1.370 (route C) = 1.336 tCO2e/t [2025/2620 Equation 6; ...Column B]
    4 FAA = SEFA x M = 561.015 tCO2e (Equation 1)
    6 certificates = 1472.394 - 561.015 - 0.000 = 911.379
    7 cost = 911.379 x 75.36 EUR (quarter of import (Art. 21(1a))) = 68681.52 EUR
```

## Library

```python
from decimal import Decimal
from cbamkit import ImportLine, calculate, quarterly_holding, read_lines

rep = calculate(
    [ImportLine(cn_code="72083900", origin="CN", net_mass_t=Decimal("420"))],
    year=2026,
)
line = rep.lines[0]
print(line.certificates, line.cost_eur, rep.data_version)
print("\n".join(line.steps))          # audit trail
rep.to_dict()                         # JSON-ready

lines = read_lines(open("imports.csv", encoding="utf-8-sig").read())   # same CSV parser as the CLI
hold = quarterly_holding(lines, 2027)                                  # needs import_date on every line
print([(q.quarter, q.required_certificates_whole) for q in hold.quarters])

from cbamkit import dataset
dataset.find_default("IN", "72071114")            # -> (DefaultValue, notes), with .source citation
dataset.find_benchmark("72083900", "B", "C", 2026)
dataset.find_scope("31021019")
```

## Calculation (what cbamkit does)

| step | rule | source |
|---|---|---|
| scope | CN code in Annex I (longest prefix, with the "except" lists); origin not in Annex III | Reg. 2023/956 Annex I, II, III |
| SEE (default) | `total` column x (1 + mark-up); mark-up 10 % (2026), 20 % (2027), 30 % (2028+) for cement, iron/steel, aluminium, hydrogen; 1 % for fertilisers. If the country is not listed or shows "-", the table "Other countries and territories" applies | 2025/2621 Annex I as replaced by 2026/1740 |
| SEE (actual) | direct + indirect; indirect dropped for Annex II goods (iron/steel, aluminium, hydrogen, electricity) | Reg. 2023/956 Art. 7(1) |
| free allocation adjustment | FAA = SEFA x M; with default values SEFA = CBAM factor x CSCF x BM (Column B, production route from the default table, period (1) 2026-27 / (2) 2028-30) | 2025/2620 Annex, Equations 1 and 6, point 5 |
| CBAM factor | 97.5 % 2026, 95 % 2027, 90 % 2028, 77.5 % 2029, 51.5 % 2030 | Dir. 2003/87/EC Art. 10a(1a) |
| CSCF | 100 % for 2026-2030 | Impl. Decision (EU) 2026/1862 |
| carbon price paid | actual: EFF_CP x Q / RefPrice; default: DCP x SEE x Q / RefPrice | 2026/2498 Art. 7(1), (2) |
| reference price | average of published certificate prices of the year, rounded to the cent (2026: Q1 75.36, Q2 75.28, Q3 82.32 -> 77.65) | 2026/2498 Art. 7(3) |
| certificate price for cost | 2026: quarterly price of the quarter of import; otherwise `--price` | Reg. 2023/956 Art. 21(1a) |
| quarterly holding (from 2027) | at each quarter end the account holds at least 50 % of the embedded emissions of all goods imported since 1 January, by default values **without** mark-up, after the free allocation adjustment. Cumulative table Q1-Q4 (`cbamkit holding`) | Reg. 2023/956 Art. 22(2)(a), Art. 31, Annex IV point 4.1 |
| de minimis | importer exempt if the cumulative net mass per year is 50 t or less (electricity and hydrogen are never exempt) | Art. 2a, Annex VII point 1 |

## Data package (`src/cbamkit/data/`)

| file | content | records |
|---|---|---|
| `cn_scope.json` | Annex I goods, GHG, Annex II "direct only" flag, exclusions | 42 |
| `default_values.csv` | default values per country (119 tables incl. "Other countries") and CN/TARIC code: direct, indirect, total, production route | 11 670 |
| `precursor_defaults_unknown_origin.csv` | Annex IV (precursors of unknown origin) | 260 |
| `benchmarks.csv` | CBAM benchmarks, Columns A and B, per route and production years | 2 465 |
| `parameters.json` | mark-ups, CBAM factor, CSCF, threshold, certificate prices, exempt origins, each cited | - |

Rebuild from the official documents:

```bash
python tools/fetch_sources.py _sources        # downloads from the EU Publications Office, verifies SHA-256
python tools/extract.py _sources src/cbamkit/data tests/vectors
git diff --stat                                # empty = reproduced byte for byte
```

## Supported legal versions

- [Regulation (EU) 2023/956, consolidated 2025-10-20](http://data.europa.eu/eli/reg/2023/956/2025-10-20) (includes [2025/2083](http://data.europa.eu/eli/reg/2025/2083/oj))
- [Implementing Regulation (EU) 2025/2621](http://data.europa.eu/eli/reg_impl/2025/2621/oj), default values, Annexes I and IV as replaced by [2026/1740](http://data.europa.eu/eli/reg_impl/2026/1740/oj) (applies retroactively from 2026-01-01)
- [Implementing Regulation (EU) 2025/2620](http://data.europa.eu/eli/reg_impl/2025/2620/oj), free allocation adjustment and CBAM benchmarks
- [Implementing Regulation (EU) 2026/2498](http://data.europa.eu/eli/reg_impl/2026/2498/oj), carbon price paid in a third country
- [Directive (EU) 2023/959](http://data.europa.eu/eli/dir/2023/959/oj), CBAM factor in Art. 10a(1a) of Directive 2003/87/EC
- Commission Implementing Decision (EU) 2026/1862, cross-sectoral correction factor 2026-2030
- Commission page [Price of CBAM certificates](https://taxation-customs.ec.europa.eu/carbon-border-adjustment-mechanism/price-cbam-certificates_en) (read 2026-12-10)

## Tested against

- **Spot checks:** 29 default values and 22 benchmarks were read by hand from the Official Journal text and are stored in `tests/vectors/spot_checks_*.csv`. The extracted data matches all of them.
- **Mark-up reproduction:** the original 2025/2621 printed default values including mark-ups. Recital 10 of 2026/1740 says these columns were deleted because of rounding inconsistencies. For 1 836 sampled rows (5 508 values) whose total is unchanged by 2026/1740, `total x (1 + mark-up)` rounded half-up reproduces 5 380 printed values exactly and 126 within 0.001. Two values differ: Angola, CN 2523 29 00, 2027 and 2028 (by 0.013 and 0.039). The original printed values look inconsistent here.
- **Golden examples:** 8 calculations computed by hand (`tests/vectors/golden_calc.json`): default and actual values, SEFA, both carbon price formulas, the 2028 benchmark period, the Annex II indirect rule, the "Other countries" fallback, plus scope, exemption and de minimis edge cases.
- **Quarterly holding:** the Q1 2027 figure for `examples/importer_2027.csv` (HRC from China 420 t, rebar from Turkey 300 t: 2 031.540 tCO2e embedded, 935.370 FAA, 548.085 certificates) was computed by hand from the values in the acts (`tests/vectors/golden_holding.json`). Art. 22(2) was read from the consolidated text of Regulation 2023/956 (pinned SHA-256 in `tools/sources.json`).
- **Real-world check:** a realistic importer file (`examples/importer_2026.csv`) with 16 lines covers hot-rolled coil, billets, coated sheet, rebar, aluminium, urea, MAP, ammonium nitrate, cement and clinker from CN, IN, TR, UA, KR, AE, EG, MA, VN and TW, plus one Norwegian line and one non-CBAM line. Result: 14 lines calculated, 1 exempt origin (NO), 1 out of scope. In total 9 717 t of CBAM goods, 17 449.421 tCO2e embedded, 7 886.849 tCO2e free allocation adjustment, 9 522.327 certificates (9 523 whole), about EUR 746 613. 5 lines were cross-checked by hand with a calculator against the values read from the acts and all matched: HRC-CN-01, SHEET-KR-05, UREA-EG-09, CEMENT-TR-12 and ALU-AE-06. See `examples/importer_2026_report.txt`.
- The Commission's calculation Excel files are "for information only" and were not used or redistributed. No Commission worked example with numbers for the definitive period was found.

## Assumptions and limitations

- **Reporting year = import year.** The production year of the good is assumed to equal the year of import. It selects the mark-up, the CBAM factor and the benchmark period.
- **Actual emissions without SEFA:** if actual SEE is given without `actual_sefa`, the default benchmark (Column B) is used as an approximation. The audit trail flags this as an ASSUMPTION. A real declaration needs the SEFA from Annex point 3 of 2025/2620, including precursors.
- **Benchmark route:** the route comes from the default-value table of the origin (or `production_route`). If several benchmarks apply, the highest is used, as point 5.1 requires for alloy grades. If no benchmark matches the route, the highest value is used and flagged.
- **Certificates per line are not allowed to go below zero.** Rounding to whole certificates (ceiling of the total) is an estimate. Intermediate values are not rounded; the registry's rounding rules were not verified.
- **Electricity:** default values (Annex III of 2025/2621) and grid emission factors (Annex II) are IEA data under CC BY-NC-SA 4.0 according to the act's disclaimer. They are not shipped. Electricity lines need actual values.
- **De minimis:** if a file contains hydrogen or electricity lines, the file is never treated as exempt.
- **Years:** 2026-2030 are supported (benchmarks and CSCF). Certificate prices are only known for Q1-Q3 2026. For other years, give `--price` and `--ref-price`.
- **Quarterly holding (`holding`):** only the default-value basis of Art. 22(2)(a) is computed. The alternative of point (b), last year's surrendered certificates for the same CN code and origin, is not. Carbon price deductions and actual values are not used, because the Article does not mention them. The delay of Art. 22(2a) after the 50 t threshold is first exceeded is not applied. Lines without an `import_date` in the year, electricity lines, out-of-scope lines and exempt origins are listed as skipped. Each line is floored at zero, like in `calc`.
- **Not covered:** complex-good precursor calculation, indirect actual emissions via PPAs, downstream goods (proposal COM(2025) 989), registry XML.
- Default values must be revised by December 2027 (2025/2621 recital 11). Check `cbamkit info` for the data version.

## License

MIT, see `LICENSE`. EU legal texts are reused under the Commission's reuse policy (Decision 2011/833/EU). The data was extracted from them, and all records cite the source act.
