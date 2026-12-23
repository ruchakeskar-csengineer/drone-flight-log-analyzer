"""Battery sag detector (HOW.md 3.2).

Two rules, both on per-cell voltage while the motors draw current ("under load"):

- Rule A, low voltage: below ``low_cell_v`` for at least ``min_duration_s``.
- Rule B, sudden drop: a fall of ``sag_drop_cell_v`` or more within ``sag_window_s``.

When both rules flag the same moment, they are reported as one event.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import median, mode

from ..config import BatterySagConfig
from ..models import (
    STATUS_RAN,
    STATUS_SKIPPED,
    BatterySample,
    DetectorResult,
    Event,
    Evidence,
    LoggedValue,
    NormalizedFlight,
    SeverityReason,
    worst_severity,
)

DETECTOR_NAME = "battery_sag"

RULE_LOW = "low_voltage"
RULE_DROP = "sag_drop"


class CellCountError(ValueError):
    """The number of battery cells is missing or not a positive whole number."""


@dataclass(frozen=True)
class _Reading:
    t_s: float
    cell_v: float
    current_a: float
    under_load: bool
    t_raw_us: int
    voltage_v: float  # of the whole pack, as logged


@dataclass(frozen=True)
class _Span:
    """A flagged period. ``recovered`` is False when the log ended first.

    ``low_s`` is the longest time Rule A flagged without a break. ``drop`` holds the readings
    before and after the first sudden drop. Both are kept to explain the event.
    """

    start_s: float
    end_s: float
    recovered: bool
    rules: frozenset[str]
    low_s: float = 0.0
    drop: tuple[_Reading, _Reading] | None = None


def _entered_count(cell_count: int | Mapping[int, int] | None, battery_id: int) -> int | None:
    """Return the cell count the user entered for this battery, or None if there is none."""
    count = cell_count.get(battery_id) if isinstance(cell_count, Mapping) else cell_count
    if count is None:
        return None
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise CellCountError(f"Battery {battery_id}: cell count must be a whole number above 0, got {count!r}.")
    return count


def _logged_count(samples: Sequence[BatterySample]) -> int | None:
    """Return the cell count the log gives for this battery (the most common value), or None."""
    counts = [s.cell_count for s in samples if s.cell_count is not None]
    return mode(counts) if counts else None


def _low_voltage_spans(readings: Sequence[_Reading], cfg: BatterySagConfig) -> list[_Span]:
    """Rule A: runs of low readings under load that last long enough."""
    spans: list[_Span] = []
    start_s: float | None = None

    def close(end_s: float, recovered: bool) -> None:
        # Rounding removes floating-point noise; log times are whole microseconds.
        if start_s is not None and round(end_s - start_s, 6) >= cfg.min_duration_s:
            spans.append(_Span(start_s, end_s, recovered, frozenset({RULE_LOW}), low_s=round(end_s - start_s, 6)))

    for reading in readings:
        if reading.under_load and reading.cell_v < cfg.low_cell_v:
            start_s = reading.t_s if start_s is None else start_s
        else:
            close(reading.t_s, recovered=True)
            start_s = None
    if readings:
        close(readings[-1].t_s, recovered=False)
    return spans


def _drop_v(before: _Reading, after: _Reading) -> float:
    return round(before.cell_v - after.cell_v, 6)


def _sudden_drop_spans(readings: Sequence[_Reading], cfg: BatterySagConfig) -> list[_Span]:
    """Rule B: from the reading where the drop is reached until it is regained or the load ends.

    Only readings under load are compared, so the normal dip when the motors
    start from idle does not count.
    """
    spans: list[_Span] = []
    window: list[_Reading] = []
    start_s: float | None = None
    before: _Reading | None = None  # the reading before the drop that is open now
    drop: tuple[_Reading, _Reading] | None = None

    def close(end_s: float, recovered: bool) -> None:
        if start_s is not None:
            spans.append(_Span(start_s, end_s, recovered, frozenset({RULE_DROP}), drop=drop))

    for reading in readings:
        if not reading.under_load:
            close(reading.t_s, recovered=True)
            start_s, window = None, []
            continue
        window = [r for r in window if reading.t_s - r.t_s <= cfg.sag_window_s] + [reading]
        if start_s is None or before is None:
            before = max(window, key=lambda r: r.cell_v)
        dropped = _drop_v(before, reading) >= cfg.sag_drop_cell_v
        if dropped and start_s is None:
            start_s, drop = reading.t_s, (before, reading)
        elif not dropped and start_s is not None:
            close(reading.t_s, recovered=True)
            start_s = None
    if readings:
        close(readings[-1].t_s, recovered=False)
    return spans


def _merge(spans: Sequence[_Span]) -> list[_Span]:
    """Join overlapping spans, so one sag seen by both rules is one event."""
    merged: list[_Span] = []
    for span in sorted(spans, key=lambda s: s.start_s):
        if merged and span.start_s < merged[-1].end_s:
            last = merged[-1]
            merged[-1] = _Span(
                last.start_s,
                max(last.end_s, span.end_s),
                last.recovered and span.recovered,
                last.rules | span.rules,
                max(last.low_s, span.low_s),
                last.drop or span.drop,
            )
        else:
            merged.append(span)
    return merged


def _pack_voltage(battery_id: int, reading: _Reading) -> LoggedValue:
    return LoggedValue("battery.voltage_v", reading.t_raw_us, reading.voltage_v, battery_id)


def _evidence(
    battery_id: int, cells: int, span: _Span, lowest: _Reading, has_current: bool, cfg: BatterySagConfig
) -> tuple[Evidence, ...]:
    """The comparisons behind one sag: Rule A at its lowest reading, Rule B at the moment of the drop."""
    evidence = []

    def under_load(reading: _Reading) -> None:
        if has_current:
            logged = (LoggedValue("battery.current_a", reading.t_raw_us, reading.current_a, battery_id),)
            evidence.append(
                Evidence(
                    "Current (motors under load)", reading.current_a, ">=", cfg.min_current_a,
                    "battery_sag.min_current_a", reading.t_s, "A", logged,
                )
            )  # fmt: skip

    if RULE_LOW in span.rules:
        evidence.append(
            Evidence(
                "Lowest voltage per cell", lowest.cell_v, "<", cfg.low_cell_v, "battery_sag.low_cell_v", lowest.t_s,
                "V", (_pack_voltage(battery_id, lowest),), f"{lowest.voltage_v:.2f} V ÷ {cells} cells",
            )
        )  # fmt: skip
        under_load(lowest)
        evidence.append(
            Evidence(
                "Time at low voltage", span.low_s, ">=", cfg.min_duration_s, "battery_sag.min_duration_s", span.start_s,
                "s", how="longest stretch without a break",
            )
        )  # fmt: skip
    if span.drop is not None:
        before, after = span.drop
        evidence.append(
            Evidence(
                "Sudden drop per cell", _drop_v(before, after), ">=", cfg.sag_drop_cell_v,
                "battery_sag.sag_drop_cell_v", after.t_s, "V",
                (_pack_voltage(battery_id, before), _pack_voltage(battery_id, after)),
                f"({before.voltage_v:.2f} V − {after.voltage_v:.2f} V) ÷ {cells} cells",
            )
        )  # fmt: skip
        evidence.append(
            Evidence(
                "Time between the two readings", round(after.t_s - before.t_s, 6), "<=", cfg.sag_window_s,
                "battery_sag.sag_window_s", before.t_s, "s",
            )
        )  # fmt: skip
        under_load(after)
    return tuple(evidence)


def _severity(span: _Span, min_cell_v: float, cfg: BatterySagConfig) -> tuple[str, tuple[SeverityReason, ...]]:
    """The worst severity of every finding that applies, and the findings that gave it."""
    found = []
    if min_cell_v < cfg.critical_cell_v:
        text = f"the lowest voltage, {min_cell_v:.3f} V per cell, is below {cfg.critical_cell_v:g} V"
        keys = ("battery_sag.critical_cell_v", "battery_sag.severity_critical")
        found.append((cfg.severity_critical, SeverityReason(text, keys)))
    if RULE_LOW in span.rules:
        reason = SeverityReason("the low-voltage rule fired", ("battery_sag.severity_low_voltage",))
        found.append((cfg.severity_low_voltage, reason))
    if RULE_DROP in span.rules:
        reason = SeverityReason("the sudden-drop rule fired", ("battery_sag.severity_sag_drop",))
        found.append((cfg.severity_sag_drop, reason))
    worst = worst_severity(level for level, _ in found)
    return worst, tuple(reason for level, reason in found if level == worst)


def _build_event(
    flight: NormalizedFlight,
    battery_id: int,
    cells: int,
    cell_count_source: str,
    readings: Sequence[_Reading],
    span: _Span,
    has_current: bool,
    cfg: BatterySagConfig,
) -> Event:
    inside = [
        r for r in readings if span.start_s <= r.t_s and (r.t_s < span.end_s or not span.recovered)
    ]
    lowest = min(inside, key=lambda r: r.cell_v)
    min_cell_v = lowest.cell_v
    currents = [r.current_a for r in inside if not math.isnan(r.current_a)]
    severity, severity_reasons = _severity(span, min_cell_v, cfg)
    lat_deg, lon_deg = flight.position_at(span.start_s)
    return Event(
        type=DETECTOR_NAME,
        start_s=span.start_s,
        end_s=span.end_s,
        duration_s=round(span.end_s - span.start_s, 6),
        severity=severity,
        lat_deg=lat_deg,
        lon_deg=lon_deg,
        flight_mode=flight.mode_at(span.start_s),
        details={
            "battery_id": battery_id,
            "cell_count": cells,
            "cell_count_source": cell_count_source,  # "log" or "entered"
            "rule": "both" if len(span.rules) > 1 else next(iter(span.rules)),
            "min_cell_v": min_cell_v,
            "peak_current_a": max(currents) if currents else math.nan,
            # False = the log ended first, so the real sag may be longer.
            "recovered": span.recovered,
        },
        evidence=_evidence(battery_id, cells, span, lowest, has_current, cfg),
        severity_reasons=severity_reasons,
    )


def _to_readings(
    samples: Sequence[BatterySample], cells: int, has_current: bool, cfg: BatterySagConfig
) -> list[_Reading]:
    """Convert to per-cell voltage. A reading that cannot be judged is left out."""
    return [
        _Reading(
            s.t_s,
            s.voltage_v / cells,
            s.current_a,
            not has_current or s.current_a >= cfg.min_current_a,
            s.t_raw_us,
            s.voltage_v,
        )
        for s in samples
        if not (has_current and math.isnan(s.current_a))
    ]


def detect_battery_sag(
    flight: NormalizedFlight, cfg: BatterySagConfig, cell_count: int | Mapping[int, int] | None = None
) -> DetectorResult:
    """Find low voltage under load and sudden voltage drops, for every battery in the log.

    The number of cells in series comes from the log when the log has it (PX4).
    ``cell_count`` is the fallback for logs without it (ArduPilot): one number for
    all batteries, or ``{battery_id: cells}`` when they differ. If both are there and
    disagree, the log is used and a note says so. The count is never guessed.

    Without current readings only Rule A runs, on voltage alone, and a note says so.
    Returns ``skipped`` with a reason when no battery could be checked.

    Raises:
        CellCountError: a battery's cell count is neither in the log nor entered, or the entered one is invalid.
    """
    if not flight.battery:
        return DetectorResult(DETECTOR_NAME, STATUS_SKIPPED, "No battery data in this log; battery check not run.")

    events: list[Event] = []
    notes: list[str] = []
    not_checked: list[str] = []
    ran = False
    for battery_id in sorted({s.battery_id for s in flight.battery}):
        samples = [s for s in flight.battery if s.battery_id == battery_id and not math.isnan(s.voltage_v)]
        if not samples:
            not_checked.append(f"Battery {battery_id} not checked: no usable voltage readings.")
            continue
        entered, logged = _entered_count(cell_count, battery_id), _logged_count(samples)
        cells = logged if logged is not None else entered
        if cells is None:
            raise CellCountError(
                f"Battery {battery_id}: this log does not give the number of cells, so it must be entered "
                "(for example 4 for a 4S pack). It is not guessed from the voltage, because a wrong guess "
                "gives wrong results."
            )
        source = "entered" if logged is None else "log"
        typical_v = median(s.voltage_v for s in samples) / cells
        if typical_v > cfg.max_cell_v:
            not_checked.append(
                f"Battery {battery_id} not checked: {cells} cells (from the "
                f"{'log' if source == 'log' else 'value entered'}) would mean {typical_v:.2f} V per cell, "
                "which is too high. Check the cell count."
            )
            continue

        ran = True
        if source == "log" and entered is not None and entered != logged:
            notes.append(
                f"Battery {battery_id}: the log says {logged} cells but {entered} was entered. "
                "The log's value was used."
            )
        # A sensor that never reads above 0 is the same as no sensor (HOW.md 3.2).
        has_current = any(s.current_a > 0 for s in samples)
        readings = _to_readings(samples, cells, has_current, cfg)
        spans = _low_voltage_spans(readings, cfg)
        if has_current:
            spans += _sudden_drop_spans(readings, cfg)
        else:
            notes.append(
                f"Battery {battery_id}: no current data, so only the low-voltage rule ran, "
                "without checking for load. The sudden-drop rule did not run."
            )
        events += [
            _build_event(flight, battery_id, cells, source, readings, span, has_current, cfg) for span in _merge(spans)
        ]

    if not ran:
        return DetectorResult(DETECTOR_NAME, STATUS_SKIPPED, " ".join(not_checked))
    events.sort(key=lambda e: e.start_s)
    return DetectorResult(DETECTOR_NAME, STATUS_RAN, events=tuple(events), notes=tuple(not_checked + notes))
