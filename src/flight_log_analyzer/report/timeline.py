"""The timeline: one row (lane) per check on a shared time axis, drawn as SVG.

SVG is a text format for drawings that browsers show directly, so no plotting
library is needed. Severity is shown by color, bar height and a letter, so it
still reads in black and white.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from html import escape

from ..analysis import BATTERY, GPS, VIBRATION, FlightAnalysis
from ..models import STATUS_RAN, NormalizedFlight
from .fault_list import CHECK_NAMES, FaultRow

SEVERITY_COLORS = {"low": "#fbb315", "medium": "#f18a59", "high": "#dc3c3d"}

# Drawing sizes in SVG units.
_WIDTH, _LEFT, _RIGHT, _TOP = 960, 130, 20, 34
_LANE_H = 58
_BAR_H = {"low": 14, "medium": 22, "high": 30}
_MIN_BAR_W = 4  # a very short event must still be visible
_LABEL_W = 24  # room one event label needs


def data_span(flight: NormalizedFlight, check: str) -> tuple[float, float] | None:
    """First and last time of the readings ``check`` uses, or None if there are none."""
    if check == GPS:
        times = [s.t_s for s in flight.gps]
    elif check == BATTERY:
        times = [s.t_s for s in flight.battery]
    else:
        times = [s.t_s for s in flight.vibration] or (list(flight.accel.t_s) if flight.accel is not None else [])
    return (min(times), max(times)) if times else None


def flight_span(flight: NormalizedFlight) -> tuple[float, float] | None:
    """Time range covered by the readings of any check.

    The log's own duration is not used: one odd record can stretch it (the PX4
    1.11.2 sample has 6.5 s of sensor data and one record at 1174 s).
    """
    spans = [s for s in (data_span(flight, check) for check in CHECK_NAMES) if s is not None]
    return (min(s[0] for s in spans), max(s[1] for s in spans)) if spans else None


def _tick_step(length_s: float) -> float:
    """A round step (1, 2 or 5 times a power of ten) that gives at most about 10 ticks."""
    raw = length_s / 10
    power = 10 ** math.floor(math.log10(raw))
    return next(m * power for m in (1, 2, 5, 10) if m * power >= raw)


def build_timeline(analysis: FlightAnalysis, rows: Sequence[FaultRow]) -> str:
    """Return the timeline as an ``<svg>`` element, or "" if the log has no readings at all.

    The grey line in a lane shows where that check had readings. A check that did
    not run gets a dashed line and says so, so it cannot be mistaken for a pass.
    """
    span = flight_span(analysis.flight)
    if span is None:
        return ""
    start, end = span
    length = max(end - start, 1e-3)
    plot_w = _WIDTH - _LEFT - _RIGHT
    bottom = _TOP + _LANE_H * len(analysis.results)

    def x(t_s: float) -> float:
        return _LEFT + (t_s - start) / length * plot_w

    out = [
        f'<svg viewBox="0 0 {_WIDTH} {bottom + 44}" role="img" aria-label="Timeline of faults, one row per check" '
        'font-family="system-ui, sans-serif" font-size="13" fill="#191919">'
    ]
    step = _tick_step(length)
    decimals = max(0, -math.floor(math.log10(step)))
    for i in range(math.ceil(start / step), math.floor(end / step) + 1):
        tick_x = x(i * step)
        out.append(
            f'<line x1="{tick_x:.1f}" x2="{tick_x:.1f}" y1="{_TOP}" y2="{bottom}" stroke="#e7e7e7"/>'
            f'<text x="{tick_x:.1f}" y="{bottom + 18}" text-anchor="middle" fill="#666666">{i * step:.{decimals}f}</text>'
        )
    out.append(
        f'<text x="{_LEFT + plot_w / 2}" y="{bottom + 38}" text-anchor="middle" fill="#666666">'
        "Seconds since the log started</text>"
    )

    for lane, result in enumerate(analysis.results):
        y = _TOP + _LANE_H * lane + _LANE_H - 18  # the lane's base line; bars stand on it
        out.append(f'<text x="{_LEFT - 12}" y="{y}" text-anchor="end">{CHECK_NAMES[result.detector]}</text>')
        if result.status != STATUS_RAN:
            out.append(
                f'<line x1="{_LEFT}" x2="{_LEFT + plot_w}" y1="{y}" y2="{y}" stroke="#c2c2c2" stroke-dasharray="4 6"/>'
                f'<text x="{_LEFT + 6}" y="{y - 8}" fill="#666666">Check not run ({escape(result.status)})</text>'
            )
            continue
        covered = data_span(analysis.flight, result.detector)
        if covered is not None:
            out.append(
                f'<line x1="{x(covered[0]):.1f}" x2="{x(covered[1]):.1f}" y1="{y}" y2="{y}" '
                'stroke="#c2c2c2" stroke-width="2"/>'
            )
        last_label_x = -math.inf
        for row in (r for r in rows if r.event.type == result.detector):
            event = row.event
            width = max(x(event.end_s) - x(event.start_s), _MIN_BAR_W)
            left = min(x(event.start_s), _LEFT + plot_w - width)
            height = _BAR_H[event.severity]
            tip = f"{row.number}. {row.check}, {event.severity}, {event.start_s:.1f} s to {event.end_s:.1f} s. {row.description}"
            out.append(
                f'<g><title>{escape(tip)}</title><rect x="{left:.1f}" y="{y - height}" width="{width:.1f}" '
                f'height="{height}" rx="2" fill="{SEVERITY_COLORS[event.severity]}" stroke="#ffffff"/></g>'
            )
            # Leave out a label that would cover the one before it; the list has them all.
            label_x = left + width / 2
            if label_x - last_label_x >= _LABEL_W + 6 * len(str(row.number)):
                out.append(
                    f'<text x="{label_x:.1f}" y="{y - height - 4}" text-anchor="middle" font-size="12">'
                    f"{row.number}{event.severity[0].upper()}</text>"
                )
                last_label_x = label_x
    out.append("</svg>")
    return "".join(out)
