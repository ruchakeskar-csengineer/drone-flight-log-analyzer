"""Log readers. Format-specific code lives only in this package (HOW.md section 1)."""

from __future__ import annotations

from pathlib import Path

from pyulog import ULogException

from ..models import NormalizedFlight
from . import ardupilot, px4
from .common import (
    FORMAT_ARDUPILOT,
    FORMAT_PX4,
    FlightLogError,
    LogSummary,
    MessageSummary,
    NotAFlightLogError,
    detect_format,
)
from .cross_check import CrossCheck, FieldCheck, cross_check, log_name


def summarize_log(path: Path | str) -> LogSummary:
    """Detect the log format from its first bytes and summarize it.

    Raises:
        NotAFlightLogError: the file is neither a .bin nor a .ulg log.
        FlightLogError: the log library could not read the file.
        FileNotFoundError: the file does not exist.
    """
    fmt = detect_format(path)
    try:
        if fmt == FORMAT_PX4:
            return px4.summarize(path)
        return ardupilot.summarize(path)
    except ULogException as exc:
        raise FlightLogError(f"Could not read {Path(path).name}: {exc}") from exc


def load_flight(path: Path | str, gap_warning_s: float) -> NormalizedFlight:
    """Detect the log format and read it into the model the detectors use.

    ``gap_warning_s`` comes from ``[parser]`` in config.toml. Raises the same
    errors as ``summarize_log``.
    """
    fmt = detect_format(path)
    try:
        if fmt == FORMAT_PX4:
            return px4.load(path, gap_warning_s)
        return ardupilot.load(path, gap_warning_s)
    except ULogException as exc:
        raise FlightLogError(f"Could not read {Path(path).name}: {exc}") from exc


__all__ = [
    "CrossCheck",
    "FORMAT_ARDUPILOT",
    "FORMAT_PX4",
    "FieldCheck",
    "FlightLogError",
    "LogSummary",
    "MessageSummary",
    "NotAFlightLogError",
    "ardupilot",
    "cross_check",
    "detect_format",
    "load_flight",
    "log_name",
    "px4",
    "summarize_log",
]
