"""Shared data model: what the parsers produce and the detectors read (HOW.md 2.1).

Detectors never see file formats. A missing value is NaN, never 0, because a
fake 0 would look like a real reading. The vibration table is added together
with its detector.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

STATUS_RAN = "ran"
STATUS_SKIPPED = "skipped"

UNKNOWN_MODE = "unknown"

# What the number means in both formats (HOW.md 2.2), not a tunable threshold.
FIX_TYPE_3D = 3


@dataclass(frozen=True)
class FlightMeta:
    """Facts about the log itself. ``warnings`` lists anything odd or left out."""

    source_format: str
    firmware: str
    hardware: str | None
    duration_s: float
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class GpsSample:
    """One GPS reading. ``fix_type``: 3 = 3D fix, lower is worse (HOW.md 2.2)."""

    t_s: float
    t_raw_us: int
    fix_type: float
    num_sats: float
    lat_deg: float
    lon_deg: float
    alt_m: float
    hdop: float


@dataclass(frozen=True)
class BatterySample:
    """One reading of one battery. ``battery_id`` counts from 1 in both formats.

    ``cell_count`` is the number of cells in series if the log says so, else None.
    """

    t_s: float
    t_raw_us: int
    battery_id: int
    voltage_v: float
    current_a: float
    cell_count: int | None = None


@dataclass(frozen=True)
class ModeChange:
    """The flight mode that starts at ``t_s`` and lasts until the next change."""

    t_s: float
    mode_name: str


@dataclass(frozen=True)
class NormalizedFlight:
    """One flight in the same shape for both log formats. Rows are sorted by time."""

    meta: FlightMeta
    gps: tuple[GpsSample, ...] = ()
    modes: tuple[ModeChange, ...] = ()
    battery: tuple[BatterySample, ...] = ()

    def mode_at(self, t_s: float) -> str:
        """Return the flight mode active at ``t_s``, or "unknown" before the first one."""
        name = UNKNOWN_MODE
        for change in self.modes:
            if change.t_s > t_s:
                break
            name = change.mode_name
        return name

    def position_at(self, t_s: float) -> tuple[float, float]:
        """Return (lat, lon) of the last 3D fix at or before ``t_s``, or NaN for both."""
        position = (math.nan, math.nan)
        for sample in self.gps:
            if sample.t_s > t_s:
                break
            if sample.fix_type >= FIX_TYPE_3D:
                position = (sample.lat_deg, sample.lon_deg)
        return position


@dataclass(frozen=True)
class Event:
    """One detected fault. ``details`` holds values specific to the detector."""

    type: str
    start_s: float
    end_s: float
    duration_s: float
    severity: str
    lat_deg: float
    lon_deg: float
    flight_mode: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DetectorResult:
    """What a detector returns. ``skipped`` means the check did NOT run, never "no faults".

    ``notes`` says what was left out of a check that did run. The report must show them.
    """

    detector: str
    status: str
    reason: str = ""
    events: tuple[Event, ...] = ()
    notes: tuple[str, ...] = ()
