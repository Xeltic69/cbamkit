"""cbamkit: EU CBAM definitive-period calculations with legal data as versioned, cited code.

Not legal or tax advice.
"""

from __future__ import annotations

__version__ = "0.3.3"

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
from .inputs import attach_precursors, read_lines, read_precursors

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
    "quarterly_holding",
    "read_lines",
    "read_precursors",
]
