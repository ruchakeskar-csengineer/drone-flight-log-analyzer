"""Small helpers both readers use to build a NormalizedFlight."""

from __future__ import annotations

from collections.abc import Sequence

from ..models import (
    AccelSeries,
    BatterySample,
    FlightMeta,
    GpsSample,
    ModeChange,
    NormalizedFlight,
    VibrationSample,
)
from .common import LogSummary


def drop_repeated_modes(changes: Sequence[ModeChange]) -> tuple[ModeChange, ...]:
    """Sort by time and keep only rows where the mode really changes."""
    kept: list[ModeChange] = []
    for change in sorted(changes, key=lambda c: c.t_s):
        if not kept or kept[-1].mode_name != change.mode_name:
            kept.append(change)
    return tuple(kept)


def _time_warnings(times: Sequence[float], label: str, gap_warning_s: float) -> list[str]:
    """Describe out-of-order times and long gaps in one stream of readings."""
    warnings: list[str] = []
    disordered = sum(1 for a, b in zip(times, times[1:]) if b <= a)
    if disordered:
        warnings.append(
            f"{label}: {disordered} duplicate or backwards timestamp(s); rows were sorted by time."
        )
    ordered = sorted(times)
    for a, b in zip(ordered, ordered[1:]):
        if b - a > gap_warning_s:
            warnings.append(
                f"{label}: no messages from {a:.1f} s to {b:.1f} s ({b - a:.1f} s gap). "
                f"The {label} check cannot see faults inside a gap."
            )
    return warnings


def _sorted_accel(accel: AccelSeries | None) -> AccelSeries | None:
    """Return the readings in time order. Logs are nearly always in order already."""
    if accel is None or all(a <= b for a, b in zip(accel.t_s, accel.t_s[1:])):
        return accel
    order = sorted(range(len(accel.t_s)), key=accel.t_s.__getitem__)

    def pick(column: Sequence) -> list:
        return [column[i] for i in order]

    clipped = None if accel.clipped is None else pick(accel.clipped)
    return AccelSeries(pick(accel.t_s), pick(accel.x), pick(accel.y), pick(accel.z), clipped, accel.start_us)


def build_flight(
    summary: LogSummary,
    gps: Sequence[GpsSample],
    modes: Sequence[ModeChange],
    gap_warning_s: float,
    battery: Sequence[BatterySample] = (),
    vibration: Sequence[VibrationSample] = (),
    accel: AccelSeries | None = None,
) -> NormalizedFlight:
    """Sort the rows, note time problems as warnings (HOW.md section 4), and bundle them."""
    warnings = list(summary.warnings)
    warnings += _time_warnings([s.t_s for s in gps], "GPS", gap_warning_s)
    for battery_id in sorted({s.battery_id for s in battery}):
        times = [s.t_s for s in battery if s.battery_id == battery_id]
        warnings += _time_warnings(times, f"Battery {battery_id}", gap_warning_s)
    for imu in sorted({s.imu for s in vibration}):
        times = [s.t_s for s in vibration if s.imu == imu]
        warnings += _time_warnings(times, f"Vibration (IMU {imu})", gap_warning_s)
    if accel is not None:
        warnings += _time_warnings(accel.t_s, "Accelerometer", gap_warning_s)
    meta = FlightMeta(
        source_format=summary.source_format,
        firmware=summary.firmware,
        hardware=summary.hardware,
        duration_s=summary.duration_s,
        warnings=tuple(warnings),
        partial=summary.partial,
    )
    return NormalizedFlight(
        meta=meta,
        gps=tuple(sorted(gps, key=lambda s: s.t_s)),
        modes=drop_repeated_modes(modes),
        battery=tuple(sorted(battery, key=lambda s: (s.t_s, s.battery_id))),
        vibration=tuple(sorted(vibration, key=lambda s: (s.t_s, s.imu))),
        accel=_sorted_accel(accel),
    )
