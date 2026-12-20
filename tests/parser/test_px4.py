"""PX4 .ulg reader, run on public logs (tests/data/)."""

from flight_log_analyzer.parser import px4, summarize_log
from tests.conftest import write_truncated_copy


def test_summary_lists_detector_topics(px4_ulg):
    s = summarize_log(px4_ulg)
    assert s.firmware == "PX4 v1.11.2"
    assert s.hardware == "CUBEPILOT_CUBEORANGE"
    assert s.missing == []
    assert not s.partial
    # Counts cross-checked with `ulog_info`.
    assert s.messages["vehicle_gps_position"].count == 32
    assert s.messages["sensor_combined"].count == 1298
    assert s.messages["vehicle_status"].count == 14
    # Two batteries are logged as two instances of battery_status.
    assert s.messages["battery_status"].count == 21
    assert s.messages["battery_status[1]"].count == 21


def test_detector_fields_exist_in_v1_11(px4_ulg):
    s = summarize_log(px4_ulg)
    gps = set(s.messages["vehicle_gps_position"].fields)
    assert {"fix_type", "satellites_used", "lat", "lon", "alt", "hdop"} <= gps
    assert {"voltage_v", "current_a"} <= set(s.messages["battery_status"].fields)
    assert {f"accelerometer_m_s2[{i}]" for i in range(3)} <= set(s.messages["sensor_combined"].fields)
    assert "nav_state" in s.messages["vehicle_status"].fields


def test_gps_units_in_v1_11(px4_ulg):
    gps = px4.read_topic(px4_ulg, "vehicle_gps_position")
    # lat/lon are integers in 1e-7 degrees; alt is integer millimetres.
    assert gps["lat"].dtype.kind == "i"
    assert 63.0 < gps["lat"][0] / 1e7 < 64.0
    assert 10.0 < gps["lon"][0] / 1e7 < 11.0
    assert 50.0 < gps["alt"][0] / 1000 < 80.0


def test_gps_fields_renamed_in_v1_15(px4_sitl_ulg):
    """PX4 1.15 uses latitude_deg / longitude_deg / altitude_msl_m (floats in degrees and metres)."""
    s = summarize_log(px4_sitl_ulg)
    assert s.firmware == "PX4 v1.15.0"
    gps = set(s.messages["vehicle_gps_position"].fields)
    assert {"latitude_deg", "longitude_deg", "altitude_msl_m", "fix_type", "satellites_used"} <= gps
    assert "lat" not in gps
    data = px4.read_topic(px4_sitl_ulg, "vehicle_gps_position")
    assert 47.0 < data["latitude_deg"][0] < 48.0


def test_clean_file_has_no_missing_bytes(px4_ulg, px4_sitl_ulg):
    assert px4.bytes_missing_at_end(px4_ulg) == 0
    assert px4.bytes_missing_at_end(px4_sitl_ulg) == 0


def test_truncated_file_gives_partial_warning(tmp_path, px4_ulg):
    cut = write_truncated_copy(px4_ulg, tmp_path / "cut.ulg", 450_000)
    s = summarize_log(cut)
    assert s.partial
    warning = next(w for w in s.warnings if w.startswith("Partial log"))
    assert "data until 3.0 s" in warning
    assert s.messages["sensor_combined"].count < 1298


def test_file_cut_inside_definitions_does_not_crash(tmp_path, px4_ulg):
    cut = write_truncated_copy(px4_ulg, tmp_path / "tiny.ulg", 2_000)
    s = summarize_log(cut)
    assert s.partial
    assert "vehicle_gps_position" in s.missing
