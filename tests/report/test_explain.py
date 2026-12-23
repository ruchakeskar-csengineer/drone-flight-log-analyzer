"""The report page shows the source file, the reasons for each fault and the cross-check."""

import html
import re
from dataclasses import replace

from flight_log_analyzer.analysis import analyze_file, analyze_flight
from flight_log_analyzer.cli import main
from flight_log_analyzer.config import load_config
from flight_log_analyzer.report import build_html, explain_fault, explain_severity, fault_rows
from tests.synthetic.generate import (
    BatteryFault,
    GpsFault,
    VibrationFault,
    battery_rows,
    gps_rows,
    make_flight,
    vibration_rows,
    write_bin,
)

CFG = load_config()


def _log(tmp_path):
    return write_bin(
        tmp_path / "flight.bin",
        gps_rows(60, [GpsFault(10, 3, 1, 4)]),
        battery=battery_rows(60, [BatteryFault(25, 5, 0.65)]),
        vibration=vibration_rows(60, [VibrationFault(40, 4, 45)]),
    )


def _text(page):
    """The page's visible text, without the map frame."""
    return html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r'srcdoc="[^"]*"', "", page)))


def test_gps_fault_in_words(tmp_path):
    analysis = analyze_file(_log(tmp_path), CFG, 4)
    row = fault_rows(analysis.results)[0]
    reasons = explain_fault(row, analysis.flight.meta.source_format)
    assert [(r.comparison, r.limit) for r in reasons] == [
        ("GPS fix type: 1 is below 3", "gps_dropout.min_fix_type"),
        ("Satellites: 4 is below 6", "gps_dropout.min_sats"),
        ("Duration: 3 s is at least 1 s", "gps_dropout.min_duration_s"),
    ]
    assert reasons[0].reading == "10.000 s (GPS.Status = 1 at 15000000 µs)"
    assert explain_severity(row) == (
        "Severity medium, because it lasted 3 s, at least 2 s (gps_dropout.severity_medium_s)."
    )


def test_page_has_hash_reasons_and_cross_check(tmp_path):
    analysis = analyze_file(_log(tmp_path), CFG, 4)
    text = _text(build_html(analysis, "flight.bin"))
    assert analysis.provenance.digest in text and "SHA-256" in text and "Made from flight.bin" in text
    assert "Satellites: 4 is below 6" in text and "gps_dropout.min_sats" in text
    assert "BAT.Volt (battery 1) =" in text and "VIBE.VibeZ (IMU 1) =" in text
    assert "not machine learning" in text
    assert "values match, including the" in text


def test_mismatch_is_shown_at_the_top(tmp_path):
    analysis = analyze_file(_log(tmp_path), CFG, 4)
    checked = replace(analysis.cross_check, fault_mismatches=("GPS.Status at 1 µs: <b>",))
    page = build_html(replace(analysis, cross_check=checked), "flight.bin")
    assert page.index('class="alert"') < page.index("<h2>Checks</h2>")
    assert "1 mismatch. Do not rely" in page and "&lt;b&gt;" in page
    assert 'class="alert"' not in build_html(analysis, "flight.bin")


def test_flight_without_a_file_does_not_pretend_to_have_one():
    text = _text(build_html(analyze_flight(make_flight(), CFG), "memory"))
    assert "Source file unknown" in text and "Not run: this flight was not read from a file" in text


def test_command_line_prints_hash_reasons_and_cross_check(tmp_path, capsys):
    out = tmp_path / "r.html"
    assert main(["analyze", str(_log(tmp_path)), "--cells", "4", "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert re.search(r"^SHA-256: [0-9a-f]{64}$", printed, re.M)
    assert "values match" in printed and "Satellites: 4 is below 6 (gps_dropout.min_sats)" in printed


def test_command_line_exit_code_is_1_on_a_mismatch(tmp_path, monkeypatch, capsys):
    def with_mismatch(*args):
        analysis = analyze_file(*args)
        return replace(analysis, cross_check=replace(analysis.cross_check, fault_mismatches=("x",)))

    monkeypatch.setattr("flight_log_analyzer.cli.analyze_file", with_mismatch)
    assert main(["analyze", str(_log(tmp_path)), "--cells", "4", "--out", str(tmp_path / "r.html")]) == 1
    assert "1 mismatch" in capsys.readouterr().out
