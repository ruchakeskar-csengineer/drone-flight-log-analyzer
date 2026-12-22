"""Fault detectors. Each reads a NormalizedFlight and its own config section."""

from .battery_sag import CellCountError, detect_battery_sag
from .gps_dropout import detect_gps_dropout
from .vibration_spike import detect_vibration_spike

__all__ = ["CellCountError", "detect_battery_sag", "detect_gps_dropout", "detect_vibration_spike"]
