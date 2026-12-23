"""Run every check on one flight. The command line and the web UI both call this."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from .config import AppConfig
from .detectors import CellCountError, detect_battery_sag, detect_gps_dropout, detect_vibration_spike
from .models import STATUS_ERROR, STATUS_SKIPPED, DetectorResult, NormalizedFlight

logger = logging.getLogger(__name__)

GPS, BATTERY, VIBRATION = "gps_dropout", "battery_sag", "vibration_spike"


@dataclass(frozen=True)
class FlightAnalysis:
    """A flight and what each check said about it, always in the same order."""

    flight: NormalizedFlight
    results: tuple[DetectorResult, ...]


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
