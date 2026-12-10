# Contributing

Thanks for helping. Legal data is the core of this project, so changes need a source.

- **Data changes** go through `tools/extract.py`, never by editing the CSV/JSON by hand. When a new act or
  correction is published, add it to `tools/sources.json` (CELEX, ELI, SHA-256), adapt the extractor, bump
  `data_version` in `src/cbamkit/data/parameters.json` and add an entry to `CHANGELOG.md`.
- **Every number needs a citation** (act, annex/article, table). Add a manual spot check in `tests/vectors/`
  for values you read yourself from the Official Journal.
- **Golden tests** in `tests/vectors/golden_calc.json` must be computed by hand, not by running cbamkit.
- Before a pull request:

  ```bash
  python -m venv .venv && .venv/bin/pip install -e ".[dev]"   # Windows: .venv\Scripts\pip
  ruff check . && ruff format --check . && pytest
  ```

Do not commit the downloaded legal documents, and do not commit IEA-licensed data (CC BY-NC-SA).
