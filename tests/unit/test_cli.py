"""`fla dump` prints the detector messages, their counts and time ranges."""

from flight_log_analyzer.cli import main


def test_dump_ardupilot(ardupilot_bin, capsys):
    code = main(["dump", str(ardupilot_bin)])
    out = capsys.readouterr().out
    assert code == 1  # the public sample is cut off, so it is reported as partial
    assert "ArduPilot DataFlash (.bin)" in out
    for name in ("GPS", "BAT", "VIBE", "MODE"):
        assert f"\n{name} " in out
    assert "Partial log" in out
    assert "PARM" not in out  # only detector messages without --all


def test_dump_px4(px4_ulg, capsys):
    code = main(["dump", str(px4_ulg)])
    out = capsys.readouterr().out
    assert code == 0
    assert "PX4 v1.11.2" in out
    for name in ("vehicle_gps_position", "battery_status", "sensor_combined", "vehicle_status"):
        assert f"\n{name} " in out
    assert "battery_status[1]" in out


def test_dump_all_lists_every_message(ardupilot_bin, capsys):
    main(["dump", "--all", str(ardupilot_bin)])
    assert "PARM" in capsys.readouterr().out
