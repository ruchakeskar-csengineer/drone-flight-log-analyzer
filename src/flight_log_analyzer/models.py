"""Shared data model: what the parsers produce and the detectors read (HOW.md 2.1).

Detectors never see file formats. A missing value is NaN, never 0, because a
fake 0 would look like a real reading.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

STATUS_RAN = "ran"
STATUS_SKIPPED = "skipped"
STATUS_ERROR = "error"

UNKNOWN_MODE = "unknown"

SEVERITY_LEVELS = ("low", "medium", "high")  # mildest first; config.toml picks which one a rule gives

# What the number means in both formats (HOW.md 2.2), not a tunable threshold.
FIX_TYPE_3D = 3


@dataclass(frozen=True)
class FlightMeta:
    """Facts about the log itself. ``warnings`` lists anything odd or left out.

    ``partial`` is True when the file was cut off or damaged.
    """

    source_format: str
    firmware: str
    hardware: str | None
    duration_s: float
    warnings: tuple[str, ...] = ()
    partial: bool = False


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
class VibrationSample:
    """One vibration reading of one IMU (accelerometer chip), as logged by ArduPilot.

    ``imu`` counts from 1. ``clip_count`` is a running total since power-on.
    """

    t_s: float
    t_raw_us: int
    imu: int
    vib_x: float
    vib_y: float
    vib_z: float
    clip_count: float


@dataclass(frozen=True)
class AccelSeries:
    """Raw accelerometer readings in m/s^2, for logs without vibration levels (PX4).

    Stored as columns, not one object per reading, because there are hundreds per
    second. ``clipped`` is 1 where a reading clipped, or None if the log does not say.
    """

    t_s: Sequence[float]
    x: Sequence[float]
    y: Sequence[float]
    z: Sequence[float]
    clipped: Sequence[int] | None = None
    start_us: int = 0  # raw log time of t_s = 0

    def raw_us(self, index: int) -> int:
        """Return the raw log time of one reading, in microseconds."""
        return self.start_us + round(self.t_s[index] * 1e6)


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
    vibration: tuple[VibrationSample, ...] = ()
    accel: AccelSeries | None = None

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
class LoggedValue:
    """Points to one reading in the log: which value, whose, when, and what we read.

    ``field`` is our own name, such as "gps.num_sats" (HOW.md 2.2). ``instance`` is the
    battery or IMU number, counted from 1. The cross-check looks the same reading up again.
    """

    field: str
    t_raw_us: int
    value: float
    instance: int = 1


@dataclass(frozen=True)
class Evidence:
    """One comparison that led to an event: ``measured`` ``comparison`` ``limit``.

    The detector records it from the same numbers it decided with, so the report
    shows the real reason and not a story made up afterwards.
    """

    what: str
    measured: float
    comparison: str  # "<", "<=", ">", ">="
    limit: float
    config_key: str  # where the limit is set, or "" if it is part of the rule itself
    t_s: float
    unit: str = ""
    logged: tuple[LoggedValue, ...] = ()  # empty when the value is computed from many readings
    how: str = ""  # how ``measured`` was worked out, if it is not simply one reading


@dataclass(frozen=True)
class SeverityReason:
    """Why an event got its severity, and the config.toml settings that decide it."""

    text: str
    config_keys: tuple[str, ...]


def worst_severity(levels: Iterable[str]) -> str:
    """Return the most serious of these severity levels."""
    return max(levels, key=SEVERITY_LEVELS.index)


@dataclass(frozen=True)
class Event:
    """One detected fault. ``details`` holds values specific to the detector.

    ``evidence`` and ``severity_reasons`` explain it: the comparisons that were true,
    with their limits from config.toml.
    """

    type: str
    start_s: float
    end_s: float
    duration_s: float
    severity: str
    lat_deg: float
    lon_deg: float
    flight_mode: str
    details: dict[str, Any] = field(default_factory=dict)
    evidence: tuple[Evidence, ...] = ()
    severity_reasons: tuple[SeverityReason, ...] = ()


@dataclass(frozen=True)
class DetectorResult:
    """What a detector returns. ``skipped`` means the check did NOT run, never "no faults".

    ``error`` means the detector itself failed (analysis.py); that is not a pass either.

    ``notes`` says what was left out of a check that did run. The report must show them.
    """

    detector: str
    status: str
    reason: str = ""
    events: tuple[Event, ...] = ()
    notes: tuple[str, ...] = ()
