"""ArduPilot .bin reader, run on a real public log (tests/data/)."""

import pytest

from flight_log_analyzer.parser import ardupilot, summarize_log
from tests.conftest import write_truncated_copy


def test_summary_lists_detector_messages(ardupilot_bin):
    s = summarize_log(ardupilot_bin)
    assert s.firmware == "ArduPlane V3.8.2-dev (8178ab40)"
    assert s.hardware == "MAV_TYPE_FIXED_WING"
    assert s.missing == []
    # Counts cross-checked with `mavlogdump.py --types GPS,BAT,VIBE,MODE`.
    assert {n: s.messages[n].count for n in ardupilot.DETECTOR_MESSAGES} == {
        "GPS": 5,
        "BAT": 8,
        "VIBE": 23,
        "MODE": 1,
    }
    gps = s.messages["GPS"]
    assert 0 <= gps.first_t_s < gps.last_t_s <= s.duration_s
    for field in ("Status", "NSats", "Lat", "Lng", "Alt", "HDop"):
        assert field in gps.fields
    assert {"Volt", "Curr"} <= set(s.messages["BAT"].fields)
    assert {"VibeX", "VibeY", "VibeZ", "Clip0", "Clip1", "Clip2"} <= set(s.messages["VIBE"].fields)


def test_sample_itself_is_flagged_partial(ardupilot_bin):
    """The public sample is cut at exactly 64 KiB, mid-message; the reader must say so."""
    s = summarize_log(ardupilot_bin)
    assert s.partial
    assert any("Partial log" in w for w in s.warnings)


def test_gps_values_are_in_degrees_and_metres(ardupilot_bin):
    gps = [r for r in ardupilot.read_messages(ardupilot_bin, ("GPS",))]
    first = gps[0]
    assert first["Status"] == 3  # 3D fix
    assert first["NSats"] == 11
    assert first["Lat"] == pytest.approx(-35.3626277)  # already degrees, no 1e7 scaling
    assert first["Lng"] == pytest.approx(149.1653034)
    assert first["Alt"] == pytest.approx(588.82)  # metres


def test_mode_is_decoded_for_the_vehicle_type(ardupilot_bin):
    modes = ardupilot.read_messages(ardupilot_bin, ("MODE",))
    assert len(modes) == 1
    assert modes[0]["Mode"] == 0  # MODE.Mode is a number, not a name
    assert modes[0]["mode_name"] == "MANUAL"  # plane mode 0, decoded by pymavlink


def test_truncated_file_gives_partial_warning(tmp_path, ardupilot_bin):
    cut = write_truncated_copy(ardupilot_bin, tmp_path / "cut.bin", 40_000)
    s = summarize_log(cut)
    assert s.partial
    assert any(w.startswith("Partial log: data until") for w in s.warnings)
    full = summarize_log(ardupilot_bin)
    assert s.messages["VIBE"].count < full.messages["VIBE"].count
