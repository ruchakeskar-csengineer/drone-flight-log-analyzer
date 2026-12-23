"""The cross-check must pass on good reads and must notice each kind of reading mistake."""

from dataclasses import replace

import pytest

from flight_log_analyzer.analysis import analyze_file
from flight_log_analyzer.config import load_config
from flight_log_analyzer.models import LoggedValue
from flight_log_analyzer.parser import cross_check, load_flight, log_name
from tests.synthetic.generate import (
    BatteryFault,
    GpsFault,
    VibrationFault,
    battery_rows,
    gps_rows,
    inject_px4_battery_fault,
    inject_px4_gps_fault,
    inject_px4_vibration,
    vibration_rows,
    write_bin,
)

CFG = load_config()


def _check(path, flight, results=()):
    return cross_check(path, flight, results, CFG.cross_check)


def _load(path):
    return load_flight(path, CFG.parser.gap_warning_s)


@pytest.mark.parametrize("name, values", [("ardupilot_bin", 128), ("px4_ulg", 5446), ("px4_sitl_ulg", 33935)])
def test_real_sample_logs_match_the_library(request, name, values):
    path = request.getfixturevalue(name)
    result = _check(path, _load(path))
    assert (result.status, result.mismatches) == ("ran", 0)
    assert sum(f.our_rows for f in result.fields) == sum(f.library_rows for f in result.fields) == values


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"battery_field": "Instance"},
        {"battery_field": None, "old_vibe": True},
        {"second_receiver": gps_rows(60, ())},
    ],
)
def test_synthetic_bin_with_faults_matches_in_every_message_layout(tmp_path, options):
    battery = battery_rows(60, [BatteryFault(25, 5, 0.65)])
    battery += battery_rows(60, battery_id=2)
    log = write_bin(
        tmp_path / "f.bin", gps_rows(60, [GpsFault(10, 3)]), battery=battery,
        vibration=vibration_rows(60, [VibrationFault(40, 4, 45, clips=1)]), **options,
    )  # fmt: skip
    analysis = analyze_file(log, CFG, 4)
    assert [len(r.events) for r in analysis.results] == [1, 1, 1]
    assert (analysis.cross_check.status, analysis.cross_check.mismatches) == ("ran", 0)
    assert analysis.cross_check.fault_values >= 7
    assert {f.instance for f in analysis.cross_check.fields if f.field == "battery.voltage_v"} == {1, 2}


def test_faults_written_into_a_real_px4_log_match(px4_ulg, tmp_path):
    a, b, c = (tmp_path / f"{n}.ulg" for n in "abc")
    inject_px4_gps_fault(px4_ulg, a, GpsFault(2, 2, 1, 3))
    inject_px4_battery_fault(a, b, 1.5, 3, 18.0, 30.0)
    inject_px4_vibration(b, c, 3, 1.5, 50.0, clipping_bits=1)
    analysis = analyze_file(c, CFG)
    assert all(r.events for r in analysis.results)
    assert analysis.cross_check.mismatches == 0 and analysis.cross_check.fault_values >= 5


def _wrong_value(flight):
    return replace(flight, gps=(*flight.gps[:3], replace(flight.gps[3], num_sats=99), *flight.gps[4:]))


def _lost_row(flight):
    return replace(flight, gps=flight.gps[:3] + flight.gps[4:])


def _wrong_unit(flight):
    return replace(flight, gps=tuple(replace(s, lat_deg=s.lat_deg * 1e7) for s in flight.gps))


def _swapped_batteries(flight):
    return replace(flight, battery=tuple(replace(s, battery_id=3 - s.battery_id) for s in flight.battery))


def _invented_missing(flight):
    return replace(flight, battery=(replace(flight.battery[0], voltage_v=float("nan")), *flight.battery[1:]))


def _shifted_time(flight):
    return replace(flight, accel=replace(flight.accel, start_us=flight.accel.start_us + 1))


@pytest.mark.parametrize(
    "damage, field, count",
    [
        (_wrong_value, "gps.num_sats", 1),
        (_lost_row, "gps.fix_type", 1),
        (_wrong_unit, "gps.lat_deg", 32),
        (_swapped_batteries, "battery.voltage_v", 2 * 21),
        (_invented_missing, "battery.voltage_v", 1),
        (_shifted_time, "accel.x", 2 * 1298),
    ],
)
def test_each_kind_of_reading_mistake_is_found(px4_ulg, damage, field, count):
    result = _check(px4_ulg, damage(_load(px4_ulg)))
    found = [f for f in result.fields if f.field == field]
    assert found[0].mismatches == count
    assert found[0].first_mismatch.startswith("at ")
    assert "mismatch" in result.summary and "Do not rely" in result.summary


def test_wrong_reading_behind_a_fault_is_found(px4_sitl_ulg):
    analysis = analyze_file(px4_sitl_ulg, CFG)
    (event,) = analysis.results[0].events
    quoted = event.evidence[0].logged[0]
    bad = replace(event.evidence[0], logged=(replace(quoted, value=2),))
    results = [replace(analysis.results[0], events=(replace(event, evidence=(bad,)),))]
    result = _check(px4_sitl_ulg, analysis.flight, results)
    assert len(result.fault_mismatches) == 1 == result.mismatches
    assert "we used 2, the library has 0" in result.fault_mismatches[0]


def test_unknown_markers_are_counted_not_called_mismatches(px4_sitl_ulg):
    result = _check(px4_sitl_ulg, _load(px4_sitl_ulg))
    (current,) = [f for f in result.fields if f.field == "battery.current_a"]
    assert (current.left_out, current.mismatches) == (157, 0)


def test_a_failing_cross_check_is_an_error_not_a_pass(px4_ulg, tmp_path):
    flight = _load(px4_ulg)
    result = _check(tmp_path / "gone.ulg", flight)
    assert result.status == "error" and "not run" in result.summary


def test_log_names():
    assert log_name("ardupilot_bin", LoggedValue("gps.num_sats", 0, 0)) == "GPS.NSats"
    assert log_name("px4_ulg", LoggedValue("battery.voltage_v", 0, 0, 2)) == "battery_status.voltage_v (battery 2)"
    assert log_name("synthetic", LoggedValue("gps.num_sats", 0, 0)) == "gps.num_sats"
