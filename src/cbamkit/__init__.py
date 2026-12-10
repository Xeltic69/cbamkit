"""cbamkit: EU CBAM definitive-period calculations with legal data as versioned, cited code.

Not legal or tax advice.
"""

from __future__ import annotations

__version__ = "0.4.0"

from .calc import (
    CalcError,
    HoldingQuarter,
    HoldingReport,
    ImportLine,
    LineResult,
    Precursor,
    Report,
    calculate,
    quarterly_holding,
)
from .dataset import DataError, data_version
from .inputs import attach_precursors, lines_from_records, read_json, read_lines, read_precursors
from .schema import json_schema

__all__ = [
    "CalcError",
    "DataError",
    "HoldingQuarter",
    "HoldingReport",
    "ImportLine",
    "LineResult",
    "Precursor",
    "Report",
    "__version__",
    "attach_precursors",
    "calculate",
    "data_version",
    "json_schema",
    "lines_from_records",
    "quarterly_holding",
    "read_json",
    "read_lines",
    "read_precursors",
]
