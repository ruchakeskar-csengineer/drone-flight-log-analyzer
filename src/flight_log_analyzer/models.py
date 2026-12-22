"""Shared data model: what the parsers produce and the detectors read (HOW.md 2.1).

Detectors never see file formats. A missing value is NaN, never 0, because a
fake 0 would look like a real reading. The battery and vibration tables are
added together with their detectors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

STATUS_RAN = "ran"
STATUS_SKIPPED = "skipped"

UNKNOWN_MODE = "unknown"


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

    def mode_at(self, t_s: float) -> str:
        """Return the flight mode active at ``t_s``, or "unknown" before the first one."""
        name = UNKNOWN_MODE
        for change in self.modes:
            if change.t_s > t_s:
                break
            name = change.mode_name
        return name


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
    """What a detector returns. ``skipped`` means the check did NOT run, never "no faults"."""

    detector: str
    status: str
    reason: str = ""
    events: tuple[Event, ...] = ()
