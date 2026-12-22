"""Fault detectors. Each reads a NormalizedFlight and its own config section."""

from .gps_dropout import detect_gps_dropout

__all__ = ["detect_gps_dropout"]
