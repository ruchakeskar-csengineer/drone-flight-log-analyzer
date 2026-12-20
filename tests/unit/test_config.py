"""Tests for config/config.toml and its loader."""

import re
from pathlib import Path

import pytest

from flight_log_analyzer.config import ConfigError, default_config_path, load_config


def test_default_config_loads_with_documented_values():
    cfg = load_config()
    assert cfg.gps_dropout.min_sats == 6
    assert cfg.gps_dropout.min_fix_type == 3
    assert cfg.gps_dropout.min_duration_s == 1.0
    assert cfg.battery_sag.low_cell_v == 3.5
    assert cfg.vibration.threshold_m_s2 == 30.0
    assert cfg.storage.retention_days == 0
    assert isinstance(cfg.report.app_name, str)


def test_every_value_has_a_comment():
    """Project rule: each setting carries a source or rationale comment above or beside it."""
    lines = default_config_path().read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if re.match(r"^\s*[A-Za-z_]+\s*=", line):
            commented_above = i > 0 and lines[i - 1].strip().startswith("#")
            # a key directly under another key shares that key's comment block
            j = i - 1
            while j >= 0 and re.match(r"^\s*[A-Za-z_]+\s*=", lines[j]):
                j -= 1
            shares_block = j >= 0 and lines[j].strip().startswith("#")
            inline = "#" in line.split("=", 1)[1]
            assert commented_above or shares_block or inline, f"line {i + 1} has no comment: {line}"


def _write_config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _default_text() -> str:
    return default_config_path().read_text(encoding="utf-8")


def test_missing_key_is_an_error(tmp_path):
    text = re.sub(r"(?m)^min_sats = 6\n", "", _default_text())
    with pytest.raises(ConfigError, match="missing 'min_sats'"):
        load_config(_write_config(tmp_path, text))


def test_unknown_key_is_an_error(tmp_path):
    text = _default_text().replace("min_sats = 6", "min_sats = 6\nmin_satz = 6", 1)
    with pytest.raises(ConfigError, match="unknown key"):
        load_config(_write_config(tmp_path, text))


def test_wrong_type_is_an_error(tmp_path):
    text = _default_text().replace("min_sats = 6", 'min_sats = "six"', 1)
    with pytest.raises(ConfigError, match="must be a int"):
        load_config(_write_config(tmp_path, text))


def test_negative_value_is_an_error(tmp_path):
    text = _default_text().replace("low_cell_v = 3.5", "low_cell_v = -3.5", 1)
    with pytest.raises(ConfigError, match="must not be negative"):
        load_config(_write_config(tmp_path, text))


def test_whole_number_is_accepted_for_a_float(tmp_path):
    text = _default_text().replace("threshold_m_s2 = 30.0", "threshold_m_s2 = 30", 1)
    cfg = load_config(_write_config(tmp_path, text))
    assert cfg.vibration.threshold_m_s2 == 30.0
    assert isinstance(cfg.vibration.threshold_m_s2, float)


def test_missing_section_is_an_error(tmp_path):
    text = _default_text().split("[storage]")[0] + "[upload]\nmax_upload_mb = 100\n[report]\napp_name = 'x'\n"
    with pytest.raises(ConfigError, match=r"Missing section \[storage\]"):
        load_config(_write_config(tmp_path, text))
