"""Vibration spike rules (HOW.md 3.3) on small hand-made flights."""

import math
from dataclasses import replace

import pytest

from flight_log_analyzer.config import load_config
from flight_log_analyzer.detectors import detect_vibration_spike
from flight_log_analyzer.models import AccelSeries, ModeChange, VibrationSample
from tests.synthetic.generate import (
    HOME_LAT,
    VibrationFault,
    accel_series,
    make_vibration_flight,
    vibration_rows,
)

CFG = load_config().vibration


def steps(*parts, rate_hz=10, imu=1):
    """VIBE readings from (duration_s, z level, clips per reading) parts, one after the other."""
    rows, i, clips = [], 0, 0
    for duration_s, level, new_clips in parts:
        for _ in range(round(duration_s * rate_hz)):
            clips += new_clips
            rows.append(VibrationSample(i / rate_hz, i * 1_000_000 // rate_hz, imu, 5.0, 5.0, level, clips))
            i += 1
    return rows


def detect(rows=(), cfg=CFG, **options):
    return detect_vibration_spike(make_vibration_flight(rows, **options), cfg)


def run(*parts, cfg=CFG):
    result = detect(steps(*parts), cfg)
    assert (result.status, result.notes) == ("ran", ())
    return result.events


def test_clean_flight_gives_no_events():
    result = detect(vibration_rows(120.0, noise=2.0))
    assert (result.status, result.events, result.notes) == ("ran", (), ())


# --- Vibration rule ---


def test_strong_vibration_is_medium_and_has_every_output_field():
    (event,) = detect(
        steps((10, 5, 0), (3, 45, 0), (10, 5, 0)), modes=[ModeChange(0.0, "LOITER"), ModeChange(9.0, "RTL")]
    ).events
    assert (event.type, event.severity, event.flight_mode) == ("vibration_spike", "medium", "RTL")
    assert (event.start_s, event.end_s, event.duration_s) == (10.0, 13.0, 3.0)
    assert event.lat_deg == pytest.approx(HOME_LAT + 10 * 1e-5)
    assert not math.isnan(event.lon_deg)
    assert event.details == {
        "rule": "vibration",
        "peak_m_s2": 45,
        "axis": "z",
        "imu": 1,
        "clip_count_delta": 0,
        "source": "logged",
        "experimental": False,
        "recovered": True,
    }


@pytest.mark.parametrize("level, found", [(29.9, 0), (30.0, 1)])
def test_threshold_is_inclusive(level, found):
    assert len(run((5, 5, 0), (2, level, 0), (5, 5, 0))) == found


@pytest.mark.parametrize("level, severity", [(60.0, "medium"), (60.1, "high")])
def test_severity_high_above_the_second_threshold(level, severity):
    (event,) = run((5, 5, 0), (2, level, 0), (5, 5, 0))
    assert event.severity == severity


@pytest.mark.parametrize("duration_s, found", [(0.4, 0), (0.5, 1)])
def test_minimum_duration(duration_s, found):
    assert len(run((5, 5, 0), (duration_s, 45, 0), (5, 5, 0))) == found


@pytest.mark.parametrize("axis", ["x", "y", "z"])
def test_every_axis_is_checked(axis):
    (event,) = detect(vibration_rows(20.0, [VibrationFault(5.0, 3.0, 50.0, axis)])).events
    assert event.details["axis"] == axis


def test_thresholds_come_from_the_config():
    parts = (5, 5, 0), (2, 45, 0), (5, 5, 0)
    assert run(*parts, cfg=replace(CFG, threshold_m_s2=50.0)) == ()
    assert run(*parts, cfg=replace(CFG, min_duration_s=3.0)) == ()
    assert run(*parts, cfg=replace(CFG, high_m_s2=40.0))[0].severity == "high"


def test_vibration_until_the_log_ends():
    (event,) = run((5, 5, 0), (3, 45, 0))
    assert event.details["recovered"] is False


# --- Clipping rule ---


def test_one_clip_is_high_even_at_low_vibration():
    (event,) = run((5, 5, 0), (0.1, 5, 3), (5, 5, 0))
    assert (event.severity, event.details["rule"], event.details["clip_count_delta"]) == ("high", "clipping", 3)
    # The clip happened somewhere between the reading before (4.9 s) and this one.
    assert (event.start_s, event.end_s) == (4.9, 5.0)


def test_clipping_during_vibration_is_one_event():
    (event,) = run((5, 5, 0), (2, 45, 0), (1, 45, 2), (5, 5, 0))
    assert (event.start_s, event.end_s) == (5.0, 8.0)
    assert (event.severity, event.details["rule"], event.details["clip_count_delta"]) == ("high", "both", 20)


def test_clips_before_the_log_started_do_not_count():
    rows = [replace(s, clip_count=500.0) for s in steps((10, 5, 0))]
    assert detect(rows).events == ()


def test_clip_counter_restart_does_not_count():
    rows = [replace(s, clip_count=500.0 if s.t_s < 5 else 0.0) for s in steps((10, 5, 0))]
    assert detect(rows).events == ()


@pytest.mark.parametrize("gap_s, events", [(1.0, 1), (1.1, 2)])
def test_periods_close_together_are_merged(gap_s, events):
    assert len(run((5, 5, 0), (2, 45, 0), (gap_s, 5, 0), (2, 45, 0), (5, 5, 0))) == events


# --- Several IMUs and missing data ---


def test_two_imus_give_one_event_naming_the_worst():
    weak, strong = steps((5, 5, 0), (2, 40, 0), (5, 5, 0)), steps((5, 5, 0), (3, 55, 0), (4, 5, 0), imu=2)
    (event,) = detect(sorted([*weak, *strong], key=lambda s: s.t_s)).events
    assert (event.duration_s, event.details["imu"], event.details["peak_m_s2"]) == (3.0, 2, 55)


def test_no_data_is_skipped_not_passed():
    result = detect()
    assert (result.status, result.events) == ("skipped", ())
    assert "not run" in result.reason


def test_only_unusable_readings_is_skipped():
    rows = [replace(s, vib_x=math.nan, vib_y=math.nan, vib_z=math.nan) for s in steps((5, 5, 0))]
    assert detect(rows).status == "skipped"


def test_missing_clip_count_gives_a_note():
    result = detect([replace(s, clip_count=math.nan) for s in steps((5, 5, 0), (2, 45, 0), (5, 5, 0))])
    assert len(result.events) == 1
    assert "clipping was not checked" in result.notes[0]


def test_imu_without_vibration_levels_gives_a_note():
    """ArduPilot boards with little memory log 0 for every accelerometer but the first."""
    rows = [replace(s, vib_x=0.0, vib_y=0.0, vib_z=0.0) for s in steps((5, 5, 0))]
    assert "only clipping was checked" in detect(rows).notes[0]


# --- Computed from raw accelerometer readings (PX4) ---


def test_computed_level_matches_the_injected_shaking():
    (event,) = detect(accel=accel_series(30.0, [VibrationFault(10.0, 8.0, 45.0, "y")])).events
    assert event.details["peak_m_s2"] == pytest.approx(45.0, rel=0.05)
    assert (event.details["axis"], event.severity) == ("y", "medium")


def test_computed_vibration_is_marked_experimental():
    result = detect(accel=accel_series(30.0, [VibrationFault(10.0, 8.0, 45.0)]))
    assert result.notes[0].startswith("EXPERIMENTAL")
    assert (result.events[0].details["experimental"], result.events[0].details["source"]) == (True, "computed")


def test_gravity_and_slow_movement_are_not_vibration():
    result = detect(accel=accel_series(60.0))
    assert (result.status, result.events) == ("ran", ())


def test_computed_clipping():
    (event,) = detect(accel=accel_series(30.0, [VibrationFault(10.0, 2.0, 10.0, clips=1)])).events
    assert (event.severity, event.details["rule"]) == ("high", "clipping")
    assert event.start_s == pytest.approx(10.0, abs=0.01)


def test_accelerometer_without_clipping_field_gives_a_note():
    result = detect(accel=replace(accel_series(10.0), clipped=None))
    assert any("clipping was not checked" in n for n in result.notes)


def test_slow_accelerometer_logging_is_skipped():
    result = detect(accel=accel_series(30.0, rate_hz=50.0))
    assert result.status == "skipped"
    assert "too far apart" in result.reason


def test_single_accelerometer_reading_is_skipped():
    assert detect(accel=AccelSeries([0.0], [0.0], [0.0], [-9.8], [0])).status == "skipped"
