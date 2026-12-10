# Changelog

## 0.4.0 - 2026-12-10

Integrations: JSON input and published JSON Schemas. The legal data and all figures are unchanged
(data version `2026.12.10`).

- `cbamkit calc` and `cbamkit holding` read JSON: a list of line objects (or `{"lines": [...]}`) with the CSV
  column names as keys; a complex good nests its `precursors`. `--input-format auto|csv|json` (default `auto`:
  JSON for a `.json` name or text starting with `[` or `{`, also on stdin). Numbers are exact decimals (JSON numbers
  or strings). `NaN`/`Infinity`, a repeated key, an unknown key (e.g. a misspelt `actual_direct_SEE` that would
  fall back to default values), a boolean as a number and deep nesting are errors naming the line (exit 2).
- Library: `read_json(text)` and `lines_from_records(records)` for any mappings with the CSV column names (e.g.
  `DataFrame.to_dict("records")`: NaN = empty, floats via `repr`, `datetime.date` for `import_date`, `Precursor`
  objects or mappings for `precursors`).
- JSON Schemas (draft 2020-12) for the JSON input and the JSON reports of `calc` and `holding`, shipped in the
  package (`src/cbamkit/schemas/`), printed by `cbamkit schema input|report|holding` and returned by
  `json_schema(name)`. The report schemas forbid unknown fields; a test keeps them in step with the result classes.
- `attach_precursors` rejects a line that already carries precursors (nested in JSON and in `--precursors`).
- Library input with a non-string `line_id` is a line error; before, an int was passed through into the report.
  An error line from wrong-typed library input now reports `net_mass_t` 0 and empty `cn_code`/`origin` instead of
  echoing the wrong-typed object, so `Report.to_dict()` always matches the schema (the error step names the value).
- Examples `importer_2026.json` and `complex_goods_2026.json`; CI runs them. Tests: 250 -> 303 (`tests/test_json_io.py`).

## 0.3.3 - 2026-12-10

Robustness: input that was misread without a word is now an error, and the CLI never ends in a bare traceback.
The legal data is unchanged (data version `2026.12.10`).

- A CSV row with more non-empty cells than the header is an error (`input CSV row 2: 4 cells but the header has 3
  columns (surplus: '5')`). Before, the surplus cells were dropped: an unquoted decimal comma such as `1,5` in a
  comma-separated file was read as 1 t. The message suggests quoting the value or using `;`. Empty trailing cells are
  still accepted. Applies to the import and the precursor CSV.
- `production_route` (good and precursor, CSV and library) must be route letters A-L; case and spaces are ignored
  (`" c "` = `C`). Any other text (`ZZZ`, `C,F`, a fullwidth letter) is a line error. Before, it matched no benchmark
  and fell back to the highest one with only an ASSUMPTION note; a lower-case route from the library did the same.
- CLI: an unexpected exception gives exit code 3 and one `cbamkit: internal error:` line with a link to the issue
  tracker instead of a traceback; `CBAMKIT_DEBUG=1` re-raises it. Listed in `--help` and the README.
- CLI: a directory as input file says `is a directory` (Windows said `Permission denied`).
- `cbamkit lookup --country` with an empty or unknown country prints only the error (exit 2). Before, an empty
  country was ignored, and an unknown one printed the scope lines to stdout before the error.
- `attach_precursors` counts line IDs once (linear instead of quadratic in the number of lines).
- Tests: 221 -> 250 (`tests/test_robustness_input.py`). A long fuzz run (`HYPOTHESIS_PROFILE=fuzz`, 5 000 examples
  per test, 37 tests) passed except for a defect in the lookup fuzz test itself (a country value starting with `--`
  was parsed as an option); the test now passes `--country=<value>` and also checks that exit 2 prints nothing.

## 0.3.2 - 2026-12-10

Fixes from a review of 0.3.1. The legal data is unchanged (data version `2026.12.10`).

- `cbamkit holding`: with hydrogen in the file, only the hydrogen lines are due while the other goods stay at or
  below the 50 t threshold (Reg. (EU) 2023/956 Art. 2a(1) and (4)). Before, the exempt goods were counted too
  (30 t steel + 1 t hydrogen gave 31 t and 39.185 certificates in Q4). Such quarters show `due = H2`; the new field
  `HoldingQuarter.due_scope` is `"hydrogen"` or `"all"`.
- Complex goods: the Annex II rule now follows the good (Art. 7(1)): for hydrogen, iron/steel or aluminium goods
  the indirect emissions of every precursor are dropped. An electricity line with precursors is an error.
- A precursor `production_route` that differs from the route of the country default value used for its SEE is
  flagged with a WARNING in the audit trail (2025/2620 Annex point 3.3 method (2)).
- CSV number errors name the file (`input CSV row n: ...` / `precursor CSV row n: ...`).
- `--format csv` no longer crashes on a NUL character in an invalid library `net_mass_t` (found by the fuzz test).
- Robustness (property-based fuzz tests with Hypothesis, `tests/test_robustness.py`): wrong-typed `ImportLine`
  fields give a per-line error; amounts at or above 1e12 are rejected; rounding of very large products no longer
  raises; control characters from the input are escaped in text and CSV output; CN codes with non-ASCII digits are
  rejected; duplicate CSV columns are an error; unreadable input files and a closed output pipe (exit 141) are
  handled; `holding` accepts a `datetime` import date.
- README: the complex-goods check uses five benchmarks (7208 39 00 Column B route C 1.370 was missing from the list);
  the missing precursor relevance check (2025/2547 Annex II) is listed under limitations.

## 0.3.1 - 2026-12-10

Fixes from a review of 0.3.0. The legal data is unchanged (data version `2026.12.10`).

- Negative precursor values (`actual_direct_see`, `actual_indirect_see`, `actual_sefa`) are rejected, in the
  precursor CSV and in the library, like a negative `specific_mass`. Before, they were used as given and could
  cancel other precursors and the good's own emissions inside the same line.
- `cbamkit holding`: hydrogen in the file no longer makes every quarter due. The obligation now applies from the
  end of the quarter of the first hydrogen import (or earlier if the 50 t threshold is exceeded earlier, as before).
  Documented as an ASSUMPTION in the README.
- A precursor's `actual_indirect_see` given without `actual_direct_see` is noted in the audit trail as not used
  (the default total already covers indirect emissions).
- Bad `Precursor` values in the library (NaN, Infinity, float, `origin=None`) give a per-line error instead of
  aborting `calculate()` for every line.
- `cbamkit calc - --precursors -` is rejected before stdin is read, with the right message.
- Precursor origins accept English Member State names (`Germany`, `Greece`, `the Netherlands`, ...) as Union
  origins; `XI` is flagged in the audit trail as not treated as a Union origin.
- `--format csv` has a new last column `precursor_see_tco2e_per_t` (existing columns keep their position).

## 0.3.0 - 2026-12-10

New: complex goods with precursors, and the timing rule of Art. 22(2a) for the quarterly holding obligation.
The legal data is unchanged (data version `2026.12.10`).

- `cbamkit calc goods.csv --year 2026 --precursors precursors.csv`, and `Precursor` / `ImportLine(precursors=...)` in
  the library: specific embedded emissions of a complex good as `ae_g + sum(m_i x SEE_i)` (Reg. (EU) 2023/956
  Annex IV point 3; Impl. Reg. (EU) 2025/2547 Annex III point B, Equation 62) and its SEFA as
  `CBAM x CSCF x BM*(Column A) + sum(m_i x SEFA_i)` (Impl. Reg. (EU) 2025/2620 Annex, Equations 2 and 4).
  Precursors take actual values or the country default with the mark-up (2025/2621 Art. 1(2)); a precursor of
  unknown country of production uses the Annex IV "highest default" that was shipped since 0.1.0 but not used
  (Art. 1(5)); a precursor from the Union or an Annex III origin counts as zero. Indirect emissions of a precursor
  count unless the precursor is an Annex II good (2025/2547 Annex II point 3.1). Each precursor is explained in the
  audit trail. JSON output has a new `precursor_see` field.
- New public API: `Precursor`, `read_precursors`, `attach_precursors`, `dataset.find_precursor_default`.
- `cbamkit holding` applies Art. 22(2a): a quarter is due only from the end of the quarter after the one in which
  the 50 t threshold is first exceeded. New `due` column and `HoldingQuarter.due`, `HoldingReport.threshold_exceeded_quarter`.
  Before, every quarter was shown as due.
- New examples `examples/complex_goods_2026*.csv` with report; CI runs them.
- Tests: 3 hand-computed complex goods (`tests/vectors/golden_complex.json`), precursor rules and input errors,
  threshold timing (exceeded in Q1, Q3, Q4, exactly 50 t, hydrogen).

## 0.2.0 - 2026-12-10

New: quarterly holding obligation. The legal data is unchanged (data version `2026.12.10`).

- `cbamkit holding imports.csv --year 2027` and `quarterly_holding(lines, year)`: certificates to hold at the end of
  each quarter, cumulative, from 2027 (Reg. (EU) 2023/956 Art. 22(2)(a): 50 % of the embedded emissions of goods imported
  since 1 January, default values without mark-up, after the free allocation adjustment). Text and JSON output.
  Skipped lines are listed with the reason. Point (b) of the Article and Art. 22(2a) are documented as not covered.
- `read_lines` (the CSV parser of the CLI) is now public API: `from cbamkit import read_lines`. It lives in
  `cbamkit.inputs`; `cbamkit.cli.read_lines` still works.
- New example `examples/importer_2027.csv` with import dates; CI runs `holding` on it.
- Tests: golden vector for Q1 2027 computed by hand, quarter boundaries, skipped lines, year range, CLI.

## 0.1.1 - 2026-12-10

Bug fixes. The CLI now rejects malformed input with a clean error and exit code 2 instead of a traceback.
The legal data is unchanged (data version `2026.12.10`).

- An empty or whitespace-only CSV crashed with `IndexError`. It now reports "input CSV is empty".
- An invalid `import_date` (e.g. `2026-13-40`) crashed with `ValueError`. It now reports "row N: invalid import_date".
- Sweep of other malformed input:
  - Non-UTF-8 files.
  - Unknown delimiters such as tab or `|`; these are now reported as missing columns.
  - Short rows and empty `cn_code`/`origin`.
  - NaN, Infinity and out-of-range numbers.
  - Malformed CSV.
  - Invalid `--price`/`--ref-price` values.
  - Header names with surrounding spaces and blank lines are accepted.
- Added 24 regression tests (`tests/test_cli_malformed.py`).

## 0.1.0 - 2026-12-10

First alpha release. Data version `2026.12.10`.

- Data package with a citation on every record: CN scope (Reg. 2023/956 Annex I/II, consolidated 2025-10-20),
  default values for 119 country tables (Impl. Reg. 2025/2621 Annex I as replaced by 2026/1740), Annex IV
  precursor defaults, CBAM benchmarks (Impl. Reg. 2025/2620), mark-ups, CBAM factor, CSCF (Decision 2026/1862),
  2026 certificate prices, 50 t threshold, Annex III exempt origins.
- Reproducible pipeline: `tools/fetch_sources.py` (SHA-256 pinned) and `tools/extract.py`.
- Calculation API and `cbamkit` CLI (`calc`, `lookup`, `info`): embedded emissions (actual or default with mark-up),
  free allocation adjustment, carbon price deductions (2026/2498 Art. 7), certificates, cost, de minimis check,
  per-step audit trail; text, JSON and CSV output.
- Test vectors: manual spot checks, mark-up reproduction against the original 2025/2621 columns, hand-computed golden cases.
