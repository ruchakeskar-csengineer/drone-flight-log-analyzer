"""Make synthetic flights with GPS, battery and vibration faults at known times.

Three kinds, from fastest to most realistic:
- ``make_flight``: a NormalizedFlight in memory, for detector rule tests.
- ``write_bin``: a small ArduPilot .bin file, so the real parser runs too.
- ``inject_px4_gps_fault``, ``inject_px4_battery_fault`` and ``inject_px4_vibration``:
  a copy of a real .ulg with some bytes changed.
"""

from __future__ import annotations

import json
import math
import random
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from pyulog import ULog

from flight_log_analyzer.models import (
    AccelSeries,
    BatterySample,
    FlightMeta,
    GpsSample,
    ModeChange,
    NormalizedFlight,
    VibrationSample,
)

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


# --- Battery ---------------------------------------------------------------
IDLE_A, HOVER_A = 0.5, 15.0
IDLE_S = 5.0  # motors idle for the first and last 5 s
LOAD_DROP_CELL_V = 0.1  # PX4's default for the drop at full throttle (BAT1_V_LOAD_DROP)


@dataclass(frozen=True)
class BatteryFault:
    """From ``start_s`` for ``duration_s`` each cell reads ``drop_cell_v`` lower."""

    start_s: float
    duration_s: float
    drop_cell_v: float
    current_a: float = 40.0


def battery_rows(
    duration_s: float,
    faults: Sequence[BatteryFault] = (),
    cells: int = 4,
    rate_hz: float = 10.0,
    full_cell_v: float = 4.1,
    used_cell_v: float = 0.2,
    noise_cell_v: float = 0.0,
    jitter_s: float = 0.0,
    seed: int = 0,
    battery_id: int = 1,
) -> list[BatterySample]:
    """Battery readings for idle, hover, idle, with faults applied.

    Per-cell voltage falls steadily from ``full_cell_v`` by ``used_cell_v`` over the
    flight, and by ``LOAD_DROP_CELL_V`` more while hovering, as a healthy pack does.
    """
    rng = random.Random(seed)
    rows = []
    for i in range(int(duration_s * rate_hz) + 1):
        t = round(i / rate_hz + (rng.uniform(-jitter_s, jitter_s) if i else 0.0), 6)
        hovering = IDLE_S <= t < duration_s - IDLE_S
        cell_v = full_cell_v - used_cell_v * t / duration_s - (LOAD_DROP_CELL_V if hovering else 0.0)
        current = HOVER_A if hovering else IDLE_A
        for f in faults:
            if f.start_s <= t < f.start_s + f.duration_s:
                cell_v, current = cell_v - f.drop_cell_v, f.current_a
        cell_v += rng.uniform(-noise_cell_v, noise_cell_v)
        rows.append(BatterySample(t, BOOT_US + round(t * 1e6), battery_id, cell_v * cells, current))
    return rows


def make_battery_flight(rows: Sequence[BatterySample], modes: Sequence[ModeChange] = ()) -> NormalizedFlight:
    """A flight in memory with these battery readings and good GPS."""
    duration_s = rows[-1].t_s if rows else 0.0
    meta = FlightMeta("synthetic", "synthetic", None, duration_s)
    return NormalizedFlight(meta, tuple(gps_rows(duration_s, ())), tuple(modes), tuple(rows))


# --- Vibration -------------------------------------------------------------
NORMAL_VIBE = 5.0  # m/s^2; ArduPilot's guide shows normal levels below 15
VIBE_FILTER_S = 1 / (2 * math.pi * 2.0)  # ArduPilot smooths VIBE with a 2 Hz filter
GRAVITY_Z = -9.81


@dataclass(frozen=True)
class VibrationFault:
    """From ``start_s`` for ``duration_s`` one axis shakes with an RMS of ``level_m_s2``."""

    start_s: float
    duration_s: float
    level_m_s2: float
    axis: str = "z"
    clips: int = 0  # clips per reading


def vibration_rows(
    duration_s: float,
    faults: Sequence[VibrationFault] = (),
    rate_hz: float = 10.0,
    noise: float = 0.0,
    jitter_s: float = 0.0,
    seed: int = 0,
    imu: int = 1,
) -> list[VibrationSample]:
    """VIBE readings with faults applied, smoothed the way ArduPilot does it.

    ArduPilot filters the squared shaking at 2 Hz and logs its square root (checked
    in Copter-4.5.7), so a burst fades out over a few tenths of a second.
    """
    rng = random.Random(seed)
    squared = dict.fromkeys("xyz", NORMAL_VIBE**2)
    rows, clips, now = [], 0, 0.0
    step_s = 0.002
    for i in range(int(duration_s * rate_hz) + 1):
        t = round(i / rate_hz + (rng.uniform(-jitter_s, jitter_s) if i else 0.0), 6)
        while now < t:
            target = dict.fromkeys("xyz", NORMAL_VIBE)
            target.update({f.axis: f.level_m_s2 for f in faults if f.start_s <= now < f.start_s + f.duration_s})
            for axis in squared:
                squared[axis] += (target[axis] ** 2 - squared[axis]) * step_s / (VIBE_FILTER_S + step_s)
            now += step_s
        clips += sum(f.clips for f in faults if f.start_s <= t < f.start_s + f.duration_s)
        levels = [max(math.sqrt(squared[a]) + rng.uniform(-noise, noise), 0.0) for a in "xyz"]
        rows.append(VibrationSample(t, BOOT_US + round(t * 1e6), imu, *levels, clips))
    return rows


def accel_series(
    duration_s: float,
    faults: Sequence[VibrationFault] = (),
    rate_hz: float = 200.0,
    shake_hz: float = 60.0,
    noise: float = 1.0,
    seed: int = 0,
) -> AccelSeries:
    """Raw accelerometer readings: gravity, slow 0.5 Hz movement, noise, and shaking during faults."""
    rng = random.Random(seed)
    t_s = [i / rate_hz for i in range(int(duration_s * rate_hz) + 1)]
    columns = {axis: [] for axis in "xyz"}
    clipped = []
    for t in t_s:
        active = [f for f in faults if f.start_s <= t < f.start_s + f.duration_s]
        for axis, column in columns.items():
            shake = sum(f.level_m_s2 for f in active if f.axis == axis) * math.sqrt(2)
            slow = (GRAVITY_Z if axis == "z" else 0.0) + 2.0 * math.sin(math.pi * t)
            column.append(slow + rng.gauss(0, noise) + shake * math.sin(2 * math.pi * shake_hz * t))
        clipped.append(int(any(f.clips for f in active)))
    return AccelSeries(t_s, *columns.values(), clipped)


def make_vibration_flight(
    rows: Sequence[VibrationSample] = (), accel: AccelSeries | None = None, modes: Sequence[ModeChange] = ()
) -> NormalizedFlight:
    """A flight in memory with these vibration or accelerometer readings and good GPS."""
    duration_s = rows[-1].t_s if rows else accel.t_s[-1] if accel is not None else 0.0
    meta = FlightMeta("synthetic", "synthetic", None, duration_s)
    return NormalizedFlight(meta, tuple(gps_rows(duration_s, ())), tuple(modes), vibration=tuple(rows), accel=accel)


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
    "BAT": (14, "Qff", "<Qff", "TimeUS,Volt,Curr"),
    "BAT2": (15, "Qff", "<Qff", "TimeUS,Volt,Curr"),
    "BAT_Instance": (16, "QBff", "<QBff", "TimeUS,Instance,Volt,Curr"),
    "BAT_Inst": (17, "QBff", "<QBff", "TimeUS,Inst,Volt,Curr"),
    "VIBE_IMU": (18, "QBfffI", "<QBfffI", "TimeUS,IMU,VibeX,VibeY,VibeZ,Clip"),
    "VIBE_old": (19, "QfffIII", "<QfffIII", "TimeUS,VibeX,VibeY,VibeZ,Clip0,Clip1,Clip2"),
    "MODE": (13, "QMBB", "<QbBB", "TimeUS,Mode,ModeNum,Rsn"),
}


def write_bin(
    path: Path,
    rows: Sequence[GpsSample],
    modes: Sequence[tuple[float, int]] = ((0.0, 5),),
    second_receiver: Sequence[GpsSample] | None = None,
    battery: Sequence[BatterySample] = (),
    battery_field: str | None = "Inst",
    vibration: Sequence[VibrationSample] = (),
    old_vibe: bool = False,
) -> Path:
    """Write an ArduCopter-style .bin with GPS, MODE and (if given) BAT and VIBE messages.

    ``modes`` holds (time, copter mode number); 5 = LOITER, 6 = RTL. With
    ``second_receiver`` the GPS messages get the newer ``I`` (receiver) field.
    ``battery_field`` is the name of the battery number in BAT, which changed between
    versions: "Inst", "Instance", or None for the old separate BAT and BAT2 messages. ``old_vibe`` writes VIBE as
    ArduPilot did up to 4.0: no IMU number, and three clip counts.
    """
    vibe_kind = "VIBE_old" if old_vibe else "VIBE_IMU"
    gps_kind = "GPS" if second_receiver is None else "GPSI"
    out = bytearray()

    def fmt(type_id: int, size: int, name: str, codes: str, columns: str) -> None:
        out.extend(_HEAD + bytes([128]) + _FMT.pack(type_id, size, name.encode(), codes.encode(), columns.encode()))

    def message(kind: str, *values) -> bytes:
        return _HEAD + bytes([_TYPES[kind][0]]) + struct.pack(_TYPES[kind][2], *values)

    fmt(128, 3 + _FMT.size, "FMT", "BBnNZ", "Type,Length,Name,Format,Columns")
    if battery_field is None:
        battery_kinds = {1: "BAT", 2: "BAT2"}
    else:
        battery_kinds = dict.fromkeys((1, 2), f"BAT_{battery_field}")
    used_battery_kinds = dict.fromkeys(battery_kinds[s.battery_id] for s in battery)
    for kind in ("MSG", gps_kind, "MODE", *used_battery_kinds, *([vibe_kind] if vibration else [])):
        type_id, codes, layout, columns = _TYPES[kind]
        fmt(type_id, 3 + struct.calcsize(layout), {"GPSI": "GPS"}.get(kind, kind.split("_")[0]), codes, columns)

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
    for b in battery:
        number = () if battery_field is None else (b.battery_id - 1,)
        timed.append((b.t_raw_us, message(
            battery_kinds[b.battery_id], b.t_raw_us, *number, b.voltage_v, b.current_a
        )))
    for v in vibration:
        levels = (v.vib_x, v.vib_y, v.vib_z)
        values = (*levels, 0, int(v.clip_count), 0) if old_vibe else (v.imu - 1, *levels, int(v.clip_count))
        timed.append((v.t_raw_us, message(vibe_kind, v.t_raw_us, *values)))
    for _, data in sorted(timed, key=lambda item: item[0]):
        out.extend(data)
    path.write_bytes(out)
    return path


# --- PX4 .ulg -------------------------------------------------------------
_TYPE_SIZES = {
    "int8_t": 1, "uint8_t": 1, "bool": 1, "char": 1, "int16_t": 2, "uint16_t": 2,
    "int32_t": 4, "uint32_t": 4, "float": 4, "int64_t": 8, "uint64_t": 8, "double": 8,
}  # fmt: skip


def _overwrite_ulg(
    src: Path,
    dest: Path,
    topic: str,
    start_s: float,
    duration_s: float,
    values: Mapping[str, tuple[str, float | Callable[[int], float]]],
) -> int:
    """Copy a real .ulg, overwriting fields of ``topic`` (instance 0) in a time range.

    ``values`` maps a field name to its struct code and new value, or to a function
    that gives the value for the 1st, 2nd, ... changed record (0, 1, ...). Returns the
    number of records changed. Everything else stays byte for byte the same.
    ULog layout (checked in pyulog/core.py): 16-byte header, then messages of
    uint16 size, uint8 type, payload. An "A" message gives a topic its id; "D"
    messages carry that id and the topic's packed fields.
    """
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
            if start_s <= t < start_s + duration_s:
                for name, (code, value) in values.items():
                    new = value(changed) if callable(value) else value
                    struct.pack_into("<" + code, data, fields + offsets[name], new)
                changed += 1
        pos = body + size
    dest.write_bytes(data)
    return changed


def inject_px4_gps_fault(src: Path, dest: Path, fault: GpsFault) -> int:
    """Copy a real .ulg with fix type and satellites overwritten during ``fault``."""
    values = {"fix_type": ("B", int(fault.fix_type)), "satellites_used": ("B", int(fault.num_sats))}
    return _overwrite_ulg(src, dest, "vehicle_gps_position", fault.start_s, fault.duration_s, values)


def inject_px4_battery_fault(
    src: Path, dest: Path, start_s: float, duration_s: float, voltage_v: float, current_a: float
) -> int:
    """Copy a real .ulg with battery 1 reading these values for ``duration_s``."""
    values = {"voltage_v": ("f", voltage_v), "current_a": ("f", current_a)}
    return _overwrite_ulg(src, dest, "battery_status", start_s, duration_s, values)


def inject_px4_vibration(
    src: Path, dest: Path, start_s: float, duration_s: float, level_m_s2: float, clipping_bits: int = 0
) -> int:
    """Copy a real .ulg with the x axis alternating between +level and -level."""
    values = {
        "accelerometer_m_s2": ("f", lambda i: level_m_s2 if i % 2 else -level_m_s2),  # offset = x axis
        "accelerometer_clipping": ("B", clipping_bits),
    }
    return _overwrite_ulg(src, dest, "sensor_combined", start_s, duration_s, values)
