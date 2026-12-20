"""A file that is not a flight log must give a clear error, never a traceback."""

import pytest

from flight_log_analyzer.cli import main
from flight_log_analyzer.parser import (
    FORMAT_ARDUPILOT,
    FORMAT_PX4,
    NotAFlightLogError,
    detect_format,
    summarize_log,
)


def test_detects_both_formats(ardupilot_bin, px4_ulg):
    assert detect_format(ardupilot_bin) == FORMAT_ARDUPILOT
    assert detect_format(px4_ulg) == FORMAT_PX4


def test_extension_is_ignored(tmp_path, px4_ulg):
    renamed = tmp_path / "flight.bin"
    renamed.write_bytes(px4_ulg.read_bytes())
    assert detect_format(renamed) == FORMAT_PX4


@pytest.mark.parametrize("content", [b"", b"hello, this is a text file\n", b"%PDF-1.7\n" + bytes(200)])
def test_non_log_file_is_rejected(tmp_path, content):
    path = tmp_path / "not_a_log.bin"
    path.write_bytes(content)
    with pytest.raises(NotAFlightLogError, match="not a flight log"):
        summarize_log(path)


def test_cli_reports_non_log_clearly(tmp_path, capsys):
    path = tmp_path / "notes.ulg"
    path.write_text("just some text", encoding="utf-8")
    assert main(["dump", str(path)]) == 2
    err = capsys.readouterr().err
    assert "not a flight log" in err
    assert "Traceback" not in err


def test_cli_reports_missing_file(tmp_path, capsys):
    assert main(["dump", str(tmp_path / "nope.bin")]) == 2
    assert "file not found" in capsys.readouterr().err
