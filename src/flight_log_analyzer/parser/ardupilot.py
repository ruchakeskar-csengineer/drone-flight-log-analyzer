"""Read ArduPilot DataFlash (.bin) logs with pymavlink.

pymavlink's ``DFReader_binary`` (pymavlink/DFReader.py) walks the file one
message at a time. Each message has a ``TimeUS`` field: microseconds since the
flight controller booted. While reading, the reader also decodes the flight
mode name from MODE messages into its ``flightmode`` attribute.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from pymavlink import mavutil
from pymavlink.DFReader import DFReader_binary

from ..models import BatterySample, GpsSample, ModeChange, NormalizedFlight, VibrationSample
from .common import FORMAT_ARDUPILOT, LogSummary, MessageSummary
from .normalize import build_flight

# Messages the detectors need (ROADMAP M1, HOW.md 2.2).
DETECTOR_MESSAGES: tuple[str, ...] = ("GPS", "BAT", "VIBE", "MODE")

# ArduPilot announces its firmware in a text (MSG) message, for example
# "ArduPlane V3.8.2-dev (8178ab40)". Seen in the M1 sample; other prefixes to verify.
_FIRMWARE_PREFIXES = ("Ardu", "Rover", "Blimp", "AntennaTracker")


def read_messages(path: Path | str, types: tuple[str, ...] = DETECTOR_MESSAGES) -> list[dict[str, Any]]:
    """Return every message of the given types, in file order, as plain dicts.

    Each dict holds the log's own field names (for example ``TimeUS``, ``Status``,
    ``NSats``) plus ``"type"`` with the message name. MODE rows also get
    ``"mode_name"``, decoded by pymavlink for the vehicle type in the log.
    """
    reader = DFReader_binary(str(path))
    rows: list[dict[str, Any]] = []
    while True:
        msg = reader.recv_match(type=list(types))
        if msg is None:
            break
        row = {name: getattr(msg, name) for name in msg.get_fieldnames()}
        row["type"] = msg.get_type()
        if row["type"] == "MODE":
            row["mode_name"] = reader.flightmode
        rows.append(row)
    return rows


def summarize(path: Path | str, wanted: tuple[str, ...] = DETECTOR_MESSAGES) -> LogSummary:
    """Read the whole log once and summarize every message type in it.

    A log that stops part-way (for example a file cut off during download) is
    read up to the last complete message and marked ``partial``.
    """
    reader = DFReader_binary(str(path))
    counts: dict[str, int] = {}
    first_us: dict[str, int] = {}
    last_us: dict[str, int] = {}
    field_names: dict[str, tuple[str, ...]] = {}
    log_start_us: int | None = None
    firmware = "unknown"

    while True:
        msg = reader.recv_msg()
        if msg is None:
            break
        name = msg.get_type()
        counts[name] = counts.get(name, 0) + 1
        field_names.setdefault(name, tuple(msg.get_fieldnames()))
        time_us = getattr(msg, "TimeUS", None)
        if time_us is not None:
            if log_start_us is None:
                log_start_us = time_us
            first_us.setdefault(name, time_us)
            last_us[name] = time_us
        if firmware == "unknown" and name == "MSG":
            text = str(getattr(msg, "Message", ""))
            if text.startswith(_FIRMWARE_PREFIXES):
                firmware = text

    def rel(us: int | None) -> float | None:
        if us is None or log_start_us is None:
            return None
        return (us - log_start_us) / 1e6

    messages = {
        name: MessageSummary(
            name=name,
            count=count,
            first_t_s=rel(first_us.get(name)),
            last_t_s=rel(last_us.get(name)),
            fields=field_names[name],
        )
        for name, count in counts.items()
    }
    end_us = max(last_us.values()) if last_us else None
    duration_s = rel(end_us) or 0.0

    warnings: list[str] = []
    # After the last readable message, DFReader leaves ``offset`` short of the
    # file length if the file ends inside a message (checked in DFReader.py).
    leftover = reader.data_len - reader.offset
    partial = leftover > 0
    if partial:
        warnings.append(
            f"Partial log: data until {duration_s:.1f} s; file ended unexpectedly "
            f"({leftover} bytes at the end could not be read)."
        )
    missing = [m for m in wanted if m not in counts]
    for m in missing:
        warnings.append(f"No {m} messages in this log.")

    vehicle = mavutil.mavlink.enums["MAV_TYPE"].get(reader.mav_type)
    hardware = vehicle.name if vehicle is not None else None

    return LogSummary(
        path=Path(path),
        source_format=FORMAT_ARDUPILOT,
        firmware=firmware,
        hardware=hardware,
        duration_s=duration_s,
        messages=messages,
        missing=missing,
        log_start_us=log_start_us,
        partial=partial,
        warnings=warnings,
    )


# Up to Copter-4.0 each extra battery had its own message (BAT2 to BAT9). From 4.1
# all batteries share BAT, told apart by a field named "Instance" (4.1 to 4.4) or
# "Inst" (4.5 and 4.6). Checked in LogStructure.h of those ArduPilot versions.
_BATTERY_MESSAGES: tuple[str, ...] = ("BAT", *(f"BAT{n}" for n in range(2, 10)))


def _battery_id(row: dict[str, Any]) -> int:
    """Return the battery number, counted from 1 as ArduPilot does in its own messages."""
    if row["type"] != "BAT":
        return int(row["type"].removeprefix("BAT"))
    return int(row.get("Inst", row.get("Instance", 0))) + 1


def _battery_sample(row: dict[str, Any], start_us: int) -> BatterySample:
    """Convert one BAT row. ArduPilot logs NaN current when there is no current sensor.

    BAT has no cell count (checked in Copter-4.5.7 source), so ``cell_count`` stays None.
    """
    voltage = float(row.get("Volt", math.nan))
    return BatterySample(
        t_s=(row["TimeUS"] - start_us) / 1e6,
        t_raw_us=row["TimeUS"],
        battery_id=_battery_id(row),
        voltage_v=voltage if voltage > 0 else math.nan,  # 0 V = no reading, not a dead pack
        current_a=float(row.get("Curr", math.nan)),
    )


def _vibration_sample(row: dict[str, Any], start_us: int) -> VibrationSample:
    """Convert one VIBE row, old or new layout (checked in ArduPilot source).

    Up to 4.0 one row holds the vibration of the main accelerometer and the clip
    counts of up to three (Clip0 to Clip2), which are added up here. From 4.1
    each accelerometer has its own row, with its number in ``IMU`` and one ``Clip``.
    """
    clips = [float(row[name]) for name in ("Clip", "Clip0", "Clip1", "Clip2") if name in row]
    return VibrationSample(
        t_s=(row["TimeUS"] - start_us) / 1e6,
        t_raw_us=row["TimeUS"],
        imu=int(row.get("IMU", 0)) + 1,
        vib_x=float(row.get("VibeX", math.nan)),
        vib_y=float(row.get("VibeY", math.nan)),
        vib_z=float(row.get("VibeZ", math.nan)),
        clip_count=sum(clips) if clips else math.nan,
    )


def load(path: Path | str, gap_warning_s: float) -> NormalizedFlight:
    """Read a .bin log into the shared model (field mapping: HOW.md 2.2).

    Newer firmware logs several receivers in GPS messages, told apart by the
    field ``I`` (checked in ArduPilot Copter-4.5.7 source). Only the first
    receiver is used. The 3.8.2 sample log has no ``I`` field, so every row counts.
    """
    summary = summarize(path)
    start_us = summary.log_start_us or 0
    rows = read_messages(path, ("GPS", "MODE", "VIBE", *_BATTERY_MESSAGES))
    gps_rows = [r for r in rows if r["type"] == "GPS"]
    first_receiver = min((r.get("I", 0) for r in gps_rows), default=0)
    gps = [
        GpsSample(
            t_s=(r["TimeUS"] - start_us) / 1e6,
            t_raw_us=r["TimeUS"],
            fix_type=float(r.get("Status", math.nan)),
            num_sats=float(r.get("NSats", math.nan)),
            lat_deg=float(r.get("Lat", math.nan)),  # pymavlink already scales to degrees
            lon_deg=float(r.get("Lng", math.nan)),
            alt_m=float(r.get("Alt", math.nan)),
            hdop=float(r.get("HDop", math.nan)),
        )
        for r in gps_rows
        if r.get("I", 0) == first_receiver
    ]
    modes = [
        ModeChange((r["TimeUS"] - start_us) / 1e6, str(r["mode_name"])) for r in rows if r["type"] == "MODE"
    ]
    battery = [_battery_sample(r, start_us) for r in rows if r["type"] in _BATTERY_MESSAGES]
    vibration = [_vibration_sample(r, start_us) for r in rows if r["type"] == "VIBE"]
    return build_flight(summary, gps, modes, gap_warning_s, battery, vibration)
