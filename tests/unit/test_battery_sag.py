"""Battery sag rules (HOW.md 3.2) on small hand-made flights."""

import math
from dataclasses import replace

import pytest

from flight_log_analyzer.config import load_config
from flight_log_analyzer.detectors import CellCountError, detect_battery_sag
from flight_log_analyzer.models import BatterySample, ModeChange
from tests.synthetic.generate import HOME_LAT, BatteryFault, battery_rows, make_battery_flight

CFG = load_config().battery_sag
CELLS = 4


def steps(*parts, rate_hz=10, battery_id=1):
    """Readings from (duration_s, per-cell volts, amps) parts, one after the other."""
    rows, i = [], 0
    for duration_s, cell_v, current_a in parts:
        for _ in range(round(duration_s * rate_hz)):
            rows.append(BatterySample(i / rate_hz, i * 1_000_000 // rate_hz, battery_id, cell_v * CELLS, current_a))
            i += 1
    return rows


def detect(rows, cfg=CFG, cell_count=CELLS, **options):
    return detect_battery_sag(make_battery_flight(rows, **options), cfg, cell_count)


def run(*parts, cfg=CFG):
    result = detect(steps(*parts), cfg)
    assert (result.status, result.notes) == ("ran", ())
    return result.events


def test_clean_flight_gives_no_events():
    result = detect(battery_rows(120.0))
    assert (result.status, result.events, result.notes) == ("ran", (), ())


# --- Rule A: low voltage under load ---
# Voltage goes down in small steps here, so that Rule B stays quiet.


def test_low_voltage_under_load_is_medium():
    (event,) = run((10, 3.6, 15), (4, 3.45, 15), (10, 3.6, 15))
    assert (event.start_s, event.duration_s) == (10.0, 4.0)
    assert event.severity == "medium"
    assert event.details["rule"] == "low_voltage"
    assert event.details["min_cell_v"] == pytest.approx(3.45)
    assert event.details["peak_current_a"] == 15
    assert event.details["recovered"] is True


def test_low_voltage_without_load_is_ignored():
    assert run((10, 3.6, 15), (4, 3.45, 1.9), (10, 3.6, 15)) == ()


def test_current_exactly_at_the_limit_counts_as_load():
    assert len(run((10, 3.6, 15), (4, 3.45, 2.0), (10, 3.6, 15))) == 1


def test_voltage_exactly_at_the_limit_is_good():
    assert run((10, 3.6, 15), (4, 3.5, 15), (10, 3.6, 15)) == ()


@pytest.mark.parametrize("duration_s, found", [(1.9, 0), (2.0, 1)])
def test_low_voltage_minimum_duration(duration_s, found):
    assert len(run((10, 3.6, 15), (duration_s, 3.45, 15), (10, 3.6, 15))) == found


# --- Rule B: sudden drop ---


def test_sudden_drop_alone_is_low():
    (event,) = run((10, 4.0, 15), (3, 3.65, 40), (10, 4.0, 15))
    assert (event.start_s, event.duration_s) == (10.0, 3.0)
    assert event.severity == "low"
    assert event.details["rule"] == "sag_drop"
    assert event.details["peak_current_a"] == 40


@pytest.mark.parametrize("cell_v, found", [(3.71, 0), (3.70, 1)])
def test_drop_threshold(cell_v, found):
    assert len(run((10, 4.0, 15), (3, cell_v, 40), (10, 4.0, 15))) == found


def test_slow_fall_is_not_a_sudden_drop():
    """0.4 V per cell in total, but only 0.2 V in any 2 s."""
    assert run((5, 4.0, 15), (2, 3.9, 15), (2, 3.8, 15), (2, 3.7, 15), (5, 3.6, 15)) == ()


def test_motors_starting_from_idle_is_not_a_drop():
    assert run((10, 4.1, 0.5), (10, 3.75, 40)) == ()


def test_drop_ends_when_the_load_ends():
    (event,) = run((10, 4.0, 15), (3, 3.65, 40), (10, 3.65, 0.5))
    assert (event.end_s, event.details["recovered"]) == (13.0, True)


def test_drop_still_open_when_the_log_ends():
    (event,) = run((10, 4.0, 15), (5, 3.65, 40))
    assert event.end_s == pytest.approx(14.9)
    assert event.details["recovered"] is False


# --- Both rules, severity, config ---


def test_one_sag_seen_by_both_rules_is_one_event():
    (event,) = run((10, 3.9, 15), (3, 3.45, 40), (10, 3.9, 15))
    assert event.details["rule"] == "both"
    assert event.severity == "medium"


@pytest.mark.parametrize("cell_v, severity", [(3.3, "medium"), (3.29, "high")])
def test_critical_voltage_is_high(cell_v, severity):
    (event,) = run((10, 3.55, 15), (3, cell_v, 40), (10, 3.55, 15))
    assert event.severity == severity


def test_short_critical_drop_is_high_even_without_rule_a():
    (event,) = run((10, 3.7, 15), (1, 3.2, 60), (10, 3.7, 15))
    assert (event.details["rule"], event.severity) == ("sag_drop", "high")


def test_thresholds_come_from_the_config():
    low = ((10, 3.6, 15), (4, 3.45, 15), (10, 3.6, 15))
    assert run(*low, cfg=replace(CFG, low_cell_v=3.4)) == ()
    assert run(*low, cfg=replace(CFG, min_current_a=20.0)) == ()
    assert run(*low, cfg=replace(CFG, min_duration_s=5.0)) == ()
    assert run(*low, cfg=replace(CFG, critical_cell_v=3.46))[0].severity == "high"
    drop = ((10, 4.0, 15), (3, 3.65, 40), (10, 4.0, 15))
    assert run(*drop, cfg=replace(CFG, sag_drop_cell_v=0.4)) == ()
    slow = ((5, 4.0, 15), (2, 3.85, 15), (5, 3.65, 15))
    assert run(*slow) == ()
    assert len(run(*slow, cfg=replace(CFG, sag_window_s=3.0))) == 1


def test_position_and_mode_are_the_ones_at_the_start():
    rows = battery_rows(120.0, [BatteryFault(60.0, 3.0, 0.4)])
    modes = (ModeChange(0.0, "LOITER"), ModeChange(50.0, "AUTO"), ModeChange(61.0, "RTL"))
    (event,) = detect(rows, modes=modes).events
    assert event.flight_mode == "AUTO"
    assert event.lat_deg == pytest.approx(HOME_LAT + 60e-5)


def test_without_gps_the_event_has_no_position():
    flight = replace(make_battery_flight(battery_rows(60.0, [BatteryFault(30.0, 3.0, 0.4)])), gps=())
    (event,) = detect_battery_sag(flight, CFG, CELLS).events
    assert math.isnan(event.lat_deg) and math.isnan(event.lon_deg)


# --- Cell count ---


def test_missing_cell_count_is_an_error_not_a_guess():
    with pytest.raises(CellCountError, match="Battery 1: this log does not give the number of cells"):
        detect(battery_rows(30.0), cell_count=None)


@pytest.mark.parametrize("cells", [0, -4, 4.0, True, "4"])
def test_invalid_cell_count_is_an_error(cells):
    with pytest.raises(CellCountError, match="whole number above 0"):
        detect(battery_rows(30.0), cell_count=cells)


def test_too_small_cell_count_is_noticed():
    """A 4S pack entered as 3S would read about 5.2 V per cell and hide every sag."""
    result = detect(battery_rows(30.0), cell_count=3)
    assert result.status == "skipped"
    assert "Check the cell count" in result.reason


def with_logged_count(rows, count):
    return [replace(s, cell_count=count) for s in rows]


def test_cell_count_is_read_from_the_log():
    rows = with_logged_count(battery_rows(60.0, [BatteryFault(30.0, 3.0, 0.4)]), 4)
    result = detect(rows, cell_count=None)
    (event,) = result.events
    assert (event.details["cell_count"], event.details["cell_count_source"]) == (4, "log")
    assert result.notes == ()


def test_entered_cell_count_is_the_fallback():
    (event,) = detect(battery_rows(60.0, [BatteryFault(30.0, 3.0, 0.4)]), cell_count=4).events
    assert (event.details["cell_count"], event.details["cell_count_source"]) == (4, "entered")


def test_log_wins_over_a_different_entered_count_and_a_note_says_so():
    result = detect(with_logged_count(battery_rows(60.0), 4), cell_count=6)
    assert (result.status, result.events) == ("ran", ())  # 6 cells would give false alarms
    assert "the log says 4 cells but 6 was entered" in result.notes[0]
    assert detect(with_logged_count(battery_rows(60.0), 4), cell_count=4).notes == ()


def test_too_small_cell_count_in_the_log_is_noticed():
    result = detect(with_logged_count(battery_rows(30.0), 3), cell_count=None)
    assert result.status == "skipped"
    assert "3 cells (from the log)" in result.reason


# --- Several batteries ---


def test_batteries_with_different_cell_counts():
    first = battery_rows(60.0, cells=4)
    second = battery_rows(60.0, [BatteryFault(30.0, 3.0, 0.4)], cells=6, battery_id=2)
    (event,) = detect([*first, *second], cell_count={1: 4, 2: 6}).events
    assert (event.details["battery_id"], event.details["cell_count"]) == (2, 6)
    with pytest.raises(CellCountError, match="Battery 2"):
        detect([*first, *second], cell_count={1: 4})


def test_only_the_battery_without_a_logged_count_needs_one_entered():
    first = with_logged_count(battery_rows(60.0, cells=4), 4)
    second = battery_rows(60.0, [BatteryFault(30.0, 3.0, 0.4)], cells=6, battery_id=2)
    (event,) = detect([*first, *second], cell_count={2: 6}).events
    assert (event.details["battery_id"], event.details["cell_count"]) == (2, 6)


def test_battery_that_could_not_be_checked_is_named_in_the_notes():
    first = battery_rows(60.0)
    second = [replace(s, battery_id=2, voltage_v=math.nan) for s in first]
    result = detect([*first, *second])
    assert result.status == "ran"
    assert result.notes == ("Battery 2 not checked: no usable voltage readings.",)


# --- Missing data ---


def test_no_battery_data_is_skipped_not_passed():
    result = detect([], cell_count=None)
    assert result.status == "skipped"
    assert "No battery data" in result.reason


def test_no_voltage_is_skipped_not_passed():
    rows = [replace(s, voltage_v=math.nan) for s in battery_rows(30.0)]
    assert detect(rows).status == "skipped"


@pytest.mark.parametrize("missing", [math.nan, 0.0])
def test_without_current_only_the_low_voltage_rule_runs(missing):
    rows = steps((10, 3.6, 15), (4, 3.45, 15), (10, 3.6, 15), (10, 4.0, 15), (3, 3.65, 40), (10, 4.0, 15))
    result = detect([replace(s, current_a=missing) for s in rows])
    (event,) = result.events  # the later sudden drop needs current data
    assert event.details["rule"] == "low_voltage"
    assert math.isnan(event.details["peak_current_a"]) or event.details["peak_current_a"] == 0
    (note,) = result.notes
    assert "no current data" in note
