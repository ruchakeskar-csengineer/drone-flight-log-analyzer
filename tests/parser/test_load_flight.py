"""Both readers fill the shared model, and the detectors run on the public logs."""

import math
from pathlib import Path

import pytest

from flight_log_analyzer.config import load_config
from flight_log_analyzer.detectors import detect_battery_sag, detect_gps_dropout, detect_vibration_spike
from flight_log_analyzer.models import AccelSeries, GpsSample, ModeChange, NormalizedFlight
from flight_log_analyzer.parser import NotAFlightLogError, load_flight
from flight_log_analyzer.parser.common import LogSummary
from flight_log_analyzer.parser.normalize import build_flight

CONFIG = load_config()


def load(path) -> NormalizedFlight:
    return load_flight(path, CONFIG.parser.gap_warning_s)


def test_ardupilot_log(ardupilot_bin):
    flight = load(ardupilot_bin)
    first = flight.gps[0]
    assert len(flight.gps) == 5
    assert (first.t_raw_us, first.fix_type, first.num_sats) == (81855471, 3, 11)
    assert first.lat_deg == pytest.approx(-35.3626277)
    assert first.alt_m == pytest.approx(588.82)
    assert [m.mode_name for m in flight.modes] == ["MANUAL"]
    assert any("Partial log" in w for w in flight.meta.warnings)


def test_px4_1_11_units_are_converted(px4_ulg):
    first = load(px4_ulg).gps[0]
    assert first.lat_deg == pytest.approx(63.4170622)  # stored as an integer, 1e-7 degrees
    assert first.lon_deg == pytest.approx(10.4082151)
    assert first.alt_m == pytest.approx(66.814)  # stored in millimetres


def test_px4_1_15_renamed_fields_and_modes(px4_sitl_ulg):
    flight = load(px4_sitl_ulg)
    assert flight.gps[0].lat_deg == pytest.approx(47.3977422)
    assert flight.gps[0].alt_m == pytest.approx(487.993, abs=0.01)
    assert [m.mode_name for m in flight.modes] == [
        "AUTO_LOITER", "AUTO_TAKEOFF", "AUTO_LOITER", "AUTO_RTL", "AUTO_LOITER",
    ]  # fmt: skip


def test_real_logs_have_no_gps_dropout(ardupilot_bin, px4_ulg):
    """Hand-checked: every GPS reading in both logs has a 3D fix and 11 or more satellites."""
    for path in (ardupilot_bin, px4_ulg):
        flight = load(path)
        assert all(s.fix_type == 3 and s.num_sats >= 11 for s in flight.gps)
        result = detect_gps_dropout(flight, CONFIG.gps_dropout)
        assert (result.status, result.events) == ("ran", ())


def test_simulator_log_start_up_search_is_reported(px4_sitl_ulg):
    """Hand-checked: fix type is 0 then 2 from 0.86 s, and reaches 3 at 9.18 s, before take-off."""
    (event,) = detect_gps_dropout(load(px4_sitl_ulg), CONFIG.gps_dropout).events
    assert (event.start_s, event.end_s) == (pytest.approx(0.86), pytest.approx(9.18))
    assert event.details["reason"] == "fix_type"
    assert event.details["had_good_gps_before"] is False
    assert math.isnan(event.lat_deg)


def test_ardupilot_battery_readings(ardupilot_bin):
    battery = load(ardupilot_bin).battery
    assert len(battery) == 8
    assert (battery[0].t_raw_us, battery[0].battery_id) == (81876092, 1)
    assert battery[0].voltage_v == pytest.approx(12.39566)
    assert battery[0].current_a == pytest.approx(1.166)
    assert battery[0].cell_count is None  # ArduPilot does not log it


def test_px4_battery_readings_with_two_batteries(px4_ulg):
    battery = load(px4_ulg).battery
    assert [sum(s.battery_id == n for s in battery) for n in (1, 2)] == [21, 21]
    assert battery[0].voltage_v == pytest.approx(23.34875)
    assert battery[1].voltage_v == pytest.approx(49.74493)
    assert (battery[0].cell_count, battery[1].cell_count) == (6, 12)


def test_px4_unknown_current_is_nan_not_minus_one(px4_sitl_ulg):
    battery = load(px4_sitl_ulg).battery
    assert len(battery) == 157
    assert all(math.isnan(s.current_a) for s in battery)


def test_real_logs_have_no_battery_sag(ardupilot_bin, px4_ulg):
    """Hand-checked: no reading is below 3.88 V per cell in either log.

    The PX4 log gives its own cell counts (6 and 12). The ArduPilot log has none;
    3 is our reading of its 12.4 V.
    """
    for path, cells in ((ardupilot_bin, 3), (px4_ulg, None)):
        flight = load(path)
        assert all(s.voltage_v / (s.cell_count or cells) > 3.88 for s in flight.battery)
        result = detect_battery_sag(flight, CONFIG.battery_sag, cells)
        assert (result.status, result.events, result.notes) == ("ran", (), ())


def test_simulator_log_runs_only_the_low_voltage_rule(px4_sitl_ulg):
    result = detect_battery_sag(load(px4_sitl_ulg), CONFIG.battery_sag)
    assert (result.status, result.events) == ("ran", ())
    assert "no current data" in result.notes[0]


def test_non_log_file_is_rejected(tmp_path):
    path = tmp_path / "notes.bin"
    path.write_text("just text", encoding="utf-8")
    with pytest.raises(NotAFlightLogError):
        load(path)


def test_backwards_times_are_sorted_and_reported(tmp_path):
    def row(t):
        return GpsSample(t, int(t * 1e6), 3, 12, 47.0, 8.0, 100.0, 0.8)

    summary = LogSummary(tmp_path / "x.bin", "synthetic", "test", None, 1.0, {}, [])
    flight = build_flight(summary, [row(0.0), row(0.4), row(0.2)], [ModeChange(0.0, "A"), ModeChange(0.1, "A")], 1.0)
    assert [s.t_s for s in flight.gps] == [0.0, 0.2, 0.4]
    assert len(flight.modes) == 1
    assert any("1 duplicate or backwards" in w for w in flight.meta.warnings)


def test_mode_before_the_first_change_is_unknown(ardupilot_bin):
    assert load(ardupilot_bin).mode_at(0.0) == "unknown"


def test_real_logs_have_calm_vibration(ardupilot_bin, px4_ulg, px4_sitl_ulg):
    """All three sample logs are free of strong vibration, so any event would be a false alarm."""
    ardupilot = load(ardupilot_bin)
    assert (len(ardupilot.vibration), ardupilot.accel) == (23, None)
    assert {s.imu for s in ardupilot.vibration} == {1}
    assert detect_vibration_spike(ardupilot, CONFIG.vibration).notes == ()
    for path, readings in ((px4_ulg, 1298), (px4_sitl_ulg, 7783)):
        flight = load(path)
        assert (flight.vibration, len(flight.accel.t_s)) == ((), readings)
        assert flight.accel.z[0] == pytest.approx(-9.8, abs=0.5)  # gravity, z points down
    for path in (ardupilot_bin, px4_ulg, px4_sitl_ulg):
        result = detect_vibration_spike(load(path), CONFIG.vibration)
        assert (result.status, result.events) == ("ran", ())
        assert any("EXPERIMENTAL" in n for n in result.notes) == (path != ardupilot_bin)


def test_backwards_accelerometer_times_are_sorted():
    accel = AccelSeries([0.0, 0.2, 0.1], [1.0, 3.0, 2.0], [0.0] * 3, [0.0] * 3, [0, 1, 0])
    summary = LogSummary(Path("x.ulg"), "synthetic", "test", None, 1.0, {}, [])
    flight = build_flight(summary, [], [], 1.0, accel=accel)
    assert (flight.accel.t_s, flight.accel.x, flight.accel.clipped) == ([0.0, 0.1, 0.2], [1.0, 2.0, 3.0], [0, 0, 1])
    assert any(w.startswith("Accelerometer: 1 duplicate or backwards") for w in flight.meta.warnings)
