"""Compare our readings with what pymavlink (.bin) or pyulog (.ulg) gives for the same file.

The file is read a second time with the library alone. This module does not use
the readers in ardupilot.py and px4.py, so a wrong field, unit, battery number or
lost row there shows up here as a mismatch.

It has a limit: our readers use the same two libraries. A bug inside pymavlink or
pyulog, or a sensor that logged wrong values, cannot be found this way. The
libraries do not look for faults either, so there is no second opinion on the
detector rules, only on the readings the rules used.
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

from pymavlink.DFReader import DFReader_binary
from pyulog import ULog

from ..config import CrossCheckConfig
from ..models import STATUS_ERROR, STATUS_RAN, DetectorResult, LoggedValue, NormalizedFlight
from .common import FORMAT_ARDUPILOT, FORMAT_PX4

logger = logging.getLogger(__name__)

# Where each value is in the log, for showing it to people. Field mapping: HOW.md 2.2.
_LOG_NAMES = {
    FORMAT_ARDUPILOT: {
        "gps.fix_type": "GPS.Status",
        "gps.num_sats": "GPS.NSats",
        "battery.voltage_v": "BAT.Volt",
        "battery.current_a": "BAT.Curr",
        "vibration.vib_x": "VIBE.VibeX",
        "vibration.vib_y": "VIBE.VibeY",
        "vibration.vib_z": "VIBE.VibeZ",
        "vibration.clip_count": "VIBE clip count",
    },
    FORMAT_PX4: {
        "gps.fix_type": "vehicle_gps_position.fix_type",
        "gps.num_sats": "vehicle_gps_position.satellites_used",
        "battery.voltage_v": "battery_status.voltage_v",
        "battery.current_a": "battery_status.current_a",
        "accel.clipped": "sensor_combined.accelerometer_clipping",
    },
}


@dataclass(frozen=True)
class FieldCheck:
    """The comparison of one value, over every row of the log.

    ``left_out`` counts rows where the log holds a "no reading" marker, such as 0 V,
    that we turn into "missing" on purpose. They are not mismatches.
    """

    field: str
    log_name: str
    instance: int
    our_rows: int
    library_rows: int
    left_out: int
    mismatches: int
    first_mismatch: str = ""


@dataclass(frozen=True)
class CrossCheck:
    """The whole comparison. ``fault_values`` counts the readings quoted as evidence for faults."""

    status: str
    library: str
    fields: tuple[FieldCheck, ...] = ()
    fault_values: int = 0
    fault_mismatches: tuple[str, ...] = ()
    reason: str = ""

    @property
    def mismatches(self) -> int:
        """All mismatches, in the rows and in the readings behind the faults."""
        return sum(f.mismatches for f in self.fields) + len(self.fault_mismatches)

    @property
    def summary(self) -> str:
        """One sentence with the outcome."""
        if self.status != STATUS_RAN:
            return f"Cross-check not run ({self.status}): {self.reason}"
        if self.mismatches:
            plural = "" if self.mismatches == 1 else "es"
            return (
                f"Cross-check with {self.library}: {self.mismatches:,} mismatch{plural}. "
                "Do not rely on this report until this is explained."
            )
        values = sum(f.our_rows for f in self.fields)
        if not values:
            return f"Cross-check with {self.library}: there were no readings to compare."
        text = f"Cross-check with {self.library}: all {values:,} values match"
        return (
            f"{text}, including the {self.fault_values} quoted as reasons for faults."
            if self.fault_values
            else f"{text}."
        )


@dataclass(frozen=True)
class _Row:
    """One value as the library gives it. ``no_reading`` = it is a marker for "unknown"."""

    t_raw_us: int
    value: float
    no_reading: bool = False


@dataclass
class _Column:
    log_name: str
    rows: list[_Row]


_Key = tuple[str, int]  # our field name, battery or IMU number


def log_name(source_format: str, logged: LoggedValue) -> str:
    """Return the log's own name for a value, such as "GPS.NSats"."""
    name = _LOG_NAMES.get(source_format, {}).get(logged.field, logged.field)
    kind = {"battery": "battery", "vibration": "IMU"}.get(logged.field.split(".")[0])
    return f"{name} ({kind} {logged.instance})" if kind else name


def _library_ardupilot(path: Path) -> dict[_Key, _Column]:
    """Read a .bin with pymavlink only."""
    columns: dict[_Key, _Column] = {}

    def add(field: str, instance: int, name: str, row: _Row) -> None:
        columns.setdefault((field, instance), _Column(name, [])).rows.append(row)

    reader = DFReader_binary(str(path))
    receivers: dict[int, list[dict]] = defaultdict(list)
    while (message := reader.recv_msg()) is not None:
        kind = message.get_type()
        if kind == "GPS":
            values = message.to_dict()
            receivers[values.get("I", 0)].append(values)
        elif kind == "VIBE":
            values = message.to_dict()
            imu, t = values.get("IMU", 0) + 1, values["TimeUS"]
            for axis in "XYZ":
                add(f"vibration.vib_{axis.lower()}", imu, f"VIBE.Vibe{axis}", _Row(t, values[f"Vibe{axis}"]))
            clips = [name for name in values if name.startswith("Clip")]
            if clips:
                add("vibration.clip_count", imu, "VIBE." + "+".join(clips), _Row(t, sum(values[c] for c in clips)))
        elif kind == "BAT" or (kind[:3] == "BAT" and kind[3:].isdigit()):
            values = message.to_dict()
            number = int(kind[3:]) if kind != "BAT" else values.get("Inst", values.get("Instance", 0)) + 1
            t = values["TimeUS"]
            add("battery.voltage_v", number, f"{kind}.Volt", _Row(t, values["Volt"], values["Volt"] <= 0))
            if "Curr" in values:
                add("battery.current_a", number, f"{kind}.Curr", _Row(t, values["Curr"]))
    if receivers:  # the checks use only the first receiver
        for values in receivers[min(receivers)]:
            for ours, theirs in (("fix_type", "Status"), ("num_sats", "NSats"), ("lat_deg", "Lat"), ("lon_deg", "Lng")):
                add(f"gps.{ours}", 1, f"GPS.{theirs}", _Row(values["TimeUS"], values[theirs]))
    return columns


def _library_px4(path: Path) -> dict[_Key, _Column]:
    """Read a .ulg with pyulog only."""
    columns: dict[_Key, _Column] = {}
    for topic in ULog(str(path), ["vehicle_gps_position", "battery_status", "sensor_combined"]).data_list:
        data, number = topic.data, topic.multi_id + 1
        stamps = data["timestamp"].tolist()

        def add(field: str, name: str, values: Iterable[float], no_reading: Iterable[bool] | None = None) -> None:
            markers = no_reading if no_reading is not None else [False] * len(stamps)
            columns[field, number] = _Column(
                f"{topic.name}.{name}", [_Row(*row) for row in zip(stamps, values, markers, strict=True)]
            )

        if topic.name == "vehicle_gps_position" and number == 1:  # the checks use only the first receiver
            add("gps.fix_type", "fix_type", data["fix_type"].tolist())
            add("gps.num_sats", "satellites_used", data["satellites_used"].tolist())
            for ours, new, old in (("lat_deg", "latitude_deg", "lat"), ("lon_deg", "longitude_deg", "lon")):
                if new in data:
                    add(f"gps.{ours}", new, data[new].tolist())
                else:  # older firmware: whole numbers in units of 1e-7 degrees
                    add(f"gps.{ours}", f"{old} × 1e-7", [v * 1e-7 for v in data[old].tolist()])
        elif topic.name == "battery_status":
            volts, amps = data["voltage_v"].tolist(), data["current_a"].tolist()
            connected = data["connected"].tolist() if "connected" in data else [True] * len(volts)
            add("battery.voltage_v", "voltage_v", volts, [v <= 0 or not c for v, c in zip(volts, connected)])
            add("battery.current_a", "current_a", amps, [a < 0 for a in amps])
            if "cell_count" in data:
                cells = data["cell_count"].tolist()
                add("battery.cell_count", "cell_count", cells, [c <= 0 for c in cells])
        elif topic.name == "sensor_combined" and number == 1:
            for i, axis in enumerate("xyz"):
                name = f"accelerometer_m_s2[{i}]"
                add(f"accel.{axis}", name, data[name].tolist())
            if "accelerometer_clipping" in data:
                bits = data["accelerometer_clipping"].tolist()
                add("accel.clipped", "accelerometer_clipping", [float(b != 0) for b in bits])
    return columns


def _our_columns(flight: NormalizedFlight) -> dict[_Key, list[tuple[int, float]]]:
    """Every reading the checks used, as (raw time, value)."""
    columns: dict[_Key, list[tuple[int, float]]] = defaultdict(list)
    for s in flight.gps:
        for name in ("fix_type", "num_sats", "lat_deg", "lon_deg"):
            columns[f"gps.{name}", 1].append((s.t_raw_us, getattr(s, name)))
    for b in flight.battery:
        columns["battery.voltage_v", b.battery_id].append((b.t_raw_us, b.voltage_v))
        columns["battery.current_a", b.battery_id].append((b.t_raw_us, b.current_a))
        cells = math.nan if b.cell_count is None else b.cell_count
        columns["battery.cell_count", b.battery_id].append((b.t_raw_us, cells))
    for v in flight.vibration:
        for name in ("vib_x", "vib_y", "vib_z", "clip_count"):
            columns[f"vibration.{name}", v.imu].append((v.t_raw_us, getattr(v, name)))
    if (accel := flight.accel) is not None:
        stamps = [accel.raw_us(i) for i in range(len(accel.t_s))]
        for name in ("x", "y", "z", "clipped"):
            if (values := getattr(accel, name)) is not None:
                columns[f"accel.{name}", 1] = list(zip(stamps, values, strict=True))
    return columns


def _numbered(rows: Iterable[tuple[int, object]]) -> Iterator[tuple[tuple[int, int], object]]:
    """Key rows by time, plus a counter for rows with the same time."""
    seen: dict[int, int] = defaultdict(int)
    for t_raw_us, value in rows:
        yield (t_raw_us, seen[t_raw_us]), value
        seen[t_raw_us] += 1


def _same(ours: float, theirs: _Row, tolerance: float) -> bool:
    if theirs.no_reading or math.isnan(theirs.value):
        return math.isnan(ours)
    return math.isclose(ours, theirs.value, rel_tol=tolerance)


def _compare(
    key: _Key, ours: Sequence[tuple[int, float]], column: _Column | None, tolerance: float
) -> FieldCheck | None:
    if column is None:
        if all(math.isnan(value) for _, value in ours):
            return None  # the log does not have this value, and we do not claim to
        column = _Column("not in the log", [])
    mine = dict(_numbered(ours))
    theirs = dict(_numbered((row.t_raw_us, row) for row in column.rows))
    mismatches, first = 0, ""
    for at in sorted(mine.keys() | theirs.keys()):
        if at in mine and at in theirs and _same(mine[at], theirs[at], tolerance):
            continue
        mismatches += 1
        if not first:
            left = f"{mine[at]:g}" if at in mine else "no row"
            right = f"{theirs[at].value:g}" if at in theirs else "no row"
            first = f"at {at[0]} µs we have {left}, the library has {right}"
    left_out = sum(row.no_reading for row in column.rows)
    return FieldCheck(key[0], column.log_name, key[1], len(ours), len(column.rows), left_out, mismatches, first)


def cross_check(
    path: Path | str, flight: NormalizedFlight, results: Sequence[DetectorResult], cfg: CrossCheckConfig
) -> CrossCheck:
    """Read ``path`` again with the library alone and compare it with ``flight`` and the faults.

    Two things are compared: every reading the checks used, and every reading quoted as
    evidence for a fault. If the comparison itself fails, the status is ``error``; that is
    not a pass, and it does not stop the report.
    """
    ardupilot = flight.meta.source_format == FORMAT_ARDUPILOT
    package = "pymavlink" if ardupilot else "pyulog"
    library = f"{package} {version(package)}"
    try:
        reference = (_library_ardupilot if ardupilot else _library_px4)(Path(path))
        ours = _our_columns(flight)
        compared = [
            _compare(key, ours.get(key, []), reference.get(key), cfg.relative_tolerance)
            for key in sorted(ours.keys() | reference.keys())
        ]
        quoted = [v for result in results for event in result.events for e in event.evidence for v in e.logged]
        wanted = {(v.field, v.instance, v.t_raw_us) for v in quoted}
        found: dict[tuple[str, int, int], list[_Row]] = defaultdict(list)
        for (field, instance), column in reference.items():
            for row in column.rows:
                if (field, instance, row.t_raw_us) in wanted:
                    found[field, instance, row.t_raw_us].append(row)
        wrong = []
        for value in quoted:
            rows = found[value.field, value.instance, value.t_raw_us]
            if not any(_same(value.value, row, cfg.relative_tolerance) for row in rows):
                seen = ", ".join(f"{row.value:g}" for row in rows) or "no row"
                wrong.append(
                    f"{log_name(flight.meta.source_format, value)} at {value.t_raw_us} µs: "
                    f"we used {value.value:g}, the library has {seen}"
                )
    except Exception as exc:
        logger.exception("The cross-check failed")
        return CrossCheck(STATUS_ERROR, library, reason=f"it stopped with an internal error ({type(exc).__name__}).")
    return CrossCheck(STATUS_RAN, library, tuple(c for c in compared if c is not None), len(quoted), tuple(wrong))
