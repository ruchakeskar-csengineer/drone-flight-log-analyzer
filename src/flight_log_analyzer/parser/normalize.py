"""Small helpers both readers use to build a NormalizedFlight."""

from __future__ import annotations

from collections.abc import Sequence

from ..models import BatterySample, FlightMeta, GpsSample, ModeChange, NormalizedFlight
from .common import LogSummary


def drop_repeated_modes(changes: Sequence[ModeChange]) -> tuple[ModeChange, ...]:
    """Sort by time and keep only rows where the mode really changes."""
    kept: list[ModeChange] = []
    for change in sorted(changes, key=lambda c: c.t_s):
        if not kept or kept[-1].mode_name != change.mode_name:
            kept.append(change)
    return tuple(kept)


def _time_warnings(rows: Sequence[GpsSample | BatterySample], label: str, gap_warning_s: float) -> list[str]:
    """Describe out-of-order times and long gaps in one stream of readings."""
    warnings: list[str] = []
    disordered = sum(1 for a, b in zip(rows, rows[1:]) if b.t_s <= a.t_s)
    if disordered:
        warnings.append(
            f"{label}: {disordered} duplicate or backwards timestamp(s); rows were sorted by time."
        )
    ordered = sorted(rows, key=lambda s: s.t_s)
    for a, b in zip(ordered, ordered[1:]):
        if b.t_s - a.t_s > gap_warning_s:
            warnings.append(
                f"{label}: no messages from {a.t_s:.1f} s to {b.t_s:.1f} s ({b.t_s - a.t_s:.1f} s gap). "
                f"The {label} check cannot see faults inside a gap."
            )
    return warnings


def build_flight(
    summary: LogSummary,
    gps: Sequence[GpsSample],
    modes: Sequence[ModeChange],
    gap_warning_s: float,
    battery: Sequence[BatterySample] = (),
) -> NormalizedFlight:
    """Sort the rows, note time problems as warnings (HOW.md section 4), and bundle them."""
    warnings = list(summary.warnings)
    warnings += _time_warnings(gps, "GPS", gap_warning_s)
    for battery_id in sorted({s.battery_id for s in battery}):
        rows = [s for s in battery if s.battery_id == battery_id]
        warnings += _time_warnings(rows, f"Battery {battery_id}", gap_warning_s)
    meta = FlightMeta(
        source_format=summary.source_format,
        firmware=summary.firmware,
        hardware=summary.hardware,
        duration_s=summary.duration_s,
        warnings=tuple(warnings),
    )
    return NormalizedFlight(
        meta=meta,
        gps=tuple(sorted(gps, key=lambda s: s.t_s)),
        modes=drop_repeated_modes(modes),
        battery=tuple(sorted(battery, key=lambda s: (s.t_s, s.battery_id))),
    )
