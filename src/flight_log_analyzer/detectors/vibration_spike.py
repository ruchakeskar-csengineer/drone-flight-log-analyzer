"""Vibration spike detector (HOW.md 3.3).

Two rules:

- Vibration: any axis at or above ``threshold_m_s2`` for at least ``min_duration_s``.
- Clipping: the accelerometer hit its maximum reading ("clipped") since the reading before.

ArduPilot logs vibration levels itself (VIBE messages). PX4 does not, so for PX4
they are computed here from the raw accelerometer readings. That result is
marked experimental, because it is not the same measurement as ArduPilot's.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from ..config import VibrationConfig
from ..models import (
    STATUS_RAN,
    STATUS_SKIPPED,
    AccelSeries,
    DetectorResult,
    Event,
    NormalizedFlight,
    VibrationSample,
)

DETECTOR_NAME = "vibration_spike"

RULE_VIBRATION = "vibration"
RULE_CLIPPING = "clipping"

SOURCE_LOGGED = "logged"
SOURCE_COMPUTED = "computed"

AXES = ("x", "y", "z")


@dataclass(frozen=True)
class _Stream:
    """Vibration levels of one IMU. ``new_clips`` counts clips since the reading before."""

    imu: int
    t_s: Sequence[float]
    levels: Sequence[tuple[float, float, float]]
    new_clips: Sequence[int]


@dataclass(frozen=True)
class _Span:
    """A flagged period. ``recovered`` is False when the log ended first."""

    start_s: float
    end_s: float
    recovered: bool
    rules: frozenset[str]


def _high_pass(t_s: Sequence[float], values: Sequence[float], cutoff_hz: float) -> list[float]:
    """Remove slow changes (gravity, normal manoeuvres) with a first-order high-pass filter.

    This is the bilinear form of the filter. The simpler form reads about 7% too low
    for shaking near 100 Hz when there are only 200 readings per second.
    """
    filtered = [0.0]
    for i in range(1, len(values)):
        k = math.pi * cutoff_hz * (t_s[i] - t_s[i - 1])
        keep = max(1 - k, 0.0) / (1 + k)  # 0 after a gap: start again
        filtered.append(keep * filtered[-1] + (values[i] - values[i - 1]) / (1 + k))
    return filtered


def _moving_rms(t_s: Sequence[float], values: Sequence[float], window_s: float) -> list[float]:
    """Return the RMS (typical size, ignoring sign) over a window centred on each reading."""
    half_s = window_s / 2
    rms: list[float] = []
    total, first, end = 0.0, 0, 0
    for t in t_s:
        while end < len(t_s) and t_s[end] <= t + half_s:
            total += values[end] ** 2
            end += 1
        while t_s[first] < t - half_s:
            total -= values[first] ** 2
            first += 1
        rms.append(math.sqrt(max(total, 0.0) / (end - first)))
    return rms


def _computed_stream(accel: AccelSeries, cfg: VibrationConfig) -> _Stream:
    """Compute vibration levels from raw accelerometer readings (PX4)."""
    x, y, z = (
        _moving_rms(accel.t_s, _high_pass(accel.t_s, axis, cfg.px4_highpass_hz), cfg.px4_rms_window_s)
        for axis in (accel.x, accel.y, accel.z)
    )
    clips = accel.clipped if accel.clipped is not None else [0] * len(accel.t_s)
    return _Stream(1, accel.t_s, list(zip(x, y, z)), clips)


def _logged_stream(imu: int, samples: Sequence[VibrationSample]) -> _Stream:
    """Use the levels in the log (ArduPilot) and turn its running clip total into increases."""
    new_clips = [0]
    for before, now in zip(samples, samples[1:]):
        # A total that goes down means the counter restarted, not negative clips.
        rise = now.clip_count - before.clip_count
        new_clips.append(int(rise) if rise > 0 else 0)
    return _Stream(imu, [s.t_s for s in samples], [(s.vib_x, s.vib_y, s.vib_z) for s in samples], new_clips)


def _vibration_spans(stream: _Stream, cfg: VibrationConfig) -> list[_Span]:
    """Runs of readings at or above the threshold that last long enough."""
    spans: list[_Span] = []
    start_s: float | None = None

    def close(end_s: float, recovered: bool) -> None:
        # Rounding removes floating-point noise; log times are whole microseconds.
        if start_s is not None and round(end_s - start_s, 6) >= cfg.min_duration_s:
            spans.append(_Span(start_s, end_s, recovered, frozenset({RULE_VIBRATION})))

    for t, levels in zip(stream.t_s, stream.levels):
        if any(level >= cfg.threshold_m_s2 for level in levels):
            start_s = t if start_s is None else start_s
        else:
            close(t, recovered=True)
            start_s = None
    close(stream.t_s[-1], recovered=False)
    return spans


def _clipping_spans(stream: _Stream) -> list[_Span]:
    """One span per clip increase. The clip happened between the reading before and this one."""
    last = len(stream.t_s) - 1
    return [
        _Span(stream.t_s[max(i - 1, 0)], stream.t_s[i], i < last, frozenset({RULE_CLIPPING}))
        for i, clips in enumerate(stream.new_clips)
        if clips > 0
    ]


def _merge(spans: Sequence[_Span], gap_s: float) -> list[_Span]:
    """Join spans at most ``gap_s`` apart, from any rule and any IMU, into one event."""
    merged: list[_Span] = []
    for span in sorted(spans, key=lambda s: s.start_s):
        if merged and round(span.start_s - merged[-1].end_s, 6) <= gap_s:
            last = merged[-1]
            merged[-1] = _Span(
                last.start_s,
                max(last.end_s, span.end_s),
                last.recovered and span.recovered,
                last.rules | span.rules,
            )
        else:
            merged.append(span)
    return merged


def _build_event(
    flight: NormalizedFlight, streams: Sequence[_Stream], source: str, span: _Span, cfg: VibrationConfig
) -> Event:
    peak, peak_axis, peak_imu, clips = -math.inf, "", 0, 0
    for stream in streams:
        first, end = bisect_left(stream.t_s, span.start_s), bisect_right(stream.t_s, span.end_s)
        clips += sum(stream.new_clips[first:end])
        for levels in stream.levels[first:end]:
            for axis, level in zip(AXES, levels):
                if level > peak:
                    peak, peak_axis, peak_imu = level, axis, stream.imu
    lat_deg, lon_deg = flight.position_at(span.start_s)
    return Event(
        type=DETECTOR_NAME,
        start_s=span.start_s,
        end_s=span.end_s,
        duration_s=round(span.end_s - span.start_s, 6),
        severity="high" if clips > 0 or peak > cfg.high_m_s2 else "medium",
        lat_deg=lat_deg,
        lon_deg=lon_deg,
        flight_mode=flight.mode_at(span.start_s),
        details={
            "rule": "both" if len(span.rules) > 1 else next(iter(span.rules)),
            "peak_m_s2": peak if peak_axis else math.nan,
            "axis": peak_axis,
            "imu": peak_imu,  # the IMU with the peak, counted from 1
            "clip_count_delta": clips,
            "source": source,  # "logged" (ArduPilot) or "computed" (PX4)
            "experimental": source == SOURCE_COMPUTED,
            # False = the log ended first, so the real event may be longer.
            "recovered": span.recovered,
        },
    )


def _skipped(reason: str) -> DetectorResult:
    return DetectorResult(DETECTOR_NAME, STATUS_SKIPPED, f"{reason}; vibration check not run.")


def detect_vibration_spike(flight: NormalizedFlight, cfg: VibrationConfig) -> DetectorResult:
    """Find periods of strong vibration and accelerometer clipping.

    Uses the vibration levels in the log if there are any (ArduPilot), otherwise
    computes them from raw accelerometer readings (PX4, experimental). Returns
    ``skipped`` with a reason when the log has neither.
    """
    notes: list[str] = []
    streams: list[_Stream] = []
    if flight.vibration:
        source = SOURCE_LOGGED
        for imu in sorted({s.imu for s in flight.vibration}):
            rows = [s for s in flight.vibration if s.imu == imu]
            samples = [s for s in rows if not all(math.isnan(v) for v in (s.vib_x, s.vib_y, s.vib_z))]
            if not samples:
                notes.append(f"IMU {imu} not checked: no usable vibration readings.")
                continue
            if all(s.vib_x == s.vib_y == s.vib_z == 0 for s in samples):
                notes.append(f"IMU {imu}: vibration levels are always 0, so only clipping was checked.")
            if all(math.isnan(s.clip_count) for s in samples):
                notes.append(f"IMU {imu}: no clip count in this log, so clipping was not checked.")
            streams.append(_logged_stream(imu, samples))
        if not streams:
            return _skipped("Vibration data has no usable readings")
    elif flight.accel is not None and len(flight.accel.t_s) > 1:
        source = SOURCE_COMPUTED
        accel = flight.accel
        spacing_s = median(b - a for a, b in zip(accel.t_s, accel.t_s[1:]))
        if spacing_s <= 0 or 1 / spacing_s < cfg.px4_min_rate_hz:
            return _skipped(
                f"Accelerometer readings are too far apart ({spacing_s:.3f} s) to compute vibration from"
            )
        notes.append(
            "EXPERIMENTAL: this log has no ready-made vibration levels, so they were computed from the "
            "accelerometer. They can read lower than ArduPilot's, because fast shaking is partly "
            "averaged out before it is logged."
        )
        if accel.clipped is None:
            notes.append("No clipping information in this log, so clipping was not checked.")
        streams.append(_computed_stream(accel, cfg))
    else:
        return _skipped("No vibration or accelerometer data in this log")

    spans = [span for stream in streams for span in _vibration_spans(stream, cfg) + _clipping_spans(stream)]
    events = [_build_event(flight, streams, source, span, cfg) for span in _merge(spans, cfg.merge_gap_s)]
    return DetectorResult(DETECTOR_NAME, STATUS_RAN, events=tuple(events), notes=tuple(notes))
