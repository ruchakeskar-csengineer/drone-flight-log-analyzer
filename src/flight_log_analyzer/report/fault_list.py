"""The fault list: every event from every check, in time order, in plain words."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from ..analysis import BATTERY, GPS, VIBRATION
from ..models import DetectorResult, Event

CHECK_NAMES = {GPS: "GPS dropout", BATTERY: "Battery sag", VIBRATION: "Vibration spike"}

_NOT_RECOVERED = "The log ended before it was over."


@dataclass(frozen=True)
class FaultRow:
    """One line of the fault list. ``number`` also marks the event on the timeline and map."""

    number: int
    check: str
    event: Event
    description: str

    @property
    def location(self) -> str:
        """Last known position as "lat, lon", or "unknown"."""
        if not is_usable_position(self.event.lat_deg, self.event.lon_deg):
            return "unknown"
        return f"{self.event.lat_deg:.6f}, {self.event.lon_deg:.6f}"


def is_usable_position(lat_deg: float, lon_deg: float) -> bool:
    """False for a missing or impossible position, and for exactly 0, 0 (an unset value)."""
    if not (math.isfinite(lat_deg) and math.isfinite(lon_deg)):
        return False
    return abs(lat_deg) <= 90 and abs(lon_deg) <= 180 and (lat_deg, lon_deg) != (0.0, 0.0)


def _describe_gps(details: dict) -> str:
    parts = []
    if details["reason"] in ("fix_type", "both"):
        parts.append("No 3D fix.")
    if details["reason"] in ("low_sats", "both"):
        parts.append(f"Too few satellites (lowest: {details['min_num_sats']:.0f}).")
    if not details["had_good_gps_before"]:
        parts.append("No good GPS before this, so it may be the normal start-up search.")
    return " ".join(parts)


def _describe_battery(details: dict) -> str:
    what = {
        "low_voltage": "low voltage",
        "sag_drop": "sudden voltage drop",
        "both": "sudden drop and low voltage",
    }[details["rule"]]
    text = f"Battery {details['battery_id']}: {what}. Lowest {details['min_cell_v']:.2f} V per cell"
    if not math.isnan(details["peak_current_a"]):
        text += f", peak current {details['peak_current_a']:.0f} A"
    return text + "."


def _describe_vibration(details: dict) -> str:
    parts = []
    if not math.isnan(details["peak_m_s2"]):
        parts.append(f"Peak {details['peak_m_s2']:.0f} m/s² on the {details['axis']} axis (IMU {details['imu']}).")
    if details["clip_count_delta"] > 0:
        parts.append(f"The sensor hit its limit (clipping), count {details['clip_count_delta']:.0f}.")
    if details["experimental"]:
        parts.append("Experimental check.")
    return " ".join(parts)


_DESCRIBE = {GPS: _describe_gps, BATTERY: _describe_battery, VIBRATION: _describe_vibration}


def fault_rows(results: Sequence[DetectorResult]) -> list[FaultRow]:
    """Collect the events of all checks, sorted by start time and numbered from 1."""
    events = sorted((e for r in results for e in r.events), key=lambda e: (e.start_s, e.type))
    rows = []
    for number, event in enumerate(events, start=1):
        text = _DESCRIBE[event.type](event.details)
        if not event.details["recovered"]:
            text += f" {_NOT_RECOVERED}"
        rows.append(FaultRow(number, CHECK_NAMES[event.type], event, text))
    return rows
