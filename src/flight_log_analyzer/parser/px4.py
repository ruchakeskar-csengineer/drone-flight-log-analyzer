"""Read PX4 ULog (.ulg) logs with pyulog.

pyulog's ``ULog`` class (pyulog/core.py) loads the whole file. ``ulog.data_list``
holds one entry per *topic instance*: a topic can be logged more than once
(for example two batteries give ``battery_status`` instances 0 and 1, called
``multi_id``). Each entry's ``data`` is a dict of column name -> numpy array,
with ``timestamp`` in microseconds since boot.
"""

from __future__ import annotations

import math
from array import array
from pathlib import Path
from typing import Any

from pyulog import ULog

from ..models import AccelSeries, BatterySample, GpsSample, ModeChange, NormalizedFlight
from .common import FORMAT_PX4, LogSummary, MessageSummary
from .normalize import build_flight

# Topics the detectors need (ROADMAP M1, HOW.md 2.2).
DETECTOR_TOPICS: tuple[str, ...] = (
    "vehicle_gps_position",
    "battery_status",
    "sensor_combined",
    "vehicle_status",
)


# ULog layout (checked in pyulog/core.py, _read_file_header and _MessageHeader):
# a 16-byte file header, then messages that each start with a 3-byte header
# (uint16 payload size, uint8 message type) followed by the payload.
_ULOG_FILE_HEADER_LEN = 16
_ULOG_MSG_HEADER_LEN = 3


def bytes_missing_at_end(path: Path | str) -> int:
    """Return how many bytes the last message is short by (0 = file ends cleanly).

    pyulog stops quietly when a file is cut in the middle of a message and does
    not set ``file_corruption`` for it, so we walk the message headers ourselves.
    """
    data = Path(path).read_bytes()
    pos = _ULOG_FILE_HEADER_LEN
    while pos + _ULOG_MSG_HEADER_LEN <= len(data):
        msg_size = int.from_bytes(data[pos : pos + 2], "little")
        pos += _ULOG_MSG_HEADER_LEN + msg_size
    if pos == len(data):
        return 0
    if pos > len(data):
        return pos - len(data)
    return _ULOG_MSG_HEADER_LEN - (len(data) - pos)  # 1-2 stray bytes of a header


def _instance_name(topic: str, multi_id: int) -> str:
    return topic if multi_id == 0 else f"{topic}[{multi_id}]"


def _firmware(ulog: ULog) -> str:
    """Format the firmware version from the log's info fields.

    ``ver_sw_release`` packs the version as 0xMMmmPPTT (major, minor, patch, type),
    e.g. 0x010B0200 -> v1.11.2. Byte layout to verify against PX4 docs; the
    M1 samples decode to plausible versions (1.11.2 and 1.15.0).
    """
    info = ulog.msg_info_dict
    name = str(info.get("sys_name", "PX4"))
    release = info.get("ver_sw_release")
    if isinstance(release, int) and release > 0:
        major, minor, patch = (release >> 24) & 0xFF, (release >> 16) & 0xFF, (release >> 8) & 0xFF
        return f"{name} v{major}.{minor}.{patch}"
    git_hash = info.get("ver_sw")
    return f"{name} (git {git_hash})" if git_hash else name


def read_topic(path: Path | str, topic: str, multi_id: int = 0) -> dict[str, Any]:
    """Return one topic instance as a dict of column name -> numpy array.

    Raises:
        KeyError: the topic instance is not in the log.
    """
    ulog = ULog(str(path), [topic])
    return dict(ulog.get_dataset(topic, multi_id).data)


def summarize(path: Path | str, wanted: tuple[str, ...] = DETECTOR_TOPICS) -> LogSummary:
    """Read the log and summarize every topic instance in it.

    A truncated or damaged file is read as far as possible and marked ``partial``.
    """
    ulog = ULog(str(path))
    # Time zero is the log's start. Some topics have a first record stamped
    # before it (seen in both M1 samples, some even stamped 0), most likely the
    # last value published before logging began (to verify). Those show
    # negative times instead of shifting time zero for the whole log.
    start_us = ulog.start_timestamp

    messages: dict[str, MessageSummary] = {}
    last_seen_us = start_us
    for dataset in sorted(ulog.data_list, key=lambda d: (d.name, d.multi_id)):
        stamps = dataset.data["timestamp"]
        count = len(stamps)
        first = (int(stamps[0]) - start_us) / 1e6 if count else None
        last = (int(stamps[-1]) - start_us) / 1e6 if count else None
        if count:
            last_seen_us = max(last_seen_us, int(stamps[-1]))
        name = _instance_name(dataset.name, dataset.multi_id)
        messages[name] = MessageSummary(
            name=name,
            count=count,
            first_t_s=first,
            last_t_s=last,
            fields=tuple(dataset.data.keys()),
        )

    duration_s = (max(ulog.last_timestamp, last_seen_us) - start_us) / 1e6
    warnings: list[str] = []
    missing_bytes = bytes_missing_at_end(path)
    if missing_bytes:
        # Report the last detector-topic record: a few PX4 topics carry odd
        # timestamps (the 1.11.2 sample has one "mission" record at 1174 s
        # even when cut after 3 s), so the overall last timestamp can mislead.
        ends = [
            m.last_t_s
            for m in messages.values()
            if m.name.split("[", 1)[0] in wanted and m.last_t_s is not None
        ]
        data_until = max(ends) if ends else duration_s
        warnings.append(
            f"Partial log: data until {data_until:.1f} s; file ended unexpectedly "
            f"(last message is {missing_bytes} bytes short)."
        )
    if ulog.file_corruption:
        warnings.append("Damaged log: pyulog skipped corrupt data while reading.")
    partial = bool(missing_bytes) or bool(ulog.file_corruption)
    present_topics = {d.name for d in ulog.data_list}
    missing = [t for t in wanted if t not in present_topics]
    for t in missing:
        warnings.append(f"No {t} topic in this log.")

    hardware = ulog.msg_info_dict.get("ver_hw")
    return LogSummary(
        path=Path(path),
        source_format=FORMAT_PX4,
        firmware=_firmware(ulog),
        hardware=str(hardware) if hardware else None,
        duration_s=duration_s,
        messages=messages,
        missing=missing,
        log_start_us=int(start_us),
        partial=partial,
        warnings=warnings,
    )


# vehicle_status.nav_state numbers, checked in PX4 source (msg/VehicleStatus.msg)
# for v1.11.2, v1.12, v1.13, v1.14, v1.15, v1.16 and main. Numbers 7, 8, 9 and 16
# are left out on purpose: PX4 reused them for different modes between versions.
NAV_STATE_NAMES: dict[int, str] = {
    0: "MANUAL",
    1: "ALTCTL",
    2: "POSCTL",
    3: "AUTO_MISSION",
    4: "AUTO_LOITER",
    5: "AUTO_RTL",
    6: "POSITION_SLOW",
    10: "ACRO",
    12: "DESCEND",
    13: "TERMINATION",
    14: "OFFBOARD",
    15: "STAB",
    17: "AUTO_TAKEOFF",
    18: "AUTO_LAND",
    19: "AUTO_FOLLOW_TARGET",
    20: "AUTO_PRECLAND",
    21: "ORBIT",
    22: "AUTO_VTOL_TAKEOFF",
    **{23 + i: f"EXTERNAL{i + 1}" for i in range(8)},
}


def _gps_samples(data: dict[str, Any], start_us: int) -> list[GpsSample]:
    """Convert vehicle_gps_position columns to SI units, for old and new field names."""
    stamps = data["timestamp"]
    n = len(stamps)

    def column(new_name: str, old_name: str = "", old_scale: float = 1.0) -> list[float]:
        if new_name in data:
            return [float(v) for v in data[new_name]]
        if old_name in data:
            return [float(v) / old_scale for v in data[old_name]]
        return [math.nan] * n

    columns = zip(
        stamps,
        column("fix_type"),
        column("satellites_used"),
        column("latitude_deg", "lat", 1e7),
        column("longitude_deg", "lon", 1e7),
        column("altitude_msl_m", "alt", 1e3),
        column("hdop"),
    )
    return [GpsSample((int(t) - start_us) / 1e6, int(t), *values) for t, *values in columns]


def _battery_samples(data: dict[str, Any], multi_id: int, start_us: int) -> list[BatterySample]:
    """Convert battery_status columns, turning PX4's "unknown" values into NaN.

    PX4's message definition (checked in v1.11.2 to v1.16.0) uses 0 V and -1 A for
    "unknown". ``cell_count`` is the pilot's BATn_N_CELLS setting (checked in v1.15.0
    battery.cpp), where 0 means "unknown". Readings with ``connected`` = false carry no usable voltage either.
    """
    n = len(data["timestamp"])
    connected = data.get("connected", [1] * n)
    currents = data.get("current_a", [math.nan] * n)
    cell_counts = data.get("cell_count", [0] * n)
    return [
        BatterySample(
            t_s=(int(t) - start_us) / 1e6,
            t_raw_us=int(t),
            battery_id=multi_id + 1,
            voltage_v=float(volts) if is_connected and volts > 0 else math.nan,
            current_a=float(amps) if amps >= 0 else math.nan,
            cell_count=int(cells) if cells > 0 else None,
        )
        for t, volts, amps, is_connected, cells in zip(
            data["timestamp"], data["voltage_v"], currents, connected, cell_counts
        )
    ]


def _accel_series(data: dict[str, Any], start_us: int) -> AccelSeries:
    """Convert sensor_combined columns. Its ``accelerometer_clipping`` holds one bit per axis.

    Each reading is the average since the one before (PX4 message definition, checked
    in v1.11.2 to v1.16.0). The clipping field does not exist in v1.10.1.
    """
    clipping = data.get("accelerometer_clipping")
    return AccelSeries(
        array("d", ((int(t) - start_us) / 1e6 for t in data["timestamp"])),
        *(array("d", data[f"accelerometer_m_s2[{i}]"].tolist()) for i in range(3)),
        clipped=None if clipping is None else array("b", (int(bits) != 0 for bits in clipping)),
        start_us=start_us,
    )


def load(path: Path | str, gap_warning_s: float) -> NormalizedFlight:
    """Read a .ulg log into the shared model (field mapping: HOW.md 2.2).

    Only instance 0 of the GPS and status topics is used. Every battery is read.
    """
    summary = summarize(path)
    start_us = summary.log_start_us or 0
    ulog = ULog(str(path), ["vehicle_gps_position", "vehicle_status", "battery_status", "sensor_combined"])
    topics = {d.name: d.data for d in ulog.data_list if d.multi_id == 0}

    gps: list[GpsSample] = []
    if "vehicle_gps_position" in topics:
        gps = _gps_samples(topics["vehicle_gps_position"], start_us)
    modes: list[ModeChange] = []
    if "vehicle_status" in topics:
        status = topics["vehicle_status"]
        modes = [
            ModeChange((int(t) - start_us) / 1e6, NAV_STATE_NAMES.get(int(s), f"nav_state {int(s)}"))
            for t, s in zip(status["timestamp"], status["nav_state"])
        ]
    battery = [
        sample
        for dataset in ulog.data_list
        if dataset.name == "battery_status"
        for sample in _battery_samples(dataset.data, dataset.multi_id, start_us)
    ]
    accel = _accel_series(topics["sensor_combined"], start_us) if "sensor_combined" in topics else None
    return build_flight(summary, gps, modes, gap_warning_s, battery, accel=accel)
