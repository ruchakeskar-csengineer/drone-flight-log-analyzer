"""Vibration bursts injected at known times must be found with the right timing (ROADMAP M4)."""

import random

import pytest

from flight_log_analyzer.config import load_config
from flight_log_analyzer.detectors import detect_vibration_spike
from flight_log_analyzer.parser import load_flight
from tests.synthetic.generate import (
    VibrationFault,
    accel_series,
    gps_rows,
    inject_px4_vibration,
    load_expected,
    make_vibration_flight,
    vibration_rows,
    write_bin,
)

CONFIG = load_config()
START_TOLERANCE_S = 0.5  # HOW.md section 5
DURATION_TOLERANCE = 0.10


def analyze(path):
    flight = load_flight(path, CONFIG.parser.gap_warning_s)
    return flight, detect_vibration_spike(flight, CONFIG.vibration)


@pytest.mark.parametrize("old_vibe", [False, True])
def test_two_bursts_through_a_bin_file(tmp_path, old_vibe):
    """File -> parser -> detector, for the VIBE layout before and after ArduPilot 4.1."""
    expected = load_expected()
    wanted = expected["vibration_faults"]
    faults = [VibrationFault(f["start_s"], f["duration_s"], f["level_m_s2"], f["axis"], f["clips"]) for f in wanted]
    duration_s, rate_hz = expected["flight_duration_s"], expected["vibration_rate_hz"]
    vibration = vibration_rows(duration_s, faults, rate_hz, imu=1 if old_vibe else 2)
    if not old_vibe:
        vibration += vibration_rows(duration_s, rate_hz=rate_hz, imu=1)
    path = write_bin(
        tmp_path / "bursts.bin", gps_rows(duration_s, []), modes=((0.0, 5), (100.0, 6)),
        vibration=vibration, old_vibe=old_vibe,
    )  # fmt: skip

    flight, result = analyze(path)
    assert (result.status, result.notes) == ("ran", ())
    assert not any("Vibration" in w for w in flight.meta.warnings)
    assert len(result.events) == len(wanted)
    for event, want in zip(result.events, wanted):
        assert event.start_s == pytest.approx(want["start_s"], abs=START_TOLERANCE_S)
        assert event.duration_s == pytest.approx(want["duration_s"], rel=DURATION_TOLERANCE)
        assert event.details["peak_m_s2"] == pytest.approx(want["level_m_s2"], rel=0.02)
        assert event.details["axis"] == want["axis"]
        assert event.details["imu"] == (1 if old_vibe else 2)
        assert event.details["rule"] == want["rule"]
        assert (event.details["clip_count_delta"] > 0) == (want["clips"] > 0)
        assert event.severity == want["severity"]
        assert event.flight_mode == ("LOITER" if want["start_s"] < 100 else "RTL")


def test_clean_bin_file_gives_no_events(tmp_path):
    path = write_bin(tmp_path / "clean.bin", gps_rows(60.0, []), vibration=vibration_rows(60.0, noise=2.0))
    _, result = analyze(path)
    assert (result.status, result.events, result.notes) == ("ran", (), ())


def test_bin_file_without_vibe_messages_is_skipped(tmp_path):
    _, result = analyze(write_bin(tmp_path / "no_vibe.bin", gps_rows(30.0, [])))
    assert result.status == "skipped"


def test_vibration_gap_gives_a_warning(tmp_path):
    rows = [r for r in vibration_rows(30.0) if not 10.0 < r.t_s < 15.0]
    flight, _ = analyze(write_bin(tmp_path / "gap.bin", gps_rows(30.0, []), vibration=rows))
    assert any(w.startswith("Vibration (IMU 1): no messages from 10.0 s") for w in flight.meta.warnings)


def random_burst(rng, shortest_s, longest_s):
    """A burst well above the 30 m/s^2 threshold, at a random time, on a random axis."""
    return VibrationFault(rng.uniform(10, 20), rng.uniform(shortest_s, longest_s), rng.uniform(40, 100), rng.choice("xyz"))


def score(flights_and_faults):
    """Return (number found, number with the right duration), and fail on any extra event."""
    found = right_duration = 0
    for flight, fault in flights_and_faults:
        events = detect_vibration_spike(flight, CONFIG.vibration).events
        assert len(events) <= 1
        if events and abs(events[0].start_s - fault.start_s) <= START_TOLERANCE_S:
            found += 1
            right_duration += abs(events[0].duration_s - fault.duration_s) <= DURATION_TOLERANCE * fault.duration_s
    return found, right_duration


def test_random_bursts_in_ardupilot_style_readings():
    rng = random.Random(42)
    faults = [random_burst(rng, 2, 20) for _ in range(200)]
    flights = [
        make_vibration_flight(vibration_rows(50.0, [f], noise=2.0, jitter_s=0.01, seed=i))
        for i, f in enumerate(faults)
    ]
    found, right_duration = score(zip(flights, faults))
    assert found >= 190  # 95%, ROADMAP M4
    assert right_duration >= 190


def test_random_bursts_in_px4_style_readings():
    rng = random.Random(42)
    faults = [random_burst(rng, 2, 20) for _ in range(200)]
    flights = [
        make_vibration_flight(accel=accel_series(45.0, [f], shake_hz=rng.uniform(20, 90), seed=i))
        for i, f in enumerate(faults)
    ]
    found, right_duration = score(zip(flights, faults))
    assert found >= 190  # 95%, ROADMAP M4
    assert right_duration >= 190


def test_burst_injected_into_a_real_px4_log(tmp_path, px4_ulg):
    """Real PX4 1.11.2 recording, x axis overwritten with +-45 m/s^2 shaking for 2.5 s."""
    path = tmp_path / "shaking.ulg"
    assert inject_px4_vibration(px4_ulg, path, 2.0, 2.5, level_m_s2=45.0) > 400
    flight, result = analyze(path)
    (event,) = result.events
    assert event.start_s == pytest.approx(2.0, abs=START_TOLERANCE_S)
    assert event.end_s == pytest.approx(4.5, abs=START_TOLERANCE_S)
    assert event.details["peak_m_s2"] == pytest.approx(45.0, rel=0.05)
    assert (event.details["axis"], event.severity) == ("x", "medium")
    assert event.details["experimental"] is True
    assert event.flight_mode == flight.mode_at(2.0) != "unknown"


def test_clipping_injected_into_a_real_px4_log(tmp_path, px4_ulg):
    path = tmp_path / "clipping.ulg"
    inject_px4_vibration(px4_ulg, path, 2.0, 1.0, level_m_s2=20.0, clipping_bits=1)
    _, result = analyze(path)
    (event,) = result.events
    assert (event.details["rule"], event.severity) == ("clipping", "high")
