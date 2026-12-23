"""Load config.toml into typed, read-only dataclasses.

Uses Python's built-in ``tomllib`` (3.11+), so it adds no dependency.
Missing keys, unknown keys (usually typos) and wrong types raise ConfigError.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from importlib import resources
from pathlib import Path
from typing import Any, TypeVar

from ..models import SEVERITY_LEVELS

Severity = str  # one of SEVERITY_LEVELS; checked when the file is loaded


class ConfigError(ValueError):
    """Raised when config.toml is missing a value, has an unknown key, or a bad type."""


@dataclass(frozen=True)
class ParserConfig:
    """Settings for the log readers (HOW.md section 4)."""

    gap_warning_s: float


@dataclass(frozen=True)
class GpsDropoutConfig:
    """Thresholds for the GPS dropout detector (HOW.md 3.1)."""

    min_fix_type: int
    min_sats: int
    min_duration_s: float
    severity_medium_s: float
    severity_high_s: float


@dataclass(frozen=True)
class BatterySagConfig:
    """Thresholds for the battery sag detector (HOW.md 3.2)."""

    low_cell_v: float
    critical_cell_v: float
    max_cell_v: float
    min_current_a: float
    min_duration_s: float
    sag_drop_cell_v: float
    sag_window_s: float
    severity_critical: Severity
    severity_low_voltage: Severity
    severity_sag_drop: Severity


@dataclass(frozen=True)
class VibrationConfig:
    """Thresholds for the vibration spike detector (HOW.md 3.3)."""

    threshold_m_s2: float
    high_m_s2: float
    min_duration_s: float
    merge_gap_s: float
    px4_highpass_hz: float
    px4_rms_window_s: float
    px4_min_rate_hz: float
    severity_vibration: Severity
    severity_strong: Severity
    severity_clipping: Severity


@dataclass(frozen=True)
class CrossCheckConfig:
    """Settings for comparing our readings with pymavlink or pyulog."""

    relative_tolerance: float


@dataclass(frozen=True)
class StorageConfig:
    """Report retention (HOW.md 7.2). 0 days means never auto-delete."""

    retention_days: int


@dataclass(frozen=True)
class UploadConfig:
    """Upload limits for the hosted app (ROADMAP M7)."""

    max_upload_mb: int


@dataclass(frozen=True)
class ReportConfig:
    """Text printed in reports."""

    app_name: str


@dataclass(frozen=True)
class AppConfig:
    """All settings, one attribute per section of config.toml."""

    parser: ParserConfig
    gps_dropout: GpsDropoutConfig
    battery_sag: BatterySagConfig
    vibration: VibrationConfig
    cross_check: CrossCheckConfig
    storage: StorageConfig
    upload: UploadConfig
    report: ReportConfig


_T = TypeVar("_T")


def _build_section(cls: type[_T], section: str, raw: dict[str, Any]) -> _T:
    """Check one TOML table against a dataclass and build it."""
    expected = {f.name: f.type for f in fields(cls)}  # type: ignore[arg-type]
    unknown = sorted(set(raw) - set(expected))
    if unknown:
        raise ConfigError(f"[{section}] has unknown key(s): {', '.join(unknown)}")
    values: dict[str, Any] = {}
    for name, type_name in expected.items():
        if name not in raw:
            raise ConfigError(f"[{section}] is missing '{name}'")
        value = raw[name]
        # bool is a subclass of int in Python, so reject it explicitly.
        if isinstance(value, bool):
            raise ConfigError(f"[{section}] {name} must be a {type_name}, got a boolean")
        if type_name == "float" and isinstance(value, int):
            value = float(value)  # allow "30" where 30.0 is meant
        python_type = {"int": int, "float": float, "str": str, "Severity": str}[str(type_name)]
        if not isinstance(value, python_type):
            raise ConfigError(
                f"[{section}] {name} must be a {type_name}, got {type(value).__name__}"
            )
        if python_type in (int, float) and value < 0:
            raise ConfigError(f"[{section}] {name} must not be negative, got {value}")
        if type_name == "Severity" and value not in SEVERITY_LEVELS:
            raise ConfigError(f"[{section}] {name} must be one of {', '.join(SEVERITY_LEVELS)}, got {value!r}")
        values[name] = value
    return cls(**values)


def default_config_path() -> Path:
    """Return the path of the config.toml shipped inside the package."""
    return Path(str(resources.files("flight_log_analyzer.config").joinpath("config.toml")))


def load_config(path: Path | str | None = None) -> AppConfig:
    """Load settings from ``path``, or from the packaged config.toml if ``path`` is None.

    Raises:
        ConfigError: a section or key is missing, unknown, negative, or the wrong type.
        FileNotFoundError: ``path`` does not exist.
    """
    config_path = Path(path) if path is not None else default_config_path()
    with config_path.open("rb") as f:
        try:
            raw = tomllib.load(f)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{config_path} is not valid TOML: {exc}") from exc

    sections = {f.name: f.type for f in fields(AppConfig)}
    unknown = sorted(set(raw) - set(sections))
    if unknown:
        raise ConfigError(f"Unknown section(s): {', '.join(unknown)}")
    classes = {
        "parser": ParserConfig,
        "gps_dropout": GpsDropoutConfig,
        "battery_sag": BatterySagConfig,
        "vibration": VibrationConfig,
        "cross_check": CrossCheckConfig,
        "storage": StorageConfig,
        "upload": UploadConfig,
        "report": ReportConfig,
    }
    built: dict[str, Any] = {}
    for name, cls in classes.items():
        if name not in raw or not isinstance(raw[name], dict):
            raise ConfigError(f"Missing section [{name}]")
        built[name] = _build_section(cls, name, raw[name])
    return AppConfig(**built)
