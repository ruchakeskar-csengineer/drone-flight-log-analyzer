"""Fault list, timeline, map and HTML page, on synthetic flights and the public sample logs."""

import dataclasses
import html
import math
import re
from xml.etree import ElementTree

import pytest

from flight_log_analyzer import analysis as analysis_module
from flight_log_analyzer.analysis import BATTERY, GPS, VIBRATION, FlightAnalysis, analyze_flight
from flight_log_analyzer.config import load_config
from flight_log_analyzer.models import (
    STATUS_ERROR,
    STATUS_RAN,
    STATUS_SKIPPED,
    DetectorResult,
    Event,
    FlightMeta,
    NormalizedFlight,
)
from flight_log_analyzer.parser import load_flight
from flight_log_analyzer.report import build_html, build_map, build_timeline, fault_rows
from flight_log_analyzer.report.map import flight_path
from flight_log_analyzer.report.timeline import flight_span

from ..synthetic.generate import (
    BatteryFault,
    GpsFault,
    VibrationFault,
    battery_rows,
    gps_rows,
    load_expected,
    vibration_rows,
    write_bin,
)

CONFIG = load_config()


def _flight(gps_faults=(), battery_faults=(), vibration_faults=(), duration_s=60.0) -> NormalizedFlight:
    return NormalizedFlight(
        FlightMeta("synthetic", "synthetic", None, duration_s),
        gps=tuple(gps_rows(duration_s, gps_faults)),
        battery=tuple(battery_rows(duration_s, battery_faults)),
        vibration=tuple(vibration_rows(duration_s, vibration_faults)),
    )


THREE_FAULTS = {
    "gps_faults": [GpsFault(10, 3)],
    "battery_faults": [BatteryFault(25, 5, 0.65)],
    "vibration_faults": [VibrationFault(40, 4, 45)],
}


def _event(start_s=1.0, lat=47.0, lon=8.0, mode="LOITER", severity="low") -> Event:
    details = {"reason": "fix_type", "min_num_sats": 9, "min_fix_type": 1, "had_good_gps_before": True, "recovered": True}
    return Event(GPS, start_s, start_s + 2, 2.0, severity, lat, lon, mode, details)


def _analysis(*events: Event, flight: NormalizedFlight | None = None) -> FlightAnalysis:
    return FlightAnalysis(flight or _flight(), (DetectorResult(GPS, STATUS_RAN, events=events),))


def _map_text(analysis: FlightAnalysis, **options) -> str:
    drawn = build_map(analysis.flight, fault_rows(analysis.results), **options)
    assert drawn is not None
    return drawn.get_root().render()


# --- Running all checks ---


def test_all_checks_run_and_keep_their_order():
    result = analyze_flight(_flight(**THREE_FAULTS), CONFIG, cell_count=4)
    assert [r.detector for r in result.results] == [GPS, BATTERY, VIBRATION]
    assert [len(r.events) for r in result.results] == [1, 1, 1]


def test_missing_cell_count_skips_only_the_battery_check():
    result = analyze_flight(_flight(**THREE_FAULTS), CONFIG)
    assert [r.status for r in result.results] == [STATUS_RAN, STATUS_SKIPPED, STATUS_RAN]
    assert "must be entered" in result.results[1].reason


def test_a_crashing_check_is_an_error_and_the_others_still_run(monkeypatch):
    def crash(*_):
        raise RuntimeError("boom")

    monkeypatch.setattr(analysis_module, "detect_gps_dropout", crash)
    result = analyze_flight(_flight(**THREE_FAULTS), CONFIG, cell_count=4)
    assert [r.status for r in result.results] == [STATUS_ERROR, STATUS_RAN, STATUS_RAN]
    page = build_html(result, "x.bin")
    assert "Not checked: GPS dropout." in page
    assert "Not run (error)" in page


# --- Fault list ---


def test_rows_are_in_time_order_with_every_column():
    rows = fault_rows(analyze_flight(_flight(**THREE_FAULTS), CONFIG, cell_count=4).results)
    assert [(r.number, r.check) for r in rows] == [(1, "GPS dropout"), (2, "Battery sag"), (3, "Vibration spike")]
    assert rows[0].location == "47.000098, 8.000000"  # the last good reading, at 9.8 s
    assert rows[0].description == "No 3D fix."
    assert "V per cell, peak current 40 A" in rows[1].description
    assert "Peak 45 m/s² on the z axis (IMU 1)." in rows[2].description


@pytest.mark.parametrize(
    ("lat", "lon"), [(math.nan, math.nan), (0.0, 0.0), (91.0, 8.0), (47.0, 181.0), (47.0, math.inf)]
)
def test_unusable_position_is_shown_as_unknown_and_not_mapped(lat, lon):
    analysis = _analysis(_event(lat=lat, lon=lon))
    assert fault_rows(analysis.results)[0].location == "unknown"
    assert "L.divIcon" not in _map_text(analysis)
    assert "position is unknown: fault 1." in build_html(analysis, "x.bin")


def test_battery_without_current_has_no_made_up_current():
    flight = _flight(battery_faults=[BatteryFault(25, 5, 0.65)])
    flight = dataclasses.replace(
        flight, battery=tuple(dataclasses.replace(s, current_a=math.nan) for s in flight.battery)
    )
    (row,) = fault_rows(analyze_flight(flight, CONFIG, cell_count=4).results)
    assert "current" not in row.description and "nan" not in row.description


def test_event_cut_off_by_the_end_of_the_log_says_so():
    (row,) = fault_rows(analyze_flight(_flight(gps_faults=[GpsFault(50, 20)]), CONFIG, cell_count=4).results)
    assert "log ended before it was over" in row.description


# --- Timeline ---


def _svg(analysis: FlightAnalysis) -> ElementTree.Element:
    return ElementTree.fromstring(build_timeline(analysis, fault_rows(analysis.results)))


def test_timeline_has_one_lane_per_check_and_bars_at_the_right_time():
    analysis = analyze_flight(_flight(**THREE_FAULTS), CONFIG, cell_count=4)
    svg = _svg(analysis)
    texts = {t.text: t for t in svg.iter("text")}
    lanes = [float(texts[name].get("y")) for name in ("GPS dropout", "Battery sag", "Vibration spike")]
    assert lanes == sorted(lanes) and len(set(lanes)) == 3

    bars = list(svg.iter("rect"))
    x0, x60 = float(texts["0"].get("x")), float(texts["60"].get("x"))
    for bar, lane, event in zip(bars, lanes, [r.events[0] for r in analysis.results], strict=True):
        left, width = float(bar.get("x")), float(bar.get("width"))
        assert left == pytest.approx(x0 + event.start_s / 60 * (x60 - x0), abs=0.2)
        assert width == pytest.approx(event.duration_s / 60 * (x60 - x0), abs=0.2)
        assert float(bar.get("y")) + float(bar.get("height")) == lane


def test_severity_shows_without_color():
    svg = _svg(_analysis(_event(5, severity="low"), _event(20, severity="medium"), _event(40, severity="high")))
    heights = [float(b.get("height")) for b in svg.iter("rect")]
    assert heights == sorted(heights) and len(set(heights)) == 3
    assert {"1L", "2M", "3H"} <= {t.text for t in svg.iter("text")}


def test_very_short_event_at_the_end_is_visible_and_inside_the_drawing():
    event = dataclasses.replace(_event(60.0), end_s=60.0, duration_s=0.0)
    (bar,) = _svg(_analysis(event)).iter("rect")
    assert float(bar.get("width")) >= 4
    assert float(bar.get("x")) + float(bar.get("width")) <= 940


def test_check_that_did_not_run_is_marked_in_its_lane():
    texts = [t.text for t in _svg(analyze_flight(_flight(), CONFIG)).iter("text")]
    assert "Check not run (skipped)" in texts


def test_log_without_any_readings_gives_a_page_that_says_nothing_ran():
    page = build_html(analyze_flight(NormalizedFlight(FlightMeta("s", "s", None, 0.0)), CONFIG), "empty.bin")
    assert "No check could run on this log." in page
    assert "<svg" not in page and "<iframe" not in page
    assert "No map" in page


# --- Map ---


def test_path_breaks_where_the_fix_was_lost():
    lines = flight_path(_flight(gps_faults=[GpsFault(10, 3)]))
    assert len(lines) == 2
    assert lines[0][-1][0] == pytest.approx(47.000098)
    assert lines[1][0][0] == pytest.approx(47.00013)


def test_marker_position_and_details():
    text = _map_text(_analysis(_event(lat=47.1234567, lon=8.7654321, mode="RTL")))
    assert re.search(r"L\.marker\(\s*\[47\.1234567, 8\.7654321\]", text)
    assert "Flight mode: RTL" in text and "bindPopup" in text


def test_faults_at_the_same_place_share_one_marker_that_lists_them_all():
    text = _map_text(_analysis(_event(1), _event(10), _event(20)))
    assert text.count("L.marker(") == 1
    assert all(f"<b>{n}. GPS dropout" in text for n in (1, 2, 3))


def test_background_can_be_left_out():
    assert "tile.openstreetmap.org" in _map_text(_analysis())
    assert "tile.openstreetmap.org" not in _map_text(_analysis(), background=False)


# --- HTML page ---

HOSTILE = "<script>alert(1)</script>`${alert(2)}\\\"'"


def test_text_from_the_log_cannot_run_as_code():
    flight = dataclasses.replace(_flight(), meta=FlightMeta("s", HOSTILE, HOSTILE, 60.0, warnings=(HOSTILE,)))
    analysis = _analysis(_event(mode=HOSTILE), flight=flight)
    page = build_html(analysis, HOSTILE)
    assert "<script>" not in page  # the map's own scripts are escaped inside the frame
    framed = html.unescape(re.search(r'srcdoc="([^"]*)"', page).group(1))
    assert "alert(2)" in framed  # the text is there ...
    assert "${alert" not in framed and "<script>alert" not in framed  # ... but only as text


def test_reasons_notes_and_warnings_are_in_the_page():
    flight = dataclasses.replace(_flight(), meta=FlightMeta("s", "s", None, 60.0, warnings=("Partial log: test",)))
    results = (
        DetectorResult(GPS, STATUS_SKIPPED, "No GPS data here."),
        DetectorResult(BATTERY, STATUS_RAN, notes=("Only one rule ran.",)),
    )
    page = build_html(FlightAnalysis(flight, results), "x.bin")
    for text in ("No GPS data here.", "Only one rule ran.", "Partial log: test", "Not checked: GPS dropout."):
        assert text in page


# --- Whole pipeline ---


def test_synthetic_log_from_file_to_page(tmp_path):
    expected = load_expected()
    duration = expected["flight_duration_s"]

    def faults(cls, key, *names):
        return [cls(*(f[n] for n in ("start_s", "duration_s", *names))) for f in expected[key]]

    log = write_bin(
        tmp_path / "synthetic.bin",
        gps_rows(duration, faults(GpsFault, "gps_faults", "fix_type", "num_sats")),
        battery=battery_rows(duration, faults(BatteryFault, "battery_faults", "drop_cell_v", "current_a")),
        vibration=vibration_rows(duration, faults(VibrationFault, "vibration_faults", "level_m_s2", "axis", "clips")),
    )
    analysis = analyze_flight(load_flight(log, CONFIG.parser.gap_warning_s), CONFIG, expected["battery_cells"])
    rows = fault_rows(analysis.results)
    injected = sorted(f["start_s"] for k in ("gps_faults", "battery_faults", "vibration_faults") for f in expected[k])
    assert [r.event.start_s for r in rows] == pytest.approx(injected, abs=0.5)
    assert "10 faults found. All 3 checks ran." in build_html(analysis, log.name)
    assert len(list(_svg(analysis).iter("rect"))) == 10


def test_real_px4_log_uses_sensor_time_not_the_odd_1174_s_record(px4_ulg):
    flight = load_flight(px4_ulg, CONFIG.parser.gap_warning_s)
    assert flight.meta.duration_s > 1000
    start, end = flight_span(flight)
    assert 0 <= start < end < 7
    page = build_html(analyze_flight(flight, CONFIG), px4_ulg.name)
    assert "No faults found. All 3 checks ran." in page
    assert "EXPERIMENTAL" in page  # the PX4 vibration note must be shown


def test_real_ardupilot_log(ardupilot_bin):
    flight = load_flight(ardupilot_bin, CONFIG.parser.gap_warning_s)
    assert flight.meta.partial
    page = build_html(analyze_flight(flight, CONFIG, cell_count=3), ardupilot_bin.name)
    assert "No faults found. All 3 checks ran." in page and "Partial log" in page
    assert flight_path(flight)[0][0] == pytest.approx((-35.362628, 149.165303))


def test_simulator_log_lists_the_start_up_search_without_a_position(px4_sitl_ulg):
    analysis = analyze_flight(load_flight(px4_sitl_ulg, CONFIG.parser.gap_warning_s), CONFIG)
    (row,) = fault_rows(analysis.results)
    assert row.location == "unknown" and "start-up search" in row.description
    assert "position is unknown: fault 1." in build_html(analysis, px4_sitl_ulg.name)
