"""Severity comes from config.toml, and every event carries the comparisons that caused it."""

import operator
import re
from dataclasses import replace

import pytest

from flight_log_analyzer.analysis import analyze_flight
from flight_log_analyzer.config import ConfigError, default_config_path, load_config
from flight_log_analyzer.detectors import detect_battery_sag, detect_gps_dropout, detect_vibration_spike
from flight_log_analyzer.models import NormalizedFlight, worst_severity
from tests.synthetic.generate import (
    BatteryFault,
    GpsFault,
    VibrationFault,
    accel_series,
    battery_rows,
    make_battery_flight,
    make_flight,
    make_vibration_flight,
    vibration_rows,
)

CFG = load_config()
COMPARE = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}


def battery_events(cfg=CFG.battery_sag, drop=0.65, **options):
    rows = battery_rows(60.0, [BatteryFault(25, 5, drop)], **options)
    return detect_battery_sag(make_battery_flight(rows), cfg, 4).events


def vibration_events(*faults, cfg=CFG.vibration):
    return detect_vibration_spike(make_vibration_flight(vibration_rows(60.0, faults)), cfg).events


# --- Severity ---


def test_worst_severity():
    assert worst_severity(["low", "high", "medium"]) == "high"
    assert worst_severity(["low"]) == "low"


@pytest.mark.parametrize("key", ["severity_critical", "severity_clipping"])
def test_unknown_severity_in_the_config_is_an_error(tmp_path, key):
    text = default_config_path().read_text(encoding="utf-8")
    path = tmp_path / "config.toml"
    path.write_text(text.replace(f'{key} = "high"', f'{key} = "severe"'), encoding="utf-8")
    with pytest.raises(ConfigError, match=f"{key} must be one of low, medium, high, got 'severe'"):
        load_config(path)


def test_gps_severity_bands_come_from_the_config():
    flight = make_flight([GpsFault(20, 3)])
    assert detect_gps_dropout(flight, CFG.gps_dropout).events[0].severity == "medium"
    strict = replace(CFG.gps_dropout, severity_high_s=2.5)
    (event,) = detect_gps_dropout(flight, strict).events
    assert event.severity == "high"
    assert [k for r in event.severity_reasons for k in r.config_keys] == ["gps_dropout.severity_high_s"]


def test_battery_severity_comes_from_the_config():
    (event,) = battery_events()
    assert (event.severity, [k for r in event.severity_reasons for k in r.config_keys]) == (
        "high", ["battery_sag.critical_cell_v", "battery_sag.severity_critical"],
    )  # fmt: skip
    # Critical voltage turned down to low: the low-voltage rule is now the worst that applies.
    (event,) = battery_events(replace(CFG.battery_sag, severity_critical="low"))
    assert (event.severity, [k for r in event.severity_reasons for k in r.config_keys]) == (
        "medium", ["battery_sag.severity_low_voltage"],
    )  # fmt: skip


def test_vibration_severity_comes_from_the_config():
    weak, strong, clipped = VibrationFault(20, 4, 45), VibrationFault(20, 4, 80), VibrationFault(20, 4, 5, clips=1)
    quiet = replace(CFG.vibration, severity_vibration="low", severity_strong="medium", severity_clipping="low")
    for fault, default, changed in ((weak, "medium", "low"), (strong, "high", "medium"), (clipped, "high", "low")):
        assert [e.severity for e in vibration_events(fault)] == [default]
        assert [e.severity for e in vibration_events(fault, cfg=quiet)] == [changed]


def test_no_severity_name_is_written_in_the_battery_and_vibration_detectors():
    folder = default_config_path().parent.parent / "detectors"
    for name in ("battery_sag.py", "vibration_spike.py"):
        assert not re.search(r"""["'](low|medium|high)["']""", (folder / name).read_text(encoding="utf-8")), name


# --- Evidence ---


def _all_events():
    gps = detect_gps_dropout(
        make_flight([GpsFault(20, 3), GpsFault(40, 12, 3, 4), GpsFault(70, 5, 0, 0)]), CFG.gps_dropout
    ).events
    no_current = [replace(r, current_a=0.0) for r in battery_rows(60.0, [BatteryFault(25, 5, 0.65)])]
    battery = (
        *battery_events(),
        *battery_events(drop=0.35),
        *detect_battery_sag(make_battery_flight(no_current), CFG.battery_sag, 4).events,
    )
    logged = vibration_events(VibrationFault(10, 4, 45), VibrationFault(14.5, 3, 80), VibrationFault(40, 2, 5, clips=2))
    accel = accel_series(30.0, [VibrationFault(10, 4, 45, clips=1)])
    computed = detect_vibration_spike(make_vibration_flight(accel=accel), CFG.vibration).events
    return [*gps, *battery, *logged, *computed]


def test_every_comparison_is_true_and_uses_the_config_value():
    events = _all_events()
    assert len(events) >= 9
    for event in events:
        assert event.evidence and event.severity_reasons
        for e in event.evidence:
            assert COMPARE[e.comparison](e.measured, e.limit), (event.type, e)
            if e.config_key:
                section, key = e.config_key.split(".")
                assert getattr(getattr(CFG, section), key) == e.limit
        for reason in event.severity_reasons:
            for section, key in (k.split(".") for k in reason.config_keys):
                assert hasattr(getattr(CFG, section), key)


def test_evidence_follows_a_changed_threshold():
    cfg = replace(CFG.gps_dropout, min_sats=11)
    (event,) = detect_gps_dropout(make_flight([GpsFault(20, 3, 3, 10)]), cfg).events
    sats = event.evidence[0]
    assert (sats.what, sats.measured, sats.limit, sats.config_key) == ("Satellites", 10, 11, "gps_dropout.min_sats")


def test_gps_evidence_points_to_the_worst_reading():
    flight = make_flight([GpsFault(20, 2, 2, 5), GpsFault(22, 2, 3, 3)])
    (event,) = detect_gps_dropout(flight, CFG.gps_dropout).events
    fix, sats, duration = event.evidence
    assert (fix.measured, fix.t_s, fix.logged[0].t_raw_us) == (2, 20.0, 25_000_000)
    assert (sats.measured, sats.t_s, sats.logged[0].field) == (3, 22.0, "gps.num_sats")
    assert (duration.measured, duration.limit) == (4.0, 1.0)


def test_battery_evidence_for_both_rules():
    (event,) = battery_events()
    names = [e.what for e in event.evidence]
    assert names == [
        "Lowest voltage per cell", "Current (motors under load)", "Time at low voltage",
        "Sudden drop per cell", "Time between the two readings", "Current (motors under load)",
    ]  # fmt: skip
    lowest, drop = event.evidence[0], event.evidence[3]
    assert lowest.measured == event.details["min_cell_v"] == pytest.approx(lowest.logged[0].value / 4)
    before, after = drop.logged
    assert drop.measured == pytest.approx((before.value - after.value) / 4)


def test_joined_vibration_periods_say_why_they_are_one_event():
    (event,) = vibration_events(VibrationFault(10, 3, 45), VibrationFault(13.8, 3, 45))
    joined = event.evidence[-1]
    assert joined.config_key == "vibration.merge_gap_s"
    assert 0 < joined.measured <= 1.0
    # The time above the limit is the longest unbroken stretch, not the whole event.
    assert event.evidence[1].measured < event.duration_s / 2 + 0.5


def test_computed_vibration_does_not_claim_a_single_reading():
    accel = accel_series(30.0, [VibrationFault(10, 4, 45)])
    (event,) = detect_vibration_spike(make_vibration_flight(accel=accel), CFG.vibration).events
    assert event.evidence[0].logged == () and "computed" in event.evidence[0].how


def test_clean_flight_needs_no_explanation():
    flight = NormalizedFlight(
        make_flight().meta, make_flight().gps, (), tuple(battery_rows(120.0)), tuple(vibration_rows(120.0))
    )
    assert [r.events for r in analyze_flight(flight, CFG, 4).results] == [(), (), ()]
