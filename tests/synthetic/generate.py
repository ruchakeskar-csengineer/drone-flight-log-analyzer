"""Make synthetic flights with GPS faults at known times.

Three kinds, from fastest to most realistic:
- ``make_flight``: a NormalizedFlight in memory, for detector rule tests.
- ``write_bin``: a small ArduPilot .bin file, so the real parser runs too.
- ``inject_px4_gps_fault``: a copy of a real .ulg with some GPS bytes changed.
"""

from __future__ import annotations

import json
import random
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pyulog import ULog

from flight_log_analyzer.models import FlightMeta, GpsSample, ModeChange, NormalizedFlight

FAULTS_JSON = Path(__file__).parent / "faults.json"

GOOD_FIX, GOOD_SATS = 3, 12
HOME_LAT, HOME_LON = 47.0, 8.0
BOOT_US = 5_000_000  # flight controllers count time from power-on, not from zero


@dataclass(frozen=True)
class GpsFault:
    """From ``start_s`` for ``duration_s`` the receiver reports these values."""

    start_s: float
    duration_s: float
    fix_type: float = 1
    num_sats: float = GOOD_SATS


def load_expected() -> dict:
    """Return the contents of faults.json."""
    return json.loads(FAULTS_JSON.read_text(encoding="utf-8"))


def gps_rows(
    duration_s: float, faults: Sequence[GpsFault], rate_hz: float = 5.0, jitter_s: float = 0.0, seed: int = 0
) -> list[GpsSample]:
    """GPS readings at ``rate_hz``, each shifted by up to ``jitter_s``, with faults applied."""
    rng = random.Random(seed)
    rows = []
    for i in range(int(duration_s * rate_hz) + 1):
        t = round(i / rate_hz + (rng.uniform(-jitter_s, jitter_s) if i else 0.0), 6)
        fix, sats = GOOD_FIX, GOOD_SATS
        for f in faults:
            if f.start_s <= t < f.start_s + f.duration_s:
                fix, sats = f.fix_type, f.num_sats
        # Latitude moves with time so tests can check which position was reported.
        rows.append(GpsSample(t, BOOT_US + round(t * 1e6), fix, sats, HOME_LAT + t * 1e-5, HOME_LON, 100.0, 0.8))
    return rows


def make_flight(
    faults: Sequence[GpsFault] = (),
    duration_s: float = 120.0,
    modes: Sequence[ModeChange] = (ModeChange(0.0, "LOITER"),),
    **gps_options,
) -> NormalizedFlight:
    """A flight in memory; with no faults it is a clean flight."""
    meta = FlightMeta("synthetic", "synthetic", None, duration_s)
    return NormalizedFlight(meta, tuple(gps_rows(duration_s, faults, **gps_options)), tuple(modes))


# --- ArduPilot .bin -------------------------------------------------------
# Layout checked in pymavlink/DFReader.py: every message is A3 95 <type id>
# then its packed fields; FMT messages (type 128) describe the other types.
_HEAD = b"\xa3\x95"
_FMT = struct.Struct("<BB4s16s64s")
_TYPES = {
    # name: (type id, field codes, struct layout, column names)
    "MSG": (10, "QZ", "<Q64s", "TimeUS,Message"),
    "GPS": (11, "QBBcLLe", "<QBBhiii", "TimeUS,Status,NSats,HDop,Lat,Lng,Alt"),
    "GPSI": (12, "QBBBcLLe", "<QBBBhiii", "TimeUS,I,Status,NSats,HDop,Lat,Lng,Alt"),
    "MODE": (13, "QMBB", "<QbBB", "TimeUS,Mode,ModeNum,Rsn"),
}


def write_bin(
    path: Path,
    rows: Sequence[GpsSample],
    modes: Sequence[tuple[float, int]] = ((0.0, 5),),
    second_receiver: Sequence[GpsSample] | None = None,
) -> Path:
    """Write an ArduCopter-style .bin with GPS and MODE messages.

    ``modes`` holds (time, copter mode number); 5 = LOITER, 6 = RTL. With
    ``second_receiver`` the GPS messages get the newer ``I`` (receiver) field.
    """
    gps_kind = "GPS" if second_receiver is None else "GPSI"
    out = bytearray()

    def fmt(type_id: int, size: int, name: str, codes: str, columns: str) -> None:
        out.extend(_HEAD + bytes([128]) + _FMT.pack(type_id, size, name.encode(), codes.encode(), columns.encode()))

    def message(kind: str, *values) -> bytes:
        return _HEAD + bytes([_TYPES[kind][0]]) + struct.pack(_TYPES[kind][2], *values)

    fmt(128, 3 + _FMT.size, "FMT", "BBnNZ", "Type,Length,Name,Format,Columns")
    for kind in ("MSG", gps_kind, "MODE"):
        type_id, codes, layout, columns = _TYPES[kind]
        fmt(type_id, 3 + struct.calcsize(layout), kind[:3] if kind == "GPSI" else kind, codes, columns)

    timed = [(BOOT_US, message("MSG", BOOT_US, b"ArduCopter V4.5.7 (synthetic)"))]
    for t, number in modes:
        us = BOOT_US + round(t * 1e6)
        timed.append((us, message("MODE", us, number, number, 0)))
    for receiver, samples in enumerate([rows] if second_receiver is None else [rows, second_receiver]):
        for s in samples:
            instance = () if second_receiver is None else (receiver,)
            timed.append((s.t_raw_us, message(
                gps_kind, s.t_raw_us, *instance, int(s.fix_type), int(s.num_sats), round(s.hdop * 100),
                round(s.lat_deg * 1e7), round(s.lon_deg * 1e7), round(s.alt_m * 100),
            )))
    for _, data in sorted(timed, key=lambda item: item[0]):
        out.extend(data)
    path.write_bytes(out)
    return path


# --- PX4 .ulg -------------------------------------------------------------
_TYPE_SIZES = {
    "int8_t": 1, "uint8_t": 1, "bool": 1, "char": 1, "int16_t": 2, "uint16_t": 2,
    "int32_t": 4, "uint32_t": 4, "float": 4, "int64_t": 8, "uint64_t": 8, "double": 8,
}  # fmt: skip


def inject_px4_gps_fault(src: Path, dest: Path, fault: GpsFault) -> int:
    """Copy a real .ulg, overwriting fix type and satellites during ``fault``.

    Returns the number of GPS records changed. Everything else stays byte for
    byte the same. ULog layout (checked in pyulog/core.py): 16-byte header, then
    messages of uint16 size, uint8 type, payload. An "A" message gives a topic
    its id; "D" messages carry that id and the topic's packed fields.
    """
    topic = "vehicle_gps_position"
    ulog = ULog(str(src), [topic])
    offsets, position = {}, 0
    for type_name, array_size, field_name in ulog.message_formats[topic].fields:
        offsets[field_name] = position
        position += _TYPE_SIZES[type_name] * max(array_size, 1)

    data = bytearray(src.read_bytes())
    topic_id, changed, pos = None, 0, 16
    while pos + 3 <= len(data):
        size, kind = struct.unpack_from("<HB", data, pos)
        body = pos + 3
        if kind == ord("A") and data[body + 3 : body + size] == topic.encode() and data[body] == 0:
            topic_id = struct.unpack_from("<H", data, body + 1)[0]
        elif kind == ord("D") and struct.unpack_from("<H", data, body)[0] == topic_id:
            fields = body + 2
            t = (struct.unpack_from("<Q", data, fields + offsets["timestamp"])[0] - ulog.start_timestamp) / 1e6
            if fault.start_s <= t < fault.start_s + fault.duration_s:
                data[fields + offsets["fix_type"]] = int(fault.fix_type)
                data[fields + offsets["satellites_used"]] = int(fault.num_sats)
                changed += 1
        pos = body + size
    dest.write_bytes(data)
    return changed
