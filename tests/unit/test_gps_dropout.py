"""GPS dropout rules (HOW.md 3.1) on small hand-made flights."""

import math
from dataclasses import replace

import pytest

from flight_log_analyzer.config import load_config
from flight_log_analyzer.detectors import detect_gps_dropout
from flight_log_analyzer.models import ModeChange
from tests.synthetic.generate import HOME_LAT, HOME_LON, GpsFault, make_flight

CFG = load_config().gps_dropout


def run(*faults, cfg=CFG, **options):
    result = detect_gps_dropout(make_flight(faults, **options), cfg)
    assert result.status == "ran"
    return result.events


def test_clean_flight_gives_no_events():
    assert run() == ()


def test_fix_type_dropout():
    """The example in HOW.md section 5: fix_type = 1 from 60 s to 63 s."""
    (event,) = run(GpsFault(60.0, 3.0, fix_type=1))
    assert event.start_s == pytest.approx(60.0, abs=0.5)
    assert event.duration_s == pytest.approx(3.0, abs=0.3)
    assert event.details["reason"] == "fix_type"
    assert event.details["min_fix_type"] == 1


def test_low_satellite_dropout_with_3d_fix():
    (event,) = run(GpsFault(60.0, 3.0, fix_type=3, num_sats=5))
    assert event.details["reason"] == "low_sats"
    assert event.details["min_num_sats"] == 5


def test_both_conditions_at_once():
    (event,) = run(GpsFault(60.0, 3.0, fix_type=0, num_sats=0))
    assert event.details["reason"] == "both"


def test_reason_is_both_when_conditions_follow_each_other():
    (event,) = run(GpsFault(60.0, 2.0, fix_type=3, num_sats=4), GpsFault(62.0, 2.0, fix_type=1))
    assert event.duration_s == pytest.approx(4.0)
    assert event.details["reason"] == "both"


@pytest.mark.parametrize("fix_type, num_sats", [(3, 6), (4, 12), (6, 20)])
def test_values_exactly_at_the_limits_are_good(fix_type, num_sats):
    assert run(GpsFault(60.0, 5.0, fix_type=fix_type, num_sats=num_sats)) == ()


@pytest.mark.parametrize("duration_s, found", [(0.8, 0), (1.0, 1)])
def test_minimum_duration(duration_s, found):
    assert len(run(GpsFault(60.0, duration_s))) == found


@pytest.mark.parametrize(
    "duration_s, severity", [(1.8, "low"), (2.0, "medium"), (10.0, "medium"), (10.2, "high")]
)
def test_severity_bands(duration_s, severity):
    (event,) = run(GpsFault(60.0, duration_s))
    assert event.severity == severity


def test_thresholds_come_from_the_config():
    fault = GpsFault(60.0, 3.0, fix_type=3, num_sats=7)
    assert run(fault) == ()
    assert len(run(fault, cfg=replace(CFG, min_sats=8))) == 1
    assert len(run(GpsFault(60.0, 3.0), cfg=replace(CFG, min_duration_s=5.0))) == 0
    assert len(run(GpsFault(60.0, 3.0, fix_type=4), cfg=replace(CFG, min_fix_type=5))) >= 1


def test_position_is_the_last_good_one_and_mode_is_the_one_at_start():
    modes = (ModeChange(0.0, "LOITER"), ModeChange(50.0, "AUTO"), ModeChange(61.0, "RTL"))
    (event,) = run(GpsFault(60.0, 3.0), modes=modes)
    assert event.lat_deg == pytest.approx(HOME_LAT + 59.8e-5)  # the reading just before 60 s
    assert event.lon_deg == HOME_LON
    assert event.flight_mode == "AUTO"
    assert event.details["had_good_gps_before"] is True
    assert event.details["recovered"] is True


def test_dropout_from_the_start_has_no_position():
    (event,) = run(GpsFault(0.0, 8.0))
    assert math.isnan(event.lat_deg) and math.isnan(event.lon_deg)
    assert event.details["had_good_gps_before"] is False


def test_dropout_still_open_when_the_log_ends():
    (event,) = run(GpsFault(110.0, 60.0))
    assert event.end_s == pytest.approx(120.0)
    assert event.details["recovered"] is False


def test_one_good_reading_splits_a_dropout_in_two():
    assert len(run(GpsFault(60.0, 2.0), GpsFault(62.2, 2.0))) == 2


def test_no_gps_data_is_skipped_not_passed():
    flight = replace(make_flight(), gps=())
    result = detect_gps_dropout(flight, CFG)
    assert result.status == "skipped"
    assert "No GPS data" in result.reason


def test_missing_values_are_not_treated_as_zero():
    flight = make_flight()
    no_sats = replace(flight, gps=tuple(replace(s, num_sats=math.nan) for s in flight.gps))
    result = detect_gps_dropout(no_sats, CFG)
    assert (result.status, result.events) == ("ran", ())
    neither = replace(no_sats, gps=tuple(replace(s, fix_type=math.nan) for s in no_sats.gps))
    assert detect_gps_dropout(neither, CFG).status == "skipped"
