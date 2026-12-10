# Changelog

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
