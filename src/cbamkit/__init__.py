"""cbamkit: EU CBAM definitive-period calculations with legal data as versioned, cited code.

Not legal or tax advice.
"""

from __future__ import annotations

__version__ = "0.2.0"

from .calc import (
    CalcError,
    HoldingQuarter,
    HoldingReport,
    ImportLine,
    LineResult,
    Report,
    calculate,
    quarterly_holding,
)
from .dataset import DataError, data_version
from .inputs import read_lines

__all__ = [
    "CalcError",
    "DataError",
    "HoldingQuarter",
    "HoldingReport",
    "ImportLine",
    "LineResult",
    "Report",
    "__version__",
    "calculate",
    "data_version",
    "quarterly_holding",
    "read_lines",
]
