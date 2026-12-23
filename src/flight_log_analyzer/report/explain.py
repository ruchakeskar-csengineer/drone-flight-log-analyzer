"""Why each fault was flagged: the rule's comparisons, the limits from config.toml, and the readings.

This is rule-based explainability. There is no machine learning model to interpret:
the detector stores each comparison it made, and this module only puts it into words.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..models import Evidence
from ..parser import log_name
from .fault_list import FaultRow

_SYMBOLS = {"<": "is below", "<=": "is at most", ">": "is above", ">=": "is at least"}


@dataclass(frozen=True)
class Reason:
    """One comparison in words. ``limit`` names the config.toml setting, ``reading`` the place in the log."""

    comparison: str
    limit: str
    reading: str


def _number(value: float) -> str:
    """Up to 4 decimals, so that a value close to its limit does not look equal to it."""
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _explain(evidence: Evidence, source_format: str) -> Reason:
    unit = f" {evidence.unit}" if evidence.unit else ""
    limit = f"{_number(evidence.limit)}{unit}"
    readings = [f"{log_name(source_format, v)} = {_number(v.value)} at {v.t_raw_us} µs" for v in evidence.logged]
    where = "; ".join(text for text in (evidence.how, *readings) if text)
    return Reason(
        f"{evidence.what}: {_number(evidence.measured)}{unit} {_SYMBOLS[evidence.comparison]} {limit}",
        evidence.config_key or "part of the rule, not a setting",
        f"{evidence.t_s:.3f} s" + (f" ({where})" if where else ""),
    )


def explain_fault(row: FaultRow, source_format: str) -> list[Reason]:
    """Return the comparisons that got this fault flagged."""
    return [_explain(evidence, source_format) for evidence in row.event.evidence]


def explain_severity(row: FaultRow) -> str:
    """Say why the fault has its severity, and which settings decide that."""
    reasons: Sequence = row.event.severity_reasons
    if not reasons:
        return f"Severity {row.event.severity}."
    return (
        f"Severity {row.event.severity}, because "
        + " and ".join(f"{r.text} ({', '.join(r.config_keys)})" for r in reasons)
        + "."
    )
