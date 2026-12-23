"""Run every check on one flight. The command line and the web UI both call this."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from .config import AppConfig
from .detectors import CellCountError, detect_battery_sag, detect_gps_dropout, detect_vibration_spike
from .models import STATUS_ERROR, STATUS_SKIPPED, DetectorResult, NormalizedFlight
from .parser import CrossCheck, cross_check, load_flight
from .provenance import Provenance, hash_file

logger = logging.getLogger(__name__)

GPS, BATTERY, VIBRATION = "gps_dropout", "battery_sag", "vibration_spike"


@dataclass(frozen=True)
class FlightAnalysis:
    """A flight and what each check said about it, always in the same order.

    ``provenance`` and ``cross_check`` are None for a flight that was not read from a file.
    """

    flight: NormalizedFlight
    results: tuple[DetectorResult, ...]
    provenance: Provenance | None = None
    cross_check: CrossCheck | None = None


def _run(name: str, check: Callable[[], DetectorResult]) -> DetectorResult:
    """Run one check. If it crashes, report "error" so the other checks still run (HOW.md section 4)."""
    try:
        return check()
    except CellCountError as exc:
        return DetectorResult(name, STATUS_SKIPPED, str(exc))
    except Exception as exc:
        logger.exception("The %s check failed", name)
        return DetectorResult(name, STATUS_ERROR, f"The check stopped with an internal error ({type(exc).__name__}).")


def analyze_flight(
    flight: NormalizedFlight, cfg: AppConfig, cell_count: int | Mapping[int, int] | None = None
) -> FlightAnalysis:
    """Run the GPS, battery and vibration checks.

    ``cell_count`` is passed to the battery check. If a battery's cell count is
    neither in the log nor given here, that check is ``skipped`` with the reason.
    """
    return FlightAnalysis(
        flight,
        (
            _run(GPS, lambda: detect_gps_dropout(flight, cfg.gps_dropout)),
            _run(BATTERY, lambda: detect_battery_sag(flight, cfg.battery_sag, cell_count)),
            _run(VIBRATION, lambda: detect_vibration_spike(flight, cfg.vibration)),
        ),
    )


def analyze_file(
    path: Path | str, cfg: AppConfig, cell_count: int | Mapping[int, int] | None = None
) -> FlightAnalysis:
    """Hash a log, read it, run every check, and compare the readings with the log library.

    Raises the same errors as ``load_flight``.
    """
    provenance = hash_file(path)
    flight = load_flight(path, cfg.parser.gap_warning_s)
    analysis = analyze_flight(flight, cfg, cell_count)
    checked = cross_check(path, flight, analysis.results, cfg.cross_check)
    return replace(analysis, provenance=provenance, cross_check=checked)
