"""Published JSON Schemas (draft 2020-12) for the JSON input and the JSON reports.

``input``: the JSON input of ``cbamkit calc`` / ``holding`` (:func:`cbamkit.read_json`).
``report``: ``cbamkit calc --format json`` (``Report.to_dict()``).
``holding``: ``cbamkit holding --format json`` (``HoldingReport.to_dict()``).
"""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

SCHEMAS = ("input", "report", "holding")


def schema_text(name: str) -> str:
    """The schema file ``<name>.schema.json`` as text."""
    if name not in SCHEMAS:
        raise ValueError(f"unknown schema {name!r}; choose one of: {', '.join(SCHEMAS)}")
    return resources.files("cbamkit.schemas").joinpath(f"{name}.schema.json").read_text(encoding="utf-8")


def json_schema(name: str) -> dict[str, Any]:
    """The schema ``name`` (one of ``SCHEMAS``) as a dict, e.g. for ``jsonschema.validate(report, schema)``."""
    out: dict[str, Any] = json.loads(schema_text(name))
    return out
