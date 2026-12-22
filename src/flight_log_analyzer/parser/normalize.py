"""Small helpers both readers use to build a NormalizedFlight."""

from __future__ import annotations

from collections.abc import Sequence

from ..models import FlightMeta, GpsSample, ModeChange, NormalizedFlight
from .common import LogSummary


def drop_repeated_modes(changes: Sequence[ModeChange]) -> tuple[ModeChange, ...]:
    """Sort by time and keep only rows where the mode really changes."""
    kept: list[ModeChange] = []
    for change in sorted(changes, key=lambda c: c.t_s):
        if not kept or kept[-1].mode_name != change.mode_name:
            kept.append(change)
    return tuple(kept)


def build_flight(
    summary: LogSummary,
    gps: Sequence[GpsSample],
    modes: Sequence[ModeChange],
    gap_warning_s: float,
) -> NormalizedFlight:
    """Sort the rows, note time problems as warnings (HOW.md section 4), and bundle them."""
    warnings = list(summary.warnings)
    steps = [b.t_s - a.t_s for a, b in zip(gps, gps[1:])]
    disordered = sum(1 for step in steps if step <= 0)
    if disordered:
        warnings.append(f"GPS: {disordered} duplicate or backwards timestamp(s); rows were sorted by time.")
    ordered = tuple(sorted(gps, key=lambda s: s.t_s))
    for a, b in zip(ordered, ordered[1:]):
        if b.t_s - a.t_s > gap_warning_s:
            warnings.append(
                f"GPS: no messages from {a.t_s:.1f} s to {b.t_s:.1f} s ({b.t_s - a.t_s:.1f} s gap). "
                "The GPS check cannot see faults inside a gap."
            )
    meta = FlightMeta(
        source_format=summary.source_format,
        firmware=summary.firmware,
        hardware=summary.hardware,
        duration_s=summary.duration_s,
        warnings=tuple(warnings),
    )
    return NormalizedFlight(meta=meta, gps=ordered, modes=drop_repeated_modes(modes))
