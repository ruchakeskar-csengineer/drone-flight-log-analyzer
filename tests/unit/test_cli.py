"""`fla dump` prints the detector messages; `fla analyze` runs the checks and writes the report."""

import argparse

import pytest

from flight_log_analyzer.cli import main, parse_cells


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


def test_analyze_writes_a_report_with_a_default_name(px4_ulg, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["analyze", str(px4_ulg)]) == 0
    page = (tmp_path / f"{px4_ulg.stem}_report.html").read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and "Timeline" in page
    assert "No faults found. All 3 checks ran." in capsys.readouterr().out


def test_analyze_partial_log_without_cells(ardupilot_bin, tmp_path, capsys):
    out = tmp_path / "r.html"
    assert main(["analyze", str(ardupilot_bin), "--out", str(out), "--no-map-background"]) == 1
    printed = capsys.readouterr().out
    assert "Not checked: Battery sag." in printed and "must be entered" in printed
    assert "tile.openstreetmap.org" not in out.read_text(encoding="utf-8")


def test_analyze_never_overwrites_the_log(px4_ulg, tmp_path, capsys):
    log = tmp_path / "flight.ulg"
    log.write_bytes(px4_ulg.read_bytes())
    assert main(["analyze", str(log), "--out", str(log)]) == 2
    assert log.read_bytes() == px4_ulg.read_bytes()


def test_analyze_reports_bad_input_without_a_traceback(tmp_path, px4_ulg, capsys):
    text = tmp_path / "notes.txt"
    text.write_text("not a log")
    assert main(["analyze", str(text)]) == 2
    assert main(["analyze", str(tmp_path / "missing.bin")]) == 2
    assert main(["analyze", str(px4_ulg), "--out", str(tmp_path / "no_folder" / "r.html")]) == 2
    assert capsys.readouterr().err.count("Error:") == 3


def test_parse_cells():
    assert parse_cells("4") == 4
    assert parse_cells("1=6,2=12") == {1: 6, 2: 12}
    for bad in ("0", "four", "1=0", "1=6,2", ""):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_cells(bad)
