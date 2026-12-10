"""cbamkit: EU CBAM definitive-period calculations with legal data as versioned, cited code.

Not legal or tax advice.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .calc import CalcError, ImportLine, LineResult, Report, calculate
from .dataset import DataError, data_version

__all__ = [
    "CalcError",
    "DataError",
    "ImportLine",
    "LineResult",
    "Report",
    "__version__",
    "calculate",
    "data_version",
]
